"""Kundenportal (/portal): mobile Web-App für Mitglieder, installierbar (PWA).

Anmeldung ohne Passwort (siehe app/services/portal_auth.py). Jede Abfrage ist
auf das eingeloggte Mitglied beschränkt; fremde IDs ergeben 404.
"""
from __future__ import annotations

import io
import json
import os
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy.orm import Session

from app import config
from app.database import get_db
from app.models.checkin import CheckIn
from app.models.contract import ContractType, MemberContract
from app.models.invoice import Invoice
from app.models.member import Member
from app.models.portal import PortalAenderung, PortalAnfrage, PortalSitzung, PortalToken
from app.services import portal_auth as pa
from app.templates_config import get_templates

router = APIRouter(prefix="/portal", tags=["portal"])
templates = get_templates()

_wahl = URLSafeTimedSerializer(config.SECRET_KEY, salt="portal-wahl")


def _render(request: Request, name: str, member: Optional[Member], tab: str = "", status_code: int = 200, **ctx):
    return templates.TemplateResponse(name, {"request": request, "member": member, "tab": tab,
                                             "today": date.today(), "firma": config, **ctx},
                                      status_code=status_code)


def _ip(request: Request) -> str:
    return (request.client.host if request.client else "")[:64]


# ── PWA ──────────────────────────────────────────────────────────────────────
@router.get("/manifest.webmanifest")
def manifest():
    data = {
        "name": f"{config.FIRMA_NAME}",
        "short_name": "Bodyline",
        "description": "Ausweis, Training, Abo und Rechnungen",
        "lang": "de-CH",
        "start_url": "/portal/?quelle=app",
        "scope": "/portal/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#0B0D10",
        "theme_color": "#0B0D10",
        "icons": [
            {"src": "/static/portal/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/static/portal/icon-512.png", "sizes": "512x512", "type": "image/png"},
            {"src": "/static/portal/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
        "shortcuts": [
            {"name": "Ausweis", "url": "/portal/ausweis", "icons": [{"src": "/static/portal/icon-192.png", "sizes": "192x192"}]},
            {"name": "Training", "url": "/portal/training", "icons": [{"src": "/static/portal/icon-192.png", "sizes": "192x192"}]},
        ],
    }
    return Response(json.dumps(data, ensure_ascii=False), media_type="application/manifest+json")


@router.get("/sw.js")
def service_worker():
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "portal", "sw.js")
    return FileResponse(path, media_type="application/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/portal/"})


@router.get("/offline", response_class=HTMLResponse)
def offline(request: Request):
    return _render(request, "portal/offline.html", None)


# ── Anmeldung ────────────────────────────────────────────────────────────────
@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, db: Session = Depends(get_db)):
    if pa.aktuelles_mitglied(request, db):
        return RedirectResponse("/portal/", status_code=303)
    return _render(request, "portal/login.html", None, email="", fehler=None)


def _login_mail(member_namen: list[tuple[str, str]], code: str, minuten: int) -> tuple[str, str]:
    links_txt = "\n".join(f"  {name}: {url}" for name, url in member_namen)
    text = (f"Guten Tag\n\nIhr Anmeldecode für das {config.FIRMA_NAME}-Kundenportal lautet:\n\n    {code}\n\n"
            f"Geben Sie den Code in der App ein. Oder melden Sie sich direkt über diesen Link an:\n{links_txt}\n\n"
            f"Code und Link sind {minuten} Minuten gültig und nur einmal verwendbar.\n"
            f"Falls Sie das nicht angefordert haben, können Sie diese E-Mail ignorieren.\n\n"
            f"Sportliche Grüsse\n{config.FIRMA_NAME}\n{config.FIRMA_TELEFON}")
    links_html = "".join(
        f'<p style="margin:8px 0"><a href="{url}" style="display:inline-block;background:#FF6B1A;color:#0B0D10;'
        f'padding:12px 20px;border-radius:10px;text-decoration:none;font-weight:700">Anmelden als {name}</a></p>'
        for name, url in member_namen)
    html = (f'<div style="font-family:Arial,sans-serif;max-width:480px;color:#111">'
            f'<h2 style="margin:0 0 12px">Ihr Anmeldecode</h2>'
            f'<p style="font-size:32px;letter-spacing:8px;font-weight:700;margin:8px 0 16px">{code}</p>'
            f'<p>Geben Sie den Code in der App ein – oder melden Sie sich direkt an:</p>{links_html}'
            f'<p style="color:#555;font-size:13px">Gültig {minuten} Minuten, nur einmal verwendbar. '
            f'Nicht angefordert? Dann ignorieren Sie diese E-Mail.</p>'
            f'<p style="color:#555;font-size:13px">{config.FIRMA_NAME} · {config.FIRMA_TELEFON}</p></div>')
    return text, html


