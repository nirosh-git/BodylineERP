"""Bank: Bankabgleich (camt/EBICS) und EBICS-Einrichtung (Rolle Büro).

- /bank/          Bankabgleich: Kennzahlen, Bewegungen mit Filtern, Zuordnen/Ignorieren/Rückgängig,
                  Abrufen per EBICS, Upload camt.053/054 (XML/ZIP) oder CSV/Excel
- /bank/ebics     EBICS einrichten: Bankparameter → INI/HIA → Briefe → HPB → Testabruf, Protokoll
"""
import logging
from datetime import date, timedelta
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app import config
from app.auth import require_buero
from app.database import get_db
from app.models.bank import BEWEGUNG_STATUS, EBICS_STATUS, BankBewegung, EbicsVerbindung  # noqa: F401 (Tabellen registrieren)
from app.models.invoice import Invoice
from app.services import bankabgleich as ba
from app.services.bankkanal import datei as datei_kanal
from app.services.bankkanal import ebics as ebics_client
from app.services.bankkanal import ebics_protokoll
from app.templates_config import get_templates

router = APIRouter(prefix="/bank", tags=["bank"])
templates = get_templates()
log = logging.getLogger("bodyline.bank")

MAX_UPLOAD = 25 * 1024 * 1024


def _redirect(url: str, ok: str = "", fehler: str = "", info: str = "") -> RedirectResponse:
    teile = []
    if ok:
        teile.append(f"ok={quote(ok[:900])}")
    if fehler:
        teile.append(f"fehler={quote(fehler[:900])}")
    if info:
        teile.append(f"info={quote(info[:900])}")
    if teile:
        url += ("&" if "?" in url else "?") + "&".join(teile)
    return RedirectResponse(url=url, status_code=303)


def _ctx(request: Request, user, **kw):
    kw.update({"request": request, "current_user": user, "ok": request.query_params.get("ok", ""),
               "fehler": request.query_params.get("fehler", ""), "info": request.query_params.get("info", ""),
               "starthinweis": ebics_client.STARTHINWEIS})
    return kw


def _datum(wert: str) -> Optional[date]:
    try:
        return date.fromisoformat((wert or "").strip()) if wert else None
    except ValueError:
        return None


def _sicheres_ziel(back: str) -> str:
    return back if (back or "").startswith("/bank") else "/bank/"


SCHRITTE = {"schluessel": "Schlüssel erzeugen", "ini": "INI", "hia": "HIA", "hpb": "Bankschlüssel (HPB)"}


def _protokolltext(e: Exception) -> str:
    text = str(e)
    if getattr(e, "code", None):
        text += f" (EBICS-Code {e.code}{', ' + e.meaning if getattr(e, 'meaning', None) else ''})"
    return text


def _ebics_fehlertext(e: Exception) -> str:
    if getattr(e, "unerreichbar", False):
        return ebics_client.STARTHINWEIS
    text = str(e)
    if getattr(e, "code", None):
        text += f" (EBICS-Code {e.code}{', ' + e.meaning if getattr(e, 'meaning', None) else ''})"
    return text


