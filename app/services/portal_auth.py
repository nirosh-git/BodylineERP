"""Anmeldung im Kundenportal – ohne Passwort.

Wege ins Portal:
  1. E-Mail-Adresse eingeben → E-Mail mit Link UND 6-stelligem Code.
     Der Code ist für die installierte App gedacht: auf dem iPhone hat die App
     einen eigenen Speicher, ein Link aus dem Mail-Programm öffnet Safari statt
     der App. Code in der App eintippen → die App ist angemeldet.
  2. Einladung vom Empfang («fehlende Daten ergänzen»): Link per E-Mail.
  3. QR-Code am Empfangsbildschirm: Kunde scannt mit der Handykamera.

Danach bleibt das Gerät angemeldet (Cookie, PORTAL_SITZUNG_TAGE Tage),
bis der Kunde sich abmeldet oder das Gerät in der Liste entfernt.
Tokens, Codes und Sitzungen werden nur gehasht (mit SECRET_KEY) gespeichert.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from fastapi import Depends, HTTPException, Request
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import config
from app.database import get_db
from app.models.member import Member
from app.models.portal import PortalSitzung, PortalToken

COOKIE = "bl_portal"
MAX_CODE_VERSUCHE = 5
MAX_ANFRAGEN_EMAIL_STUNDE = 5
MAX_ANFRAGEN_IP_STUNDE = 20


def _hash(wert: str) -> str:
    return hashlib.sha256(f"{config.SECRET_KEY}:{wert}".encode()).hexdigest()


def _code_hash(token_hash: str, code: str) -> str:
    return _hash(f"code:{token_hash}:{code}")


def basis_url(request: Request) -> str:
    return config.PORTAL_URL or str(request.base_url).rstrip("/")


# ── Mitglieder finden ────────────────────────────────────────────────────────
def mitglieder_mit_email(db: Session, email: str) -> list[Member]:
    email = (email or "").strip().lower()
    if "@" not in email:
        return []
    return db.query(Member).filter(func.lower(func.trim(Member.email)) == email,
                                   Member.is_active == True).order_by(Member.id).all()  # noqa: E712


def anfragen_zu_viele(db: Session, email: str, ip: str | None) -> bool:
    seit = datetime.now() - timedelta(hours=1)
    q = db.query(PortalToken).filter(PortalToken.zweck == "login", PortalToken.erstellt_am >= seit)
    if q.filter(func.lower(PortalToken.email) == (email or "").strip().lower()).count() >= MAX_ANFRAGEN_EMAIL_STUNDE:
        return True
    return bool(ip) and q.filter(PortalToken.ip == ip).count() >= MAX_ANFRAGEN_IP_STUNDE


# ── Tokens ───────────────────────────────────────────────────────────────────
def neuer_token(db: Session, member: Member, zweck: str, gueltig: timedelta, *, email: str | None = None,
                ziel: str | None = None, erstellt_von: str | None = None, ip: str | None = None,
                code: str | None = None) -> tuple[str, PortalToken]:
    """Legt einen Einmal-Token an. Gibt (Klartext-Token für den Link, Datensatz) zurück."""
    roh = secrets.token_urlsafe(32)
    th = _hash(f"token:{roh}")
    t = PortalToken(member_id=member.id, zweck=zweck, token_hash=th,
                    code_hash=_code_hash(th, code) if code else None,
                    email=(email or member.email or "").strip().lower() or None,
                    ziel=ziel, gueltig_bis=datetime.now() + gueltig,
                    erstellt_von=erstellt_von, ip=ip)
    db.add(t)
    db.flush()
    return roh, t


def neuer_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def token_finden(db: Session, roh: str) -> PortalToken | None:
    if not roh or len(roh) > 100:
        return None
    t = db.query(PortalToken).filter(PortalToken.token_hash == _hash(f"token:{roh}")).first()
    if not t or t.verwendet_am or t.gueltig_bis < datetime.now():
        return None
    return t


def code_pruefen(db: Session, email: str, code: str) -> tuple[list[PortalToken], str | None]:
    """Code zur E-Mail prüfen. Gibt (passende Tokens, Fehlermeldung) zurück."""
    email = (email or "").strip().lower()
    code = "".join(ch for ch in (code or "") if ch.isdigit())
    offen = db.query(PortalToken).filter(
        PortalToken.zweck == "login", func.lower(PortalToken.email) == email,
        PortalToken.verwendet_am.is_(None), PortalToken.gueltig_bis >= datetime.now(),
        PortalToken.code_hash.isnot(None)).all()
    if not offen:
        return [], "Der Code ist abgelaufen. Bitte einen neuen anfordern."
    if any((t.versuche or 0) >= MAX_CODE_VERSUCHE for t in offen):
        return [], "Zu viele falsche Versuche. Bitte einen neuen Code anfordern."
    treffer = [t for t in offen if len(code) == 6 and hmac.compare_digest(t.code_hash, _code_hash(t.token_hash, code))]
    if not treffer:
        for t in offen:
            t.versuche = (t.versuche or 0) + 1
        db.commit()
        rest = MAX_CODE_VERSUCHE - max(t.versuche for t in offen)
        return [], f"Der Code stimmt nicht. Noch {max(rest, 0)} Versuch{'' if rest == 1 else 'e'}."
    return treffer, None


def token_verbrauchen(db: Session, t: PortalToken, alle_der_email: bool = True) -> None:
    jetzt = datetime.now()
    t.verwendet_am = jetzt
    if alle_der_email and t.zweck == "login" and t.email:
        # andere offene Login-Codes derselben Anfrage-Serie entwerten
        db.query(PortalToken).filter(PortalToken.zweck == "login", PortalToken.email == t.email,
                                     PortalToken.verwendet_am.is_(None)).update({"verwendet_am": jetzt})


# ── Sitzungen ────────────────────────────────────────────────────────────────
def geraet_name(user_agent: str) -> str:
    ua = user_agent or ""
    os_ = next((n for k, n in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
                                ("Windows", "Windows"), ("Macintosh", "Mac"), ("Linux", "Linux")) if k in ua), "Gerät")
    br = next((n for k, n in (("Edg/", "Edge"), ("Firefox", "Firefox"), ("Chrome", "Chrome"),
                               ("Safari", "Safari")) if k in ua), "")
    return f"{os_} · {br}" if br else os_


def sitzung_starten(db: Session, member_id: int, user_agent: str) -> str:
    roh = secrets.token_urlsafe(32)
    db.add(PortalSitzung(member_id=member_id, token_hash=_hash(f"sitzung:{roh}"),
                         geraet=geraet_name(user_agent)[:120],
                         gueltig_bis=datetime.now() + timedelta(days=config.PORTAL_SITZUNG_TAGE)))
    db.commit()
    return roh


def cookie_setzen(response, roh: str) -> None:
    response.set_cookie(COOKIE, roh, max_age=config.PORTAL_SITZUNG_TAGE * 86400, httponly=True,
                        samesite="lax", secure=config.COOKIE_SECURE, path="/portal")


def sitzung_finden(request: Request, db: Session) -> PortalSitzung | None:
    roh = request.cookies.get(COOKIE)
    if not roh or len(roh) > 100:
        return None
    s = db.query(PortalSitzung).filter(PortalSitzung.token_hash == _hash(f"sitzung:{roh}")).first()
    if not s or s.beendet_am or s.gueltig_bis < datetime.now():
        return None
    jetzt = datetime.now()
    if not s.zuletzt_am or jetzt - s.zuletzt_am > timedelta(hours=1):
        s.zuletzt_am = jetzt
        db.commit()
    return s


def aktuelles_mitglied(request: Request, db: Session) -> Member | None:
    s = sitzung_finden(request, db)
    if not s:
        return None
    m = db.query(Member).filter(Member.id == s.member_id, Member.is_active == True).first()  # noqa: E712
    if m:
        request.state.portal_sitzung_id = s.id
    return m


def require_kunde(request: Request, db: Session = Depends(get_db)) -> Member:
    m = aktuelles_mitglied(request, db)
    if not m:
        raise HTTPException(status_code=303, headers={"Location": "/portal/login"})
    return m


# ── QR-Ausweis ───────────────────────────────────────────────────────────────
QR_PREFIX = "BL1"


def _qr_sig(member_id: int, version: int) -> str:
    mac = hmac.new(config.SECRET_KEY.encode(), f"qr:{member_id}:{version}".encode(), hashlib.sha256).digest()
    return base64.b32encode(mac[:10]).decode().rstrip("=")


def qr_inhalt(member: Member) -> str:
    """Inhalt des QR-Ausweises: BL1.<id>.<version>.<signatur> (fälschungssicher, widerrufbar)."""
    v = member.qr_version or 1
    return f"{QR_PREFIX}.{member.id}.{v}.{_qr_sig(member.id, v)}"


def qr_lesen(text: str) -> tuple[int, int] | None:
    """Gibt (member_id, version) zurück, wenn Signatur stimmt, sonst None.

    Barcodescanner mit Schweizer Tastaturlayout tippen «.» manchmal als «:»
    oder «-»; diese Trennzeichen werden ebenfalls akzeptiert.
    """
    t = (text or "").strip().upper()
    for sep in (":", "-", "/"):
        t = t.replace(sep, ".")
    teile = t.split(".")
    if len(teile) != 4 or teile[0] != QR_PREFIX or not teile[1].isdigit() or not teile[2].isdigit():
        return None
    mid, ver = int(teile[1]), int(teile[2])
    if not hmac.compare_digest(teile[3], _qr_sig(mid, ver)):
        return None
    return mid, ver