@router.post("/login", response_class=HTMLResponse)
def login_anfordern(request: Request, email: str = Form(""), db: Session = Depends(get_db)):
    from app.services import mailversand
    email = (email or "").strip().lower()[:150]
    if "@" not in email or "." not in email.split("@")[-1]:
        return _render(request, "portal/login.html", None, email=email,
                       fehler="Bitte eine gültige E-Mail-Adresse eingeben.", status_code=400)
    if not mailversand.eingerichtet():
        return _render(request, "portal/login.html", None, email=email, ohne_mail=True)
    if pa.anfragen_zu_viele(db, email, _ip(request)):
        return _render(request, "portal/login.html", None, email=email, status_code=429,
                       fehler="Zu viele Anfragen. Bitte in einer Stunde nochmals versuchen.")
    mitglieder = pa.mitglieder_mit_email(db, email)
    if mitglieder:
        code = pa.neuer_code()
        minuten = config.PORTAL_LOGIN_MINUTEN
        links = []
        for m in mitglieder:
            roh, _t = pa.neuer_token(db, m, "login", timedelta(minutes=minuten), email=email,
                                     ip=_ip(request), code=code)
            links.append((m.vorname or m.full_name, f"{pa.basis_url(request)}/portal/l/{roh}"))
        db.commit()
        text, html = _login_mail(links, code, minuten)
        try:
            mailversand.senden(email, f"Ihr Anmeldecode: {code}", text, html)
        except mailversand.MailFehler as e:
            return _render(request, "portal/login.html", None, email=email, fehler=str(e), status_code=502)
    # Immer gleiche Antwort – verrät nicht, ob die Adresse bei uns hinterlegt ist
    return RedirectResponse(f"/portal/code?email={email}", status_code=303)


@router.get("/code", response_class=HTMLResponse)
def code_page(request: Request, email: str = ""):
    return _render(request, "portal/code.html", None, email=email[:150], fehler=None)


def _anmelden(request: Request, db: Session, t: PortalToken, ziel_default: str = "/portal/"):
    pa.token_verbrauchen(db, t)
    db.commit()
    roh = pa.sitzung_starten(db, t.member_id, request.headers.get("user-agent", ""))
    ziel = t.ziel if (t.ziel or "").startswith("/portal") else ziel_default
    resp = RedirectResponse(ziel, status_code=303)
    pa.cookie_setzen(resp, roh)
    return resp


@router.post("/code", response_class=HTMLResponse)
def code_pruefen(request: Request, email: str = Form(""), code: str = Form(""), db: Session = Depends(get_db)):
    treffer, fehler = pa.code_pruefen(db, email, code)
    if fehler:
        return _render(request, "portal/code.html", None, email=email, fehler=fehler, status_code=400)
    if len(treffer) == 1:
        return _anmelden(request, db, treffer[0])
    # Mehrere Personen mit derselben E-Mail (z. B. Familie): Auswahl
    personen = []
    for t in treffer:
        m = db.query(Member).filter(Member.id == t.member_id).first()
        if m:
            personen.append({"id": t.id, "name": m.full_name})
    return _render(request, "portal/wahl.html", None, personen=personen,
                   wahl=_wahl.dumps([t.id for t in treffer]))


@router.post("/wahl")
def wahl(request: Request, wahl: str = Form(""), token_id: int = Form(0), db: Session = Depends(get_db)):
    try:
        ids = _wahl.loads(wahl, max_age=600)
    except (BadSignature, SignatureExpired):
        return RedirectResponse("/portal/login", status_code=303)
    if token_id not in ids:
        return RedirectResponse("/portal/login", status_code=303)
    t = db.query(PortalToken).filter(PortalToken.id == token_id, PortalToken.verwendet_am.is_(None)).first()
    if not t or t.gueltig_bis < datetime.now():
        return RedirectResponse("/portal/login", status_code=303)
    return _anmelden(request, db, t)