# ── Bankabgleich ─────────────────────────────────────────────────────────────
@router.get("/", response_class=HTMLResponse)
def abgleich(request: Request, status: str = "offen", richtung: str = "", q: str = "", von: str = "",
             bis: str = "", db: Session = Depends(get_db), user=Depends(require_buero)):
    if status not in BEWEGUNG_STATUS and status != "alle":
        status = "offen"
    query = db.query(BankBewegung)
    if status != "alle":
        query = query.filter(BankBewegung.status == status)
    if richtung in ("CRDT", "DBIT"):
        query = query.filter(BankBewegung.richtung == richtung)
    d_von, d_bis = _datum(von), _datum(bis)
    if d_von:
        query = query.filter(BankBewegung.buchungsdatum >= d_von)
    if d_bis:
        query = query.filter(BankBewegung.buchungsdatum <= d_bis)
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(or_(BankBewegung.gegenpartei.ilike(like), BankBewegung.text.ilike(like),
                                 BankBewegung.referenz.ilike(like.replace(" ", ""))))
    total = query.count()
    bewegungen = query.order_by(BankBewegung.buchungsdatum.desc(), BankBewegung.id.desc()).limit(300).all()

    offene = ba.offene_rechnungen(db)
    je_ref = ba.rechnungen_je_ref(db)
    vorschlaege = {b.id: ba.vorschlaege(b, offene, je_ref) for b in bewegungen
                   if b.status == "offen" and b.ist_eingang}
    rechnungen = {}
    ids = {b.invoice_id for b in bewegungen if b.invoice_id}
    if ids:
        rechnungen = {i.id: i for i in db.query(Invoice).filter(Invoice.id.in_(ids)).all()}
    zaehler = dict(db.query(BankBewegung.status, func.count(BankBewegung.id)).group_by(BankBewegung.status).all())
    v = ba.verbindung(db)
    heute = date.today()
    return templates.TemplateResponse("bank/abgleich.html", _ctx(
        request, user, bewegungen=bewegungen, total=total, status=status, richtung=richtung, q=q, von=von,
        bis=bis, vorschlaege=vorschlaege, offene=offene, rechnungen=rechnungen, kpi=ba.kpis(db),
        zaehler=zaehler, verbindung=v, ebics_aktiv=bool(v and v.stufe == "aktiv"),
        abruf_von=(heute - timedelta(days=config.EBICS_ABRUF_TAGE)).isoformat(), abruf_bis=heute.isoformat(),
        status_map=BEWEGUNG_STATUS))


@router.post("/abrufen")
def abrufen(von: str = Form(""), bis: str = Form(""), db: Session = Depends(get_db), user=Depends(require_buero)):
    try:
        stats = ba.abrufen_ebics(db, _datum(von), _datum(bis), benutzer=user.username)
    except ba.AbgleichFehler as e:
        return _redirect("/bank/", fehler=str(e))
    except ebics_client.EbicsSidecarError as e:
        return _redirect("/bank/", fehler="EBICS-Abruf fehlgeschlagen: " + _ebics_fehlertext(e))
    except Exception as e:  # noqa: BLE001
        db.rollback()
        log.exception("EBICS-Abruf")
        return _redirect("/bank/", fehler=f"EBICS-Abruf fehlgeschlagen: {e}")
    return _redirect("/bank/", ok="EBICS-Abruf: " + ba.meldung(stats),
                     fehler=" · ".join(stats.get("fehler") or []))


@router.post("/upload")
async def upload(file: UploadFile = File(...), db: Session = Depends(get_db), user=Depends(require_buero)):
    name = file.filename or "auszug"
    inhalt = await file.read(MAX_UPLOAD + 1)
    if not inhalt:
        return _redirect("/bank/", fehler="Die Datei ist leer.")
    if len(inhalt) > MAX_UPLOAD:
        return _redirect("/bank/", fehler="Die Datei ist zu gross (max. 25 MB).")
    try:
        if datei_kanal.ist_camt_upload(name, inhalt):
            abruf = datei_kanal.DateiKanal([(name, inhalt)]).auszuege_holen()
            stats = ba.importieren(db, abruf, benutzer=user.username)
        elif name.lower().endswith((".csv", ".xlsx", ".xls", ".txt")):
            stats = ba.csv_importieren(db, name, inhalt, benutzer=user.username)
        else:
            return _redirect("/bank/", fehler="Unbekanntes Format. Erlaubt: camt.053/054 (XML oder ZIP), CSV, Excel.")
    except datei_kanal.DateiFehler as e:
        return _redirect("/bank/", fehler=str(e))
    except Exception as e:  # noqa: BLE001
        db.rollback()
        log.exception("Bank-Upload")
        return _redirect("/bank/", fehler=f"Datei konnte nicht gelesen werden: {e}")
    if stats.get("fehler") and not stats.get("neu") and not stats.get("doppelt"):
        return _redirect("/bank/", fehler=" · ".join(stats["fehler"]))
    return _redirect("/bank/", ok=f"{name}: " + ba.meldung(stats), fehler=" · ".join(stats.get("fehler") or []))


@router.post("/auto")
def auto(db: Session = Depends(get_db), user=Depends(require_buero)):
    n = ba.auto_zuordnen(db, user.username)
    ba.protokoll(db, "auto", True, f"{n} Bewegung(en) automatisch zugeordnet.", anzahl=n, benutzer=user.username)
    db.commit()
    return _redirect("/bank/", ok=f"{n} Bewegung(en) automatisch zugeordnet." if n else "",
                     info="" if n else "Keine weiteren Eingänge mit passender QR-Referenz.")


