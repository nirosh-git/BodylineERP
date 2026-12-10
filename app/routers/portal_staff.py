"""Kundenportal aus Sicht des Empfangs: Einladen, QR-Anmeldung, Eingang der Anfragen."""
from __future__ import annotations

import io
from datetime import date, datetime, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app import config
from app.auth import require_empfang
from app.database import get_db
from app.models.contract import ContractType, MemberContract
from app.models.member import Member
from app.models.portal import PortalAnfrage, PortalSitzung
from app.services import mailversand
from app.services import portal_auth as pa
from app.templates_config import get_templates

router = APIRouter(tags=["portal-empfang"])
templates = get_templates()


def _member_or_404(db: Session, member_id: int) -> Member:
    m = db.query(Member).filter(Member.id == member_id).first()
    if not m:
        raise HTTPException(status_code=404, detail="Mitglied nicht gefunden")
    return m


def _qr_svg(text: str) -> str:
    import qrcode
    import qrcode.image.svg
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, border=2)
    buf = io.BytesIO()
    img.save(buf)
    svg = buf.getvalue().decode("utf-8")
    return svg[svg.index("<svg"):]


def _einladung_mail(member: Member, url: str, tage: int) -> tuple[str, str]:
    from app.services.tarif595 import member_checklist
    fehlt = [i["label"] for i in member_checklist(member) if not i["ok"]]
    liste_txt = "".join(f"  – {f}\n" for f in fehlt)
    liste_html = "".join(f"<li>{f}</li>" for f in fehlt)
    anrede = f"Guten Tag {member.anrede + ' ' if member.anrede else ''}{member.nachname}".strip()
    text = (f"{anrede}\n\nDamit wir Ihren Rückforderungsbeleg für die Krankenkasse erstellen können, "
            f"fehlen uns noch einige Angaben:\n{liste_txt}\n"
            f"Bitte ergänzen Sie diese in unserem Kundenportal – ohne Passwort, direkt über diesen Link:\n{url}\n\n"
            f"Der Link ist {tage} Tage gültig. Im Portal finden Sie auch Ihren Mitgliederausweis, "
            f"Ihre Rechnungen und Ihren Trainingsplan.\n\nSportliche Grüsse\n{config.FIRMA_NAME}\n{config.FIRMA_TELEFON}")
    html = (f'<div style="font-family:Arial,sans-serif;max-width:520px;color:#111"><p>{anrede}</p>'
            f'<p>Damit wir Ihren Rückforderungsbeleg für die Krankenkasse erstellen können, fehlen uns noch einige Angaben:</p>'
            f'<ul>{liste_html}</ul><p>Bitte ergänzen Sie diese in unserem Kundenportal – ohne Passwort:</p>'
            f'<p><a href="{url}" style="display:inline-block;background:#FF6B1A;color:#0B0D10;padding:12px 20px;'
            f'border-radius:10px;text-decoration:none;font-weight:700">Angaben ergänzen</a></p>'
            f'<p style="color:#555;font-size:13px">Der Link ist {tage} Tage gültig. Im Portal finden Sie auch Ihren '
            f'Mitgliederausweis, Ihre Rechnungen und Ihren Trainingsplan.</p>'
            f'<p style="color:#555;font-size:13px">{config.FIRMA_NAME} · {config.FIRMA_TELEFON}</p></div>')
    return text, html


@router.post("/members/{member_id}/portal/einladen", response_class=HTMLResponse)
def einladen(request: Request, member_id: int, db: Session = Depends(get_db), current_user=Depends(require_empfang)):
    """Einladung «fehlende Daten ergänzen»: Link per E-Mail, sonst zum Kopieren/Scannen."""
    member = _member_or_404(db, member_id)
    tage = config.PORTAL_EINLADUNG_TAGE
    roh, t = pa.neuer_token(db, member, "einladung", timedelta(days=tage), ziel="/portal/profil?ergaenzen=1",
                            erstellt_von=current_user.username)
    url = f"{pa.basis_url(request)}/portal/l/{roh}"
    versand, fehler = "angezeigt", None
    text, html = _einladung_mail(member, url, tage)
    if member.email and mailversand.eingerichtet():
        try:
            mailversand.senden(member.email, "Bitte ergänzen Sie Ihre Angaben für die Krankenkasse", text, html)
            versand = "email"
        except mailversand.MailFehler as e:
            versand, fehler = "fehler", str(e)
    t.versand = versand
    db.commit()
    mailto = (f"mailto:{quote(member.email or '')}?subject={quote('Bitte ergänzen Sie Ihre Angaben für die Krankenkasse')}"
              f"&body={quote(text)}")
    return templates.TemplateResponse("portal_staff/zugang.html", {
        "request": request, "current_user": current_user, "member": member, "modus": "einladung",
        "url": url, "qr": _qr_svg(url), "versand": versand, "fehler": fehler, "mailto": mailto,
        "gueltig_bis": t.gueltig_bis, "smtp": mailversand.eingerichtet(),
    })


@router.post("/members/{member_id}/portal/qr", response_class=HTMLResponse)
def anmelde_qr(request: Request, member_id: int, db: Session = Depends(get_db), current_user=Depends(require_empfang)):
    """QR-Code am Empfangsbildschirm: Kunde scannt mit der Handykamera und ist angemeldet."""
    member = _member_or_404(db, member_id)
    roh, t = pa.neuer_token(db, member, "empfang", timedelta(minutes=10), erstellt_von=current_user.username)
    t.versand = "angezeigt"
    db.commit()
    url = f"{pa.basis_url(request)}/portal/l/{roh}"
    return templates.TemplateResponse("portal_staff/zugang.html", {
        "request": request, "current_user": current_user, "member": member, "modus": "qr",
        "url": url, "qr": _qr_svg(url), "gueltig_bis": t.gueltig_bis,
        "lokal": "127.0.0.1" in url or "localhost" in url,
    })