@router.get("/l/{token}", response_class=HTMLResponse)
def link_bestaetigen(request: Request, token: str, db: Session = Depends(get_db)):
    """Link aus E-Mail/QR: erst bestätigen (POST) – Virenscanner in Mailprogrammen
    rufen Links vorab auf und würden einen Einmal-Link sonst verbrauchen."""
    t = pa.token_finden(db, token)
    if not t:
        return _render(request, "portal/link_ungueltig.html", None, status_code=410)
    m = db.query(Member).filter(Member.id == t.member_id).first()
    return _render(request, "portal/link.html", None, token=token, person=m, zweck=t.zweck)


@router.post("/l/{token}")
def link_anmelden(request: Request, token: str, db: Session = Depends(get_db)):
    t = pa.token_finden(db, token)
    if not t:
        return _render(request, "portal/link_ungueltig.html", None, status_code=410)
    return _anmelden(request, db, t)


@router.get("/foto")
def eigenes_foto(member: Member = Depends(pa.require_kunde)):
    """Eigenes Mitgliederfoto (die Fotos unter /uploads sind nur für Mitarbeiter)."""
    from fastapi.responses import FileResponse
    from app.services.fotos import foto_datei
    pfad = foto_datei(os.path.basename(member.photo_path or "")) if member.photo_path else None
    if not pfad:
        raise HTTPException(status_code=404, detail="Kein Foto")
    return FileResponse(pfad, headers={"Cache-Control": "private, max-age=600"})


@router.post("/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    s = pa.sitzung_finden(request, db)
    if s:
        s.beendet_am = datetime.now()
        db.commit()
    resp = RedirectResponse("/portal/login", status_code=303)
    resp.delete_cookie(pa.COOKIE, path="/portal")
    return resp


# ── Daten für die Seiten ─────────────────────────────────────────────────────
def _vertraege(db: Session, member: Member) -> list[MemberContract]:
    return db.query(MemberContract).filter(MemberContract.member_id == member.id) \
        .order_by(MemberContract.start_date.desc()).all()


def _t595_relevant(vertraege: list[MemberContract]) -> bool:
    return any(c.is_active and c.contract_type and (c.contract_type.tarif595_art or "")
               and (not c.end_date or c.end_date >= date.today()) for c in vertraege)


def _rechnungen(db: Session, member: Member) -> list[Invoice]:
    return db.query(Invoice).filter(Invoice.member_id == member.id,
                                    Invoice.status.notin_(("draft", "cancelled"))) \
        .order_by(Invoice.date.desc(), Invoice.id.desc()).all()


# ── Start ────────────────────────────────────────────────────────────────────
@router.get("/", response_class=HTMLResponse)
def start(request: Request, db: Session = Depends(get_db), member: Member = Depends(pa.require_kunde)):
    from app.services.tarif595 import member_status
    vertraege = _vertraege(db, member)
    gueltig = [c for c in vertraege if c.is_valid]
    kuenftig = [c for c in vertraege if c.is_active and c.start_date > date.today()]
    offen = db.query(CheckIn).filter(CheckIn.member_id == member.id, CheckIn.checkout_time.is_(None)) \
        .order_by(CheckIn.checkin_time.desc()).first()
    monat_start = date.today().replace(day=1)
    besuche_monat = db.query(CheckIn).filter(CheckIn.member_id == member.id,
                                             CheckIn.checkin_time >= datetime.combine(monat_start, datetime.min.time())).count()
    rechnungen = _rechnungen(db, member)
    offen_betrag = round(sum(max(0.0, (i.total or 0) - (i.paid_amount or 0)) for i in rechnungen), 2)
    training = None
    try:
        from app.services.training import zusammenfassung
        training = zusammenfassung(db, member.id)
    except Exception:  # Trainingsmodul fehlt oder Fehler: Startseite trotzdem zeigen
        training = None
    anfragen = db.query(PortalAnfrage).filter(PortalAnfrage.member_id == member.id) \
        .order_by(PortalAnfrage.id.desc()).limit(3).all()
    return _render(request, "portal/start.html", member, "start",
                   gueltig=gueltig, kuenftig=kuenftig, eingecheckt=offen, besuche_monat=besuche_monat,
                   offen_betrag=offen_betrag, training=training, anfragen=anfragen,
                   daten_fehlen=_t595_relevant(vertraege) and member_status(member) != "complete",
                   angebote=db.query(ContractType).filter(ContractType.im_portal == True,  # noqa: E712
                                                          ContractType.is_active == True).count())  # noqa: E712


# ── Ausweis ──────────────────────────────────────────────────────────────────
def _qr_svg(text: str) -> str:
    import qrcode
    import qrcode.image.svg
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, border=2,
                      error_correction=qrcode.constants.ERROR_CORRECT_M)
    buf = io.BytesIO()
    img.save(buf)
    svg = buf.getvalue().decode("utf-8")
    return svg[svg.index("<svg"):]