def _bewegung(db: Session, bew_id: int) -> BankBewegung:
    bew = db.get(BankBewegung, bew_id)
    if bew is None:
        raise HTTPException(status_code=404, detail="Bankbewegung nicht gefunden")
    return bew


@router.post("/bewegung/{bew_id}/zuordnen")
def bewegung_zuordnen(bew_id: int, invoice_id: int = Form(0), back: str = Form("/bank/"),
                      db: Session = Depends(get_db), user=Depends(require_buero)):
    bew = _bewegung(db, bew_id)
    inv = db.get(Invoice, invoice_id) if invoice_id else None
    if inv is None:
        return _redirect(_sicheres_ziel(back), fehler="Bitte eine Rechnung wählen.")
    try:
        ba.zuordnen(db, bew, inv, user.username, art="manuell")
        db.commit()
    except ba.AbgleichFehler as e:
        db.rollback()
        return _redirect(_sicheres_ziel(back), fehler=str(e))
    status = {"paid": "bezahlt", "partial": "teilbezahlt"}.get(inv.status, inv.status)
    return _redirect(_sicheres_ziel(back), ok=f"CHF {bew.betrag:.2f} Rechnung {inv.invoice_nr} zugeordnet "
                                            f"(Rechnung jetzt {status}).")


@router.post("/bewegung/{bew_id}/ignorieren")
def bewegung_ignorieren(bew_id: int, back: str = Form("/bank/"), db: Session = Depends(get_db),
                        user=Depends(require_buero)):
    bew = _bewegung(db, bew_id)
    try:
        ba.ignorieren(db, bew, user.username)
        db.commit()
    except ba.AbgleichFehler as e:
        return _redirect(_sicheres_ziel(back), fehler=str(e))
    return _redirect(_sicheres_ziel(back), ok="Bewegung ignoriert.")


@router.post("/bewegung/{bew_id}/oeffnen")
def bewegung_oeffnen(bew_id: int, back: str = Form("/bank/"), db: Session = Depends(get_db),
                     user=Depends(require_buero)):
    bew = _bewegung(db, bew_id)
    try:
        ba.wieder_oeffnen(db, bew)
        db.commit()
    except ba.AbgleichFehler as e:
        return _redirect(_sicheres_ziel(back), fehler=str(e))
    return _redirect(_sicheres_ziel(back), ok="Bewegung wieder geöffnet.")


@router.post("/bewegung/{bew_id}/rueckgaengig")
def bewegung_rueckgaengig(bew_id: int, back: str = Form("/bank/"), db: Session = Depends(get_db),
                          user=Depends(require_buero)):
    bew = _bewegung(db, bew_id)
    try:
        ba.rueckgaengig(db, bew, user.username)
        db.commit()
    except ba.AbgleichFehler as e:
        db.rollback()
        return _redirect(_sicheres_ziel(back), fehler=str(e))
    return _redirect(_sicheres_ziel(back), ok="Zuordnung aufgehoben, Zahlung gelöscht.")


# ── EBICS einrichten ─────────────────────────────────────────────────────────
@router.get("/ebics", response_class=HTMLResponse)
def ebics_seite(request: Request, db: Session = Depends(get_db), user=Depends(require_buero)):
    v = ba.verbindung(db)
    sidecar = ebics_client.erreichbar()
    return templates.TemplateResponse("bank/ebics.html", _ctx(
        request, user, v=v, sidecar=sidecar, passwort_ok=ebics_client.passwort_ok(),
        protokolle=ba.letzte_protokolle(db), sidecar_url=config.EBICS_SIDECAR_URL,
        ebics_auto=config.EBICS_AUTO, auto_stunden=config.EBICS_AUTO_STUNDEN, status_map=EBICS_STATUS,
        firma_iban=config.FIRMA_IBAN))