@router.post("/members/{member_id}/portal/qr-ersetzen")
def qr_ersetzen(member_id: int, db: Session = Depends(get_db), current_user=Depends(require_empfang)):
    member = _member_or_404(db, member_id)
    member.qr_version = (member.qr_version or 1) + 1
    db.commit()
    return RedirectResponse(f"/members/{member_id}?portal_msg={quote('Neuer QR-Ausweis aktiv. Der alte Code funktioniert nicht mehr.')}#portal-title",
                            status_code=303)


@router.post("/members/{member_id}/portal/geraete-abmelden")
def geraete_abmelden(member_id: int, db: Session = Depends(get_db), current_user=Depends(require_empfang)):
    _member_or_404(db, member_id)
    n = db.query(PortalSitzung).filter(PortalSitzung.member_id == member_id, PortalSitzung.beendet_am.is_(None)) \
        .update({"beendet_am": datetime.now()})
    db.commit()
    return RedirectResponse(f"/members/{member_id}?portal_msg={quote(f'{n} Gerät(e) abgemeldet.')}#portal-title",
                            status_code=303)


# ── Eingang: Bestellungen und Änderungswünsche ───────────────────────────────
@router.get("/portal-anfragen", response_class=HTMLResponse)
def eingang(request: Request, status: str = "offen", db: Session = Depends(get_db), current_user=Depends(require_empfang)):
    from app.routers.portal import AENDERUNGSARTEN, ZAHLUNGSARTEN
    q = db.query(PortalAnfrage)
    if status in ("offen", "erledigt", "abgelehnt", "zurueckgezogen"):
        q = q.filter(PortalAnfrage.status == status)
    liste = q.order_by(PortalAnfrage.id.desc()).limit(200).all()
    mids = {a.member_id for a in liste}
    cids = {a.contract_id for a in liste if a.contract_id}
    return templates.TemplateResponse("portal_staff/eingang.html", {
        "request": request, "current_user": current_user, "anfragen": liste, "status": status,
        "mitglieder": {m.id: m for m in db.query(Member).filter(Member.id.in_(mids)).all()} if mids else {},
        "vertraege": {c.id: c for c in db.query(MemberContract).filter(MemberContract.id.in_(cids)).all()} if cids else {},
        "typen": {t.id: t for t in db.query(ContractType).all()},
        "arten": AENDERUNGSARTEN, "zahlungsarten": ZAHLUNGSARTEN,
        "zaehler": {s: db.query(PortalAnfrage).filter(PortalAnfrage.status == s).count()
                    for s in ("offen", "erledigt", "abgelehnt")},
    })


def _anfrage_offen(db: Session, anfrage_id: int) -> PortalAnfrage:
    a = db.query(PortalAnfrage).filter(PortalAnfrage.id == anfrage_id, PortalAnfrage.status == "offen").first()
    if not a:
        raise HTTPException(status_code=404, detail="Anfrage nicht gefunden oder bereits bearbeitet")
    return a


def _abschliessen(a: PortalAnfrage, status: str, antwort: str, user) -> None:
    a.status = status
    a.antwort = (antwort or "").strip()[:1000] or None
    a.bearbeitet_am = datetime.now()
    a.bearbeitet_von = user.username


@router.post("/portal-anfragen/{anfrage_id}/erledigt")
def erledigt(anfrage_id: int, antwort: str = Form(""), db: Session = Depends(get_db), current_user=Depends(require_empfang)):
    a = _anfrage_offen(db, anfrage_id)
    _abschliessen(a, "erledigt", antwort or "Erledigt – vielen Dank.", current_user)
    db.commit()
    return RedirectResponse("/portal-anfragen", status_code=303)


@router.post("/portal-anfragen/{anfrage_id}/ablehnen")
def ablehnen(anfrage_id: int, antwort: str = Form(""), db: Session = Depends(get_db), current_user=Depends(require_empfang)):
    a = _anfrage_offen(db, anfrage_id)
    if not antwort.strip():
        raise HTTPException(status_code=400, detail="Bitte eine kurze Begründung für den Kunden angeben.")
    _abschliessen(a, "abgelehnt", antwort, current_user)
    db.commit()
    return RedirectResponse("/portal-anfragen", status_code=303)


@router.post("/portal-anfragen/{anfrage_id}/timestop")
def timestop_uebernehmen(anfrage_id: int, db: Session = Depends(get_db), current_user=Depends(require_empfang)):
    """Time-Stop direkt in den Vertrag übernehmen."""
    a = _anfrage_offen(db, anfrage_id)
    if a.art != "timestop" or not a.contract_id or not a.start or not a.bis:
        raise HTTPException(status_code=400, detail="Keine Time-Stop-Anfrage")
    c = db.query(MemberContract).filter(MemberContract.id == a.contract_id, MemberContract.member_id == a.member_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Vertrag nicht gefunden")
    c.paused_from, c.paused_to = a.start, a.bis
    _abschliessen(a, "erledigt",
                  f"Time-Stop vom {a.start.strftime('%d.%m.%Y')} bis {a.bis.strftime('%d.%m.%Y')} ist eingetragen.",
                  current_user)
    db.commit()
    return RedirectResponse("/portal-anfragen", status_code=303)