@router.get("/ausweis", response_class=HTMLResponse)
def ausweis(request: Request, db: Session = Depends(get_db), member: Member = Depends(pa.require_kunde)):
    vertraege = [c for c in _vertraege(db, member) if c.is_valid]
    offen = db.query(CheckIn).filter(CheckIn.member_id == member.id, CheckIn.checkout_time.is_(None)).first()
    return _render(request, "portal/ausweis.html", member, "ausweis",
                   qr=_qr_svg(pa.qr_inhalt(member)), gueltig=vertraege, eingecheckt=offen)


@router.get("/besuche", response_class=HTMLResponse)
def besuche(request: Request, db: Session = Depends(get_db), member: Member = Depends(pa.require_kunde)):
    liste = db.query(CheckIn).filter(CheckIn.member_id == member.id) \
        .order_by(CheckIn.checkin_time.desc()).limit(60).all()
    return _render(request, "portal/besuche.html", member, "start", besuche=liste)


# ── Dokumente ────────────────────────────────────────────────────────────────
@router.get("/dokumente", response_class=HTMLResponse)
def dokumente(request: Request, db: Session = Depends(get_db), member: Member = Depends(pa.require_kunde)):
    from app.models.dokument import VertragsDokument
    from app.models.tarif595 import Tarif595Beleg
    belege = db.query(Tarif595Beleg).filter(Tarif595Beleg.member_id == member.id,
                                            Tarif595Beleg.status == "confirmed") \
        .order_by(Tarif595Beleg.id.desc()).all()
    vertraege_pdf = db.query(VertragsDokument).filter(VertragsDokument.member_id == member.id,
                                                      VertragsDokument.geloescht_am.is_(None)) \
        .order_by(VertragsDokument.id.desc()).all()
    return _render(request, "portal/dokumente.html", member, "dokumente",
                   rechnungen=_rechnungen(db, member), belege=belege, vertraege_pdf=vertraege_pdf)


def _pdf_antwort(data_or_path, filename: str):
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
               "Content-Disposition": f'inline; filename="{filename}"'}
    if isinstance(data_or_path, (bytes, bytearray)):
        return Response(bytes(data_or_path), media_type="application/pdf", headers=headers)
    with open(data_or_path, "rb") as fh:
        return Response(fh.read(), media_type="application/pdf", headers=headers)


@router.get("/rechnungen/{invoice_id}.pdf")
def rechnung_pdf(invoice_id: int, db: Session = Depends(get_db), member: Member = Depends(pa.require_kunde)):
    inv = db.query(Invoice).filter(Invoice.id == invoice_id, Invoice.member_id == member.id,
                                   Invoice.status.notin_(("draft", "cancelled"))).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Rechnung nicht gefunden")
    from app.services.pdf_service import generate_invoice_pdf
    from app.services.qr_rechnung import stelle_referenz_sicher
    stelle_referenz_sicher(inv, db)
    return _pdf_antwort(generate_invoice_pdf(inv), f"Rechnung_{inv.invoice_nr}.pdf")