@router.post("/ebics/verbindung")
def ebics_verbindung(bezeichnung: str = Form(""), bank_name: str = Form(""), iban: str = Form(""),
                     host_id: str = Form(""), host_url: str = Form(""), partner_id: str = Form(""),
                     user_id: str = Form(""), version: str = Form("VERSION_30"), is_certified: str = Form(""),
                     db: Session = Depends(get_db), user=Depends(require_buero)):
    try:
        v = ba.verbindung_speichern(db, {
            "bezeichnung": bezeichnung, "bank_name": bank_name, "iban": iban, "host_id": host_id,
            "host_url": host_url, "partner_id": partner_id, "user_id": user_id, "version": version,
            "is_certified": is_certified == "1"})
        db.flush()
        ba.protokoll(db, "parameter", True, f"Bankparameter gespeichert ({v.bank_name or 'Bank'}, Host {v.host_id or '-'}).",
                     verbindung_id=v.id, benutzer=user.username)
        db.commit()
    except ba.AbgleichFehler as e:
        db.rollback()
        return _redirect("/bank/ebics", fehler=str(e))
    if not v.parameter_vollstaendig:
        return _redirect("/bank/ebics", info="Gespeichert. Es fehlen noch Angaben (Host-ID, URL, Partner-ID, User-ID).")
    return _redirect("/bank/ebics", ok="Bankparameter gespeichert. Nächster Schritt: INI/HIA senden.")


def _ebics_schritt(db: Session, user, aktion: str, fn, ok_text: str, neue_stufe: Optional[str] = None,
                   hinweis: str = ""):
    v = ba.verbindung(db)
    if v is None or not v.parameter_vollstaendig:
        return None, _redirect("/bank/ebics", fehler="Zuerst die Bankparameter vollständig erfassen.")
    try:
        res = fn(v)
    except ebics_client.EbicsSidecarError as e:
        text = _ebics_fehlertext(e)
        if not e.unerreichbar:
            ba.fehler_setzen(v, f"{aktion.upper()}: {e}")
        ba.protokoll(db, aktion, False, _protokolltext(e), verbindung_id=v.id, benutzer=user.username)
        db.commit()
        if hinweis and not e.unerreichbar:
            text += " " + hinweis
        return None, _redirect("/bank/ebics", fehler=f"{SCHRITTE.get(aktion, aktion)} fehlgeschlagen: {text}")
    if neue_stufe:
        ba.stufe_setzen(v, neue_stufe)
    elif v.status == "fehler":
        ba.stufe_setzen(v, v.stufe)
    ba.protokoll(db, aktion, True, ok_text, verbindung_id=v.id, benutzer=user.username)
    db.commit()
    return res, None


@router.post("/ebics/ini-hia")
def ebics_ini_hia(db: Session = Depends(get_db), user=Depends(require_buero)):
    v = ba.verbindung(db)
    if v is None or not v.parameter_vollstaendig:
        return _redirect("/bank/ebics", fehler="Zuerst die Bankparameter vollständig erfassen.")
    if v.stufe in ("hia_gesendet", "aktiv"):
        return _redirect("/bank/ebics", info="INI und HIA sind bereits gesendet.")
    res, fehler = _ebics_schritt(db, user, "schluessel", ebics_client.keyring_create,
                                 "EBICS-Schlüssel erzeugt bzw. vorhanden (im Sidecar gespeichert).")
    if fehler:
        return fehler
    if ba.verbindung(db).stufe == "neu":
        _, fehler = _ebics_schritt(db, user, "ini", ebics_client.ini, "INI (Signaturschlüssel) an die Bank gesendet.",
                                   "ini_gesendet")
        if fehler:
            return fehler
    _, fehler = _ebics_schritt(db, user, "hia", ebics_client.hia,
                               "HIA (Authentifikations- und Verschlüsselungsschlüssel) an die Bank gesendet.",
                               "hia_gesendet")
    if fehler:
        return fehler
    return _redirect("/bank/ebics", ok="INI und HIA gesendet. Jetzt die Briefe drucken, unterschreiben und der Bank senden.")