@router.get("/belege/{beleg_id}.pdf")
def beleg_pdf(beleg_id: int, db: Session = Depends(get_db), member: Member = Depends(pa.require_kunde)):
    from app.models.tarif595 import Tarif595Beleg
    from app.services import tarif595_docs as docs
    b = db.query(Tarif595Beleg).filter(Tarif595Beleg.id == beleg_id, Tarif595Beleg.member_id == member.id,
                                       Tarif595Beleg.status == "confirmed").first()
    if not b or not b.data:
        raise HTTPException(status_code=404, detail="Beleg nicht gefunden")
    try:
        data = docs.kundendokumente_pdf(b.data, b.xml) if b.xml else docs.beleg_pdf(b.data)
    except docs.Tarif595DataError:
        raise HTTPException(status_code=422, detail="Beleg kann nicht erstellt werden – bitte am Empfang melden.")
    return _pdf_antwort(data, f"Rueckforderungsbeleg_{b.invoice_no}.pdf")


@router.get("/vertraege/{dok_id}.pdf")
def vertrag_pdf(dok_id: int, db: Session = Depends(get_db), member: Member = Depends(pa.require_kunde)):
    from app.models.dokument import VertragsDokument
    from app.services import vertragsdokumente as vd
    d = db.query(VertragsDokument).filter(VertragsDokument.id == dok_id, VertragsDokument.member_id == member.id,
                                          VertragsDokument.geloescht_am.is_(None)).first()
    if not d:
        raise HTTPException(status_code=404, detail="Dokument nicht gefunden")
    try:
        pfad = vd.pfad(d.datei)
    except vd.DokumentFehler:
        raise HTTPException(status_code=404, detail="Dokument nicht gefunden")
    if not os.path.isfile(pfad):
        raise HTTPException(status_code=404, detail="Dokument nicht gefunden")
    return _pdf_antwort(pfad, vd.download_name(d, member))


# ── Profil / Daten ergänzen ──────────────────────────────────────────────────
PROFIL_FELDER = [
    ("anrede", "Anrede"), ("strasse", "Strasse"), ("hausnr", "Hausnummer"), ("plz", "PLZ"), ("ort", "Ort"),
    ("telefon_privat", "Telefon privat"), ("mobile", "Mobile"), ("geburtsdatum", "Geburtsdatum"),
    ("geschlecht", "Geschlecht"), ("krankenkasse", "Krankenkasse"), ("krankenkasse_gln", "GLN Krankenkasse"),
    ("versicherten_nr", "Versichertennummer"), ("ahv_nr", "AHV-Nummer"),
]


def _profil_ctx(db: Session, member: Member, request: Request):
    from app.services.tarif595 import INSURER_NAMES, member_checklist, member_status
    vertraege = _vertraege(db, member)
    sitzungen = db.query(PortalSitzung).filter(PortalSitzung.member_id == member.id,
                                               PortalSitzung.beendet_am.is_(None),
                                               PortalSitzung.gueltig_bis >= datetime.now()) \
        .order_by(PortalSitzung.zuletzt_am.desc()).all()
    return dict(versicherer=[n for n, _ in INSURER_NAMES], checklist=member_checklist(member),
                t595_status=member_status(member), t595_relevant=_t595_relevant(vertraege),
                sitzungen=sitzungen, aktuelle_sitzung=getattr(request.state, "portal_sitzung_id", None))


@router.get("/profil", response_class=HTMLResponse)
def profil(request: Request, ergaenzen: int = 0, gespeichert: int = 0, db: Session = Depends(get_db),
           member: Member = Depends(pa.require_kunde)):
    return _render(request, "portal/profil.html", member, "profil", fehler={}, ergaenzen=ergaenzen,
                   gespeichert=gespeichert, **_profil_ctx(db, member, request))


@router.post("/profil", response_class=HTMLResponse)
def profil_speichern(
    request: Request,
    anrede: str = Form(""), strasse: str = Form(""), hausnr: str = Form(""), plz: str = Form(""), ort: str = Form(""),
    telefon_privat: str = Form(""), mobile: str = Form(""), geburtsdatum: str = Form(""),
    geschlecht: str = Form(""), krankenkasse: str = Form(""), krankenkasse_andere: str = Form(""),
    versicherten_nr: str = Form(""), ahv_nr: str = Form(""), ergaenzen: int = Form(0),
    db: Session = Depends(get_db), member: Member = Depends(pa.require_kunde),
):
    from app.routers.members import OTHER_INSURER, _insurance_values
    from app.services.tarif595 import INSURER_GLN
    fehler = {}
    gd = None
    if geburtsdatum.strip():
        try:
            gd = date.fromisoformat(geburtsdatum.strip())
            if gd > date.today() or gd.year < 1900:
                fehler["geburtsdatum"] = "Bitte ein gültiges Geburtsdatum eingeben."
        except ValueError:
            fehler["geburtsdatum"] = "Bitte ein gültiges Geburtsdatum eingeben."
    if krankenkasse and krankenkasse != OTHER_INSURER and krankenkasse not in INSURER_GLN:
        krankenkasse = ""
    # GLN der Kasse nur aus der Liste; bei «andere» bleibt eine bestehende GLN erhalten
    gln = member.krankenkasse_gln if krankenkasse == OTHER_INSURER else ""
    werte, ins_fehler = _insurance_values(geschlecht, ahv_nr, versicherten_nr, krankenkasse,
                                          krankenkasse_andere, gln or "")
    fehler.update(ins_fehler)
    plz_s = plz.strip()
    if plz_s and not (plz_s.isdigit() and 4 <= len(plz_s) <= 5):
        fehler["plz"] = "Bitte eine gültige Postleitzahl eingeben."
    if fehler:
        member_entwurf = {"anrede": anrede, "strasse": strasse, "hausnr": hausnr, "plz": plz, "ort": ort,
                          "telefon_privat": telefon_privat, "mobile": mobile, "geburtsdatum": geburtsdatum,
                          "geschlecht": geschlecht, "krankenkasse": krankenkasse,
                          "krankenkasse_andere": krankenkasse_andere, "versicherten_nr": versicherten_nr,
                          "ahv_nr": ahv_nr}
        return _render(request, "portal/profil.html", member, "profil", fehler=fehler, entwurf=member_entwurf,
                       ergaenzen=ergaenzen, gespeichert=0, status_code=400, **_profil_ctx(db, member, request))
    neu = {
        "anrede": anrede if anrede in ("Herr", "Frau", "") else member.anrede,
        "strasse": strasse.strip()[:150] or None, "hausnr": hausnr.strip()[:20] or None,
        "plz": plz_s[:10] or None, "ort": ort.strip()[:100] or None,
        "telefon_privat": telefon_privat.strip()[:30] or None, "mobile": mobile.strip()[:30] or None,
        "geburtsdatum": gd, **werte,
    }
    if neu["anrede"] == "":
        neu["anrede"] = None
    for feld, wert in neu.items():
        alt = getattr(member, feld)
        if (alt or None) != (wert or None):
            db.add(PortalAenderung(member_id=member.id, feld=feld,
                                   alt=str(alt) if alt is not None else None,
                                   neu=str(wert) if wert is not None else None))
            setattr(member, feld, wert)
    db.commit()
    return RedirectResponse("/portal/profil?gespeichert=1" + ("&ergaenzen=1" if ergaenzen else ""), status_code=303)


@router.post("/geraete/{sitzung_id}/abmelden")
def geraet_abmelden(request: Request, sitzung_id: int, db: Session = Depends(get_db),
                    member: Member = Depends(pa.require_kunde)):
    s = db.query(PortalSitzung).filter(PortalSitzung.id == sitzung_id, PortalSitzung.member_id == member.id).first()
    if not s:
        raise HTTPException(status_code=404)
    s.beendet_am = datetime.now()
    db.commit()
    if s.id == getattr(request.state, "portal_sitzung_id", None):
        resp = RedirectResponse("/portal/login", status_code=303)
        resp.delete_cookie(pa.COOKIE, path="/portal")
        return resp
    return RedirectResponse("/portal/profil#geraete", status_code=303)


# ── Angebote, Bestellungen, Abo-Änderungen ───────────────────────────────────
ZAHLUNGSARTEN = {"rechnung": "Rechnung mit QR-Code", "empfang": "Am Empfang (Karte, TWINT oder bar)"}
AENDERUNGSARTEN = {
    "timestop": "Time-Stop (Pause)", "verlaengerung": "Verlängerung", "wechsel": "Wechsel auf ein anderes Angebot",
    "kuendigung": "Kündigung", "sonstiges": "Anderes Anliegen",
}


def _angebote(db: Session) -> list[ContractType]:
    return db.query(ContractType).filter(ContractType.im_portal == True,  # noqa: E712
                                         ContractType.is_active == True) \
        .order_by(ContractType.price).all()  # noqa: E712