@router.get("/ebics/briefe.pdf")
def ebics_briefe(db: Session = Depends(get_db), user=Depends(require_buero)):
    v = ba.verbindung(db)
    if v is None or v.stufe == "neu":
        return _redirect("/bank/ebics", fehler="Die Briefe gibt es erst, nachdem INI/HIA gesendet sind.")
    try:
        pdf = ebics_client.bank_letter_pdf(v)
    except ebics_client.EbicsSidecarError as e:
        ba.protokoll(db, "brief", False, _protokolltext(e), verbindung_id=v.id, benutzer=user.username)
        db.commit()
        return _redirect("/bank/ebics", fehler="Briefe konnten nicht erstellt werden: " + _ebics_fehlertext(e))
    ba.protokoll(db, "brief", True, "INI-/HIA-Briefe als PDF heruntergeladen.", verbindung_id=v.id,
                 benutzer=user.username)
    db.commit()
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="EBICS-Briefe-INI-HIA.pdf"'})


@router.post("/ebics/hpb")
def ebics_hpb(db: Session = Depends(get_db), user=Depends(require_buero)):
    v = ba.verbindung(db)
    if v is None or v.stufe not in ("hia_gesendet", "aktiv"):
        return _redirect("/bank/ebics", fehler="Zuerst INI und HIA senden und die Briefe der Bank schicken.")
    _, fehler = _ebics_schritt(db, user, "hpb", ebics_client.hpb,
                               "Bankschlüssel (HPB) abgeholt – Verbindung aktiv.", "aktiv",
                               hinweis="Ist die Verbindung von der Bank schon freigeschaltet? "
                                       "Details im Protokoll unten.")
    if fehler:
        return fehler
    return _redirect("/bank/ebics", ok="Bankschlüssel abgeholt – die Verbindung ist aktiv. Jetzt einen Testabruf machen.")


@router.post("/ebics/test")
def ebics_test(db: Session = Depends(get_db), user=Depends(require_buero)):
    heute = date.today()
    try:
        stats = ba.abrufen_ebics(db, heute - timedelta(days=7), heute, benutzer=user.username)
    except ba.AbgleichFehler as e:
        return _redirect("/bank/ebics", fehler=str(e))
    except ebics_client.EbicsSidecarError as e:
        return _redirect("/bank/ebics", fehler="Testabruf fehlgeschlagen: " + _ebics_fehlertext(e))
    return _redirect("/bank/ebics", ok="Testabruf (7 Tage) erfolgreich: " + ba.meldung(stats))


@router.post("/ebics/auftragsarten")
def ebics_auftragsarten(db: Session = Depends(get_db), user=Depends(require_buero)):
    v = ba.verbindung(db)
    if v is None or v.stufe != "aktiv":
        return _redirect("/bank/ebics", fehler="Erst nach der Freischaltung (Verbindung aktiv) möglich.")
    try:
        arten = ebics_protokoll.lies_auftragsarten(ebics_client.auftragsarten(v))
    except ebics_client.EbicsSidecarError as e:
        ba.protokoll(db, "haa", False, _protokolltext(e), verbindung_id=v.id, benutzer=user.username)
        db.commit()
        return _redirect("/bank/ebics", fehler="Auftragsarten (HAA) nicht lesbar: " + _ebics_fehlertext(e))
    versionen = ebics_protokoll.camt053_versionen(arten)
    liste = ", ".join(sorted({f"{a['service']}/{a['msg']} {a['version']}".strip() for a in arten})) or "keine Angaben"
    text = f"Freigeschaltet: {liste}."
    ba.protokoll(db, "haa", True, text, anzahl=len(arten), verbindung_id=v.id, benutzer=user.username)
    db.commit()
    if "08" not in versionen:
        return _redirect("/bank/ebics", info=text + " camt.053 Version 08 fehlt – bitte bei der Bank freischalten lassen "
                                                  "(bis dahin wird Version 04 verwendet).")
    return _redirect("/bank/ebics", ok=text)


@router.post("/ebics/zuruecksetzen")
def ebics_zuruecksetzen(bestaetigt: str = Form(""), db: Session = Depends(get_db), user=Depends(require_buero)):
    if bestaetigt != "1":
        return _redirect("/bank/ebics", fehler="Bitte das Zurücksetzen bestätigen.")
    v = ba.verbindung_zuruecksetzen(db)
    db.commit()
    if v is None:
        return _redirect("/bank/ebics", info="Keine Verbindung vorhanden.")
    return _redirect("/bank/ebics", ok="Verbindung zurückgesetzt. Mit INI/HIA beginnen neue Schlüssel; "
                                       "die Bank muss neue Briefe erhalten.")