@router.get("/angebote", response_class=HTMLResponse)
def angebote(request: Request, db: Session = Depends(get_db), member: Member = Depends(pa.require_kunde)):
    liste = _angebote(db)
    gruppen = [(k, lbl, [t for t in liste if t.art == k]) for k, lbl in
               (("abo", "Abos"), ("kurs", "Kurse"), ("karte", "Stempelkarten"))]
    return _render(request, "portal/angebote.html", member, "start", gruppen=[g for g in gruppen if g[2]])


def _angebot_or_404(db: Session, type_id: int) -> ContractType:
    t = db.query(ContractType).filter(ContractType.id == type_id, ContractType.im_portal == True,  # noqa: E712
                                      ContractType.is_active == True).first()  # noqa: E712
    if not t:
        raise HTTPException(status_code=404, detail="Angebot nicht gefunden")
    return t


@router.get("/bestellen/{type_id}", response_class=HTMLResponse)
def bestellen_form(request: Request, type_id: int, db: Session = Depends(get_db),
                   member: Member = Depends(pa.require_kunde)):
    t = _angebot_or_404(db, type_id)
    return _render(request, "portal/bestellen.html", member, "start", angebot=t, fehler=None,
                   zahlungsarten=ZAHLUNGSARTEN, werte={"menge": (t.menge_min or 10) if t.menge_frei else "",
                                                       "start": date.today().isoformat(), "zahlungsart": "rechnung"})


@router.post("/bestellen/{type_id}", response_class=HTMLResponse)
def bestellen(request: Request, type_id: int, menge: str = Form(""), start: str = Form(""),
              zahlungsart: str = Form("rechnung"), nachricht: str = Form(""),
              db: Session = Depends(get_db), member: Member = Depends(pa.require_kunde)):
    t = _angebot_or_404(db, type_id)
    werte = {"menge": menge, "start": start, "zahlungsart": zahlungsart, "nachricht": nachricht}
    fehler = None
    menge_n = int(menge) if menge.strip().isdigit() else None
    if t.menge_frei:
        fehler = t.menge_fehler(menge_n)
    else:
        menge_n = None
    start_d = None
    if not fehler:
        try:
            start_d = date.fromisoformat(start) if start else date.today()
        except ValueError:
            fehler = "Bitte ein gültiges Startdatum wählen."
    if not fehler and (start_d < date.today() or start_d > date.today() + timedelta(days=180)):
        fehler = "Der Start muss zwischen heute und in 6 Monaten liegen."
    if zahlungsart not in ZAHLUNGSARTEN:
        zahlungsart = "rechnung"
    if not fehler and db.query(PortalAnfrage).filter(PortalAnfrage.member_id == member.id,
                                                     PortalAnfrage.status == "offen").count() >= 5:
        fehler = "Sie haben bereits mehrere offene Anfragen. Bitte warten Sie auf unsere Rückmeldung."
    if fehler:
        return _render(request, "portal/bestellen.html", member, "start", angebot=t, fehler=fehler,
                       zahlungsarten=ZAHLUNGSARTEN, werte=werte, status_code=400)
    db.add(PortalAnfrage(member_id=member.id, typ="bestellung", contract_type_id=t.id, menge=menge_n,
                         preis=t.preis_fuer(menge_n), start=start_d, zahlungsart=zahlungsart,
                         nachricht=nachricht.strip()[:1000] or None))
    db.commit()
    return RedirectResponse("/portal/anfragen?neu=1", status_code=303)


def _vertrag_or_404(db: Session, member: Member, contract_id: int) -> MemberContract:
    c = db.query(MemberContract).filter(MemberContract.id == contract_id,
                                        MemberContract.member_id == member.id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Vertrag nicht gefunden")
    return c


@router.get("/abo/{contract_id}/aenderung", response_class=HTMLResponse)
def aenderung_form(request: Request, contract_id: int, art: str = "", db: Session = Depends(get_db),
                   member: Member = Depends(pa.require_kunde)):
    c = _vertrag_or_404(db, member, contract_id)
    return _render(request, "portal/aenderung.html", member, "start", vertrag=c, arten=AENDERUNGSARTEN,
                   angebote=_angebote(db), fehler=None, werte={"art": art if art in AENDERUNGSARTEN else ""})


@router.post("/abo/{contract_id}/aenderung", response_class=HTMLResponse)
def aenderung(request: Request, contract_id: int, art: str = Form(""), von: str = Form(""), bis: str = Form(""),
              wechsel_type_id: str = Form(""), nachricht: str = Form(""),
              db: Session = Depends(get_db), member: Member = Depends(pa.require_kunde)):
    c = _vertrag_or_404(db, member, contract_id)
    werte = {"art": art, "von": von, "bis": bis, "wechsel_type_id": wechsel_type_id, "nachricht": nachricht}
    fehler = None
    von_d = bis_d = None
    if art not in AENDERUNGSARTEN:
        fehler = "Bitte wählen Sie, was Sie ändern möchten."
    elif art == "timestop":
        try:
            von_d, bis_d = date.fromisoformat(von), date.fromisoformat(bis)
            if von_d < date.today() or bis_d < von_d:
                fehler = "Bitte einen Zeitraum ab heute wählen (bis nach von)."
        except ValueError:
            fehler = "Bitte von und bis für den Time-Stop angeben."
    elif art == "kuendigung" and von:
        try:
            von_d = date.fromisoformat(von)
        except ValueError:
            fehler = "Bitte ein gültiges Datum wählen."
    elif art == "sonstiges" and not nachricht.strip():
        fehler = "Bitte beschreiben Sie Ihr Anliegen."
    wechsel = None
    if not fehler and art == "wechsel":
        wechsel = next((t for t in _angebote(db) if str(t.id) == wechsel_type_id), None)
        if not wechsel:
            fehler = "Bitte das gewünschte Angebot wählen."
    if fehler:
        return _render(request, "portal/aenderung.html", member, "start", vertrag=c, arten=AENDERUNGSARTEN,
                       angebote=_angebote(db), fehler=fehler, werte=werte, status_code=400)
    if art == "verlaengerung":
        # Vorbelegung für den Empfang: gleiches Angebot, Start nach Vertragsende
        wechsel = c.contract_type
        von_d = (c.end_date + timedelta(days=1)) if c.end_date and c.end_date >= date.today() else date.today()
    db.add(PortalAnfrage(member_id=member.id, typ="aenderung", art=art, contract_id=c.id,
                         contract_type_id=wechsel.id if wechsel else None, start=von_d, bis=bis_d,
                         nachricht=nachricht.strip()[:1000] or None))
    db.commit()
    return RedirectResponse("/portal/anfragen?neu=1", status_code=303)


@router.get("/anfragen", response_class=HTMLResponse)
def anfragen(request: Request, neu: int = 0, db: Session = Depends(get_db), member: Member = Depends(pa.require_kunde)):
    liste = db.query(PortalAnfrage).filter(PortalAnfrage.member_id == member.id) \
        .order_by(PortalAnfrage.id.desc()).limit(50).all()
    typen = {t.id: t for t in db.query(ContractType).all()}
    vertraege = {c.id: c for c in _vertraege(db, member)}
    return _render(request, "portal/anfragen.html", member, "start", anfragen=liste, typen=typen,
                   vertraege=vertraege, arten=AENDERUNGSARTEN, zahlungsarten=ZAHLUNGSARTEN, neu=neu)


@router.post("/anfragen/{anfrage_id}/zurueckziehen")
def anfrage_zurueckziehen(anfrage_id: int, db: Session = Depends(get_db), member: Member = Depends(pa.require_kunde)):
    a = db.query(PortalAnfrage).filter(PortalAnfrage.id == anfrage_id, PortalAnfrage.member_id == member.id,
                                       PortalAnfrage.status == "offen").first()
    if not a:
        raise HTTPException(status_code=404)
    a.status = "zurueckgezogen"
    a.bearbeitet_am = datetime.now()
    db.commit()
    return RedirectResponse("/portal/anfragen", status_code=303)


@router.get("/qr.json")
def qr_json(db: Session = Depends(get_db), member: Member = Depends(pa.require_kunde)):
    """Für die App: aktueller QR-Inhalt (z. B. nach Ersatz durch den Empfang)."""
    return JSONResponse({"qr": pa.qr_inhalt(member)}, headers={"Cache-Control": "no-store"})
