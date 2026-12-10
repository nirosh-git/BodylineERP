"""Finanzbuchhaltung: Journal, Kontenplan, Saldenliste, Bilanz/ER, Periodensperre,
MWST-Abrechnung, Abgrenzung Abos und Treuhand-Export (Rolle Buero).

Vor jeder Ansicht und jedem Export laeuft der Abgleich der Auto-Buchungen
(`sync_bei_bedarf`, idempotent und billig); Exporte gleichen immer voll ab.
"""
import logging
from datetime import date, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.auth import require_buero
from app.database import get_db
from app.models.buchhaltung import Buchung, Konto, KONTO_TYPEN, MwstAbrechnung, Periodensperre
from app.services import buchhaltung as bh
from app.services import buchhaltung_export as bx
from app.services import buchhaltung_mwst as bmw
from app.templates_config import get_templates

router = APIRouter(prefix="/buchhaltung", tags=["buchhaltung"])
templates = get_templates()
log = logging.getLogger("bodyline.buchhaltung")


def _bereit(db: Session, user, voll: bool = False):
    """Einrichtung (lazy) + Abgleich der Auto-Buchungen."""
    bh.ensure_setup(db)
    try:
        if voll:
            return bh.sync(db, benutzer=user.username)
        return bh.sync_bei_bedarf(db, benutzer=user.username)
    except Exception as e:  # noqa: BLE001 - Ansicht soll trotzdem erscheinen
        db.rollback()
        log.exception("Buchhaltung: Abgleich fehlgeschlagen")
        return {"fehler": str(e)}


def _redirect(url: str, ok: str = "", fehler: str = "") -> RedirectResponse:
    sep = "&" if "?" in url else "?"
    if ok:
        url += f"{sep}ok={quote(ok)}"
    elif fehler:
        url += f"{sep}fehler={quote(fehler)}"
    return RedirectResponse(url=url, status_code=303)


def _ctx(request, user, **kw):
    kw.update({"request": request, "current_user": user, "ok": request.query_params.get("ok", ""),
               "fehler": request.query_params.get("fehler", "")})
    return kw


def _zeitraum(von: str, bis: str):
    heute = date.today()
    d_von = bh.parse_datum(von, date(heute.year, 1, 1))
    d_bis = bh.parse_datum(bis, date(heute.year, 12, 31))
    if d_bis < d_von:
        d_von, d_bis = d_bis, d_von
    return d_von, d_bis


# ── Uebersicht ───────────────────────────────────────────────────────────────
@router.get("/", response_class=HTMLResponse)
def uebersicht(request: Request, db: Session = Depends(get_db), user=Depends(require_buero)):
    stats = _bereit(db, user)
    heute = date.today()
    s = bh.konto_salden(db, heute)

    def sal(nr, haben=False):
        so, ha = s.get(nr, (0.0, 0.0))
        return bh.rappen((ha - so) if haben else (so - ha))

    ks = bh.kontoset(db)
    kennzahlen = {
        "kasse": sal(ks["konto_kasse"]), "bank": sal(ks["konto_bank"]), "karten": sal(ks["konto_karten"]),
        "debitoren": sal(ks["konto_debitoren"]), "mwst": sal(ks["konto_mwst"], True),
        "abo": sal(ks["konto_abo_voraus"], True),
        "ergebnis": bh.rappen(bh.ergebnis(db, heute, date(heute.year, 1, 1))),
    }
    letzte = (db.query(Buchung).filter(Buchung.storniert == False)  # noqa: E712
              .order_by(Buchung.id.desc()).limit(8).all())
    return templates.TemplateResponse("buchhaltung/index.html", _ctx(
        request, user, k=kennzahlen, ks=ks, stats=stats, befunde=bh.pruefungen(db), letzte=letzte,
        konten=bh.konten_map(db), sperre=bh.sperre(db), anzahl=db.query(Buchung).count(), heute=heute))


@router.post("/sync")
def sync_jetzt(db: Session = Depends(get_db), user=Depends(require_buero)):
    st = _bereit(db, user, voll=True)
    if st and st.get("fehler"):
        return _redirect("/buchhaltung/", fehler=f"Abgleich fehlgeschlagen: {st['fehler']}")
    return _redirect("/buchhaltung/", ok=f"Abgleich: {st['neu']} neue Buchungszeilen, {st['storniert']} "
                                         f"storniert, {st['gegenbuchungen']} Gegenbuchungen.")


# ── Journal ──────────────────────────────────────────────────────────────────
@router.get("/journal", response_class=HTMLResponse)
def journal(request: Request, von: str = "", bis: str = "", konto: str = "", q: str = "",
            art: str = "", storniert: str = "", db: Session = Depends(get_db), user=Depends(require_buero)):
    stats = _bereit(db, user)
    d_von, d_bis = _zeitraum(von, bis)
    qu = db.query(Buchung).filter(Buchung.datum >= d_von, Buchung.datum <= d_bis)
    if not storniert:
        qu = qu.filter(Buchung.storniert == False)  # noqa: E712
    if konto:
        qu = qu.filter(or_(Buchung.soll == konto, Buchung.haben == konto))
    if q:
        like = f"%{q}%"
        qu = qu.filter(or_(Buchung.text.ilike(like), Buchung.beleg_nr.ilike(like)))
    if art == "manuell":
        qu = qu.filter(Buchung.manuell == True)  # noqa: E712
    elif art:
        qu = qu.filter(Buchung.herkunft.like(f"{art}:%"))
    total = qu.count()
    rows = qu.order_by(Buchung.datum.desc(), Buchung.id.desc()).limit(500).all()
    summe = bh.rappen(sum(b.betrag for b in rows if not b.storniert))
    return templates.TemplateResponse("buchhaltung/journal.html", _ctx(
        request, user, rows=rows, total=total, summe=summe, von=d_von, bis=d_bis, konto=konto, q=q, art=art,
        storniert=storniert, konten=bh.konten_map(db), mwst_codes=bh.MWST_CODES, stats=stats,
        sperre_bis=bh.sperre_bis(db), heute=date.today()))


@router.post("/journal/neu")
def journal_neu(datum: str = Form(...), beleg_nr: str = Form(""), text: str = Form(...), soll: str = Form(...),
                haben: str = Form(...), betrag: str = Form(...), mwst_code: str = Form(""),
                mwst_art: str = Form("inkl"), db: Session = Depends(get_db), user=Depends(require_buero)):
    bh.ensure_setup(db)
    d = bh.parse_datum(datum)
    b = bh.parse_betrag(betrag)
    if d is None or b is None:
        return _redirect("/buchhaltung/journal", fehler="Datum oder Betrag ungültig.")
    try:
        zeilen = bh.manuell_buchen(db, d, beleg_nr, text, soll.strip(), haben.strip(), b, mwst_code,
                                   mwst_art, benutzer=user.username)
    except bh.BuchungsFehler as e:
        db.rollback()
        return _redirect("/buchhaltung/journal", fehler=str(e))
    return _redirect(f"/buchhaltung/journal?von={d.year}-01-01&bis={d.year}-12-31",
                     ok=f"Buchung erfasst ({len(zeilen)} Zeile{'n' if len(zeilen) != 1 else ''}).")


@router.post("/buchung/{buchung_id}/storno")
def buchung_storno(buchung_id: int, grund: str = Form(""), back: str = Form("/buchhaltung/journal"),
                   db: Session = Depends(get_db), user=Depends(require_buero)):
    if not back.startswith("/buchhaltung"):
        back = "/buchhaltung/journal"
    try:
        n = bh.stornieren(db, buchung_id, benutzer=user.username, grund=grund)
    except bh.BuchungsFehler as e:
        return _redirect(back, fehler=str(e))
    return _redirect(back, ok=f"{n} Buchungszeile{'n' if n != 1 else ''} storniert.")


@router.get("/journal.csv")
def journal_csv(von: str = "", bis: str = "", format: str = "csv", db: Session = Depends(get_db),
                user=Depends(require_buero)):
    _bereit(db, user, voll=True)
    d_von, d_bis = _zeitraum(von, bis)
    if format == "datev":
        data, name = bx.datev_bytes(bx.journal(db, d_von, d_bis)), f"datev-buchungsstapel-{d_von}_{d_bis}.csv"
    else:
        k = bx.ExportKontext(db, d_von, d_bis, f"{d_von}_{d_bis}")
        data, name = bx.csv_bytes(*k.tabellen["buchungsjournal"]), f"buchungsjournal-{d_von}_{d_bis}.csv"
    return Response(data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ── Kontenplan ───────────────────────────────────────────────────────────────
@router.get("/konten", response_class=HTMLResponse)
def konten(request: Request, db: Session = Depends(get_db), user=Depends(require_buero)):
    _bereit(db, user)
    salden = bh.konto_salden(db)
    bebucht = set(salden)
    liste = []
    for k in bh.konten_map(db).values():
        so, ha = salden.get(k.nummer, (0.0, 0.0))
        liste.append({"k": k, "saldo": bh.rappen((so - ha) if k.orientierung == "soll" else (ha - so)),
                      "bebucht": k.nummer in bebucht})
    return templates.TemplateResponse("buchhaltung/konten.html", _ctx(
        request, user, liste=liste, typen=KONTO_TYPEN))


@router.post("/konten")
def konto_neu(nummer: str = Form(...), bezeichnung: str = Form(...), typ: str = Form(...),
              mwst_relevant: str = Form(""), db: Session = Depends(get_db), user=Depends(require_buero)):
    bh.ensure_setup(db)
    nummer = nummer.strip()
    if not nummer.isdigit() or not (3 <= len(nummer) <= 6):
        return _redirect("/buchhaltung/konten", fehler="Kontonummer: 3–6 Ziffern.")
    if typ not in KONTO_TYPEN or not bezeichnung.strip():
        return _redirect("/buchhaltung/konten", fehler="Bezeichnung und Typ angeben.")
    if db.query(Konto).filter(Konto.nummer == nummer).first():
        return _redirect("/buchhaltung/konten", fehler=f"Konto {nummer} existiert bereits.")
    db.add(Konto(nummer=nummer, bezeichnung=bezeichnung.strip()[:200], typ=typ,
                 mwst_relevant=bool(mwst_relevant), aktiv=True))
    db.commit()
    return _redirect("/buchhaltung/konten", ok=f"Konto {nummer} angelegt.")


@router.post("/konten/{konto_id}/bearbeiten")
def konto_bearbeiten(konto_id: int, bezeichnung: str = Form(...), typ: str = Form(...),
                     mwst_relevant: str = Form(""), aktiv: str = Form(""), db: Session = Depends(get_db),
                     user=Depends(require_buero)):
    k = db.get(Konto, konto_id)
    if k is None:
        raise HTTPException(status_code=404, detail="Konto nicht gefunden")
    bebucht = db.query(Buchung.id).filter(or_(Buchung.soll == k.nummer, Buchung.haben == k.nummer)).first()
    if typ not in KONTO_TYPEN or not bezeichnung.strip():
        return _redirect(f"/buchhaltung/konten/{k.nummer}", fehler="Bezeichnung und Typ angeben.")
    if bebucht and typ != k.typ:
        return _redirect(f"/buchhaltung/konten/{k.nummer}",
                         fehler="Der Typ eines bebuchten Kontos lässt sich nicht ändern.")
    if k.nummer in (bh.KONTO_DEBITOREN, bh.KONTO_MWST, "1000", "1020", "1030") and not aktiv:
        return _redirect(f"/buchhaltung/konten/{k.nummer}",
                         fehler="Dieses Konto wird für Auto-Buchungen gebraucht und bleibt aktiv.")
    k.bezeichnung, k.typ = bezeichnung.strip()[:200], typ
    k.mwst_relevant, k.aktiv = bool(mwst_relevant), bool(aktiv)
    db.commit()
    return _redirect(f"/buchhaltung/konten/{k.nummer}", ok="Konto gespeichert.")


@router.get("/konten/{nummer}", response_class=HTMLResponse)
def konto_detail(request: Request, nummer: str, von: str = "", bis: str = "", db: Session = Depends(get_db),
                 user=Depends(require_buero)):
    _bereit(db, user)
    d_von, d_bis = _zeitraum(von, bis)
    blatt = bh.kontoblatt(db, nummer, d_von, d_bis)
    if blatt["konto"] is None and not blatt["zeilen"]:
        raise HTTPException(status_code=404, detail="Konto nicht gefunden")
    return templates.TemplateResponse("buchhaltung/konto.html", _ctx(
        request, user, blatt=blatt, typen=KONTO_TYPEN, konten=bh.konten_map(db)))


# ── Saldenliste, Bilanz, Erfolgsrechnung ─────────────────────────────────────
@router.get("/saldenliste", response_class=HTMLResponse)
def saldenliste(request: Request, von: str = "", bis: str = "", db: Session = Depends(get_db),
                user=Depends(require_buero)):
    _bereit(db, user)
    d_von, d_bis = _zeitraum(von, bis)
    return templates.TemplateResponse("buchhaltung/saldenliste.html", _ctx(
        request, user, sl=bh.saldenliste(db, d_von, d_bis)))


@router.get("/bilanz", response_class=HTMLResponse)
def bilanz(request: Request, stichtag: str = "", von: str = "", db: Session = Depends(get_db),
           user=Depends(require_buero)):
    _bereit(db, user)
    heute = date.today()
    st = bh.parse_datum(stichtag, heute)
    d_von = bh.parse_datum(von, date(st.year, 1, 1))
    return templates.TemplateResponse("buchhaltung/bilanz.html", _ctx(
        request, user, b=bh.bilanz(db, st), er=bh.erfolgsrechnung(db, d_von, st), stichtag=st, von=d_von))


# ── Periodensperre ───────────────────────────────────────────────────────────
@router.get("/periodensperre", response_class=HTMLResponse)
def periodensperre(request: Request, db: Session = Depends(get_db), user=Depends(require_buero)):
    _bereit(db, user)
    verlauf = db.query(Periodensperre).order_by(Periodensperre.id.desc()).all()
    heute = date.today()
    vorschlag = bh.monat_grenzen(heute.year, heute.month)[0] - timedelta(days=1)
    return templates.TemplateResponse("buchhaltung/periodensperre.html", _ctx(
        request, user, verlauf=verlauf, aktuell=verlauf[0] if verlauf else None, vorschlag=vorschlag))


@router.post("/periodensperre")
def periodensperre_setzen(gesperrt_bis: str = Form(...), notiz: str = Form(""), db: Session = Depends(get_db),
                          user=Depends(require_buero)):
    bh.ensure_setup(db)
    d = bh.parse_datum(gesperrt_bis)
    if d is None:
        return _redirect("/buchhaltung/periodensperre", fehler="Datum ungültig.")
    alt = bh.sperre_bis(db)
    if alt and d < alt and not notiz.strip():
        return _redirect("/buchhaltung/periodensperre",
                         fehler="Sperre zurücksetzen nur mit Begründung (Notiz) – wird protokolliert.")
    _bereit(db, user, voll=True)       # vor dem Sperren alles verbuchen
    db.add(Periodensperre(gesperrt_bis=d, notiz=notiz.strip()[:200] or None, gesperrt_von=user.username))
    db.commit()
    return _redirect("/buchhaltung/periodensperre", ok=f"Gesperrt bis {d:%d.%m.%Y}.")


# ── MWST-Abrechnung ──────────────────────────────────────────────────────────
@router.get("/mwst", response_class=HTMLResponse)
def mwst(request: Request, periode: str = "", db: Session = Depends(get_db), user=Depends(require_buero)):
    _bereit(db, user)
    heute = date.today()
    meth = bmw.methode(db, heute)
    alle = bmw.perioden(heute.year - 1, meth) + bmw.perioden(heute.year, meth)
    if not periode:
        periode = next((p[0] for p in alle if p[2] <= heute <= p[3]), alle[-1][0])
    try:
        key, label, von, bis = bmw.periode(periode)
    except (ValueError, IndexError):
        return _redirect("/buchhaltung/mwst", fehler="Unbekannte Periode.")
    festgehalten = db.query(MwstAbrechnung).filter(MwstAbrechnung.periode == key) \
        .order_by(MwstAbrechnung.id.desc()).all()
    aktiv = next((a for a in festgehalten if a.status == "abgerechnet"), None)
    e = bmw.ergebnis_laden(aktiv) if aktiv else bmw.berechnen(db, von, bis)
    jahre = sorted({heute.year - 2, heute.year - 1, heute.year})
    return templates.TemplateResponse("buchhaltung/mwst.html", _ctx(
        request, user, e=e, key=key, label=label, perioden=[p for j in jahre for p in bmw.perioden(j, meth)],
        festgehalten=festgehalten, abr_aktiv=aktiv))


@router.post("/mwst/festhalten")
def mwst_festhalten(periode: str = Form(...), z221: str = Form(""), z225: str = Form(""), z235: str = Form(""),
                    z280: str = Form(""), z415: str = Form(""), z420: str = Form(""),
                    db: Session = Depends(get_db), user=Depends(require_buero)):
    _bereit(db, user, voll=True)
    manuell = {k: bh.parse_betrag(v) or 0 for k, v in
               (("221", z221), ("225", z225), ("235", z235), ("280", z280), ("415", z415), ("420", z420))}
    try:
        abr = bmw.festhalten(db, periode, benutzer=user.username, manuell=manuell)
    except (bh.BuchungsFehler, ValueError) as e:
        return _redirect(f"/buchhaltung/mwst?periode={periode}", fehler=str(e))
    return _redirect(f"/buchhaltung/mwst?periode={periode}",
                     ok=f"Abrechnung {abr.periode} festgehalten (Ziffer 500: CHF {abr.zahllast:.2f}).")


@router.post("/mwst/{abr_id}/storno")
def mwst_storno(abr_id: int, db: Session = Depends(get_db), user=Depends(require_buero)):
    abr = db.get(MwstAbrechnung, abr_id)
    if abr is None:
        raise HTTPException(status_code=404, detail="Abrechnung nicht gefunden")
    abr.status = "storniert"
    db.commit()
    return _redirect(f"/buchhaltung/mwst?periode={abr.periode}", ok="Festgehaltene Abrechnung storniert.")


# ── Abo-Verbindlichkeiten ────────────────────────────────────────────────────
@router.get("/abos", response_class=HTMLResponse)
def abos(request: Request, stichtag: str = "", db: Session = Depends(get_db), user=Depends(require_buero)):
    from app.services import buchhaltung_abo as ba
    stats = _bereit(db, user)
    st = bh.parse_datum(stichtag, date.today())
    return templates.TemplateResponse("buchhaltung/abos.html", _ctx(
        request, user, a=ba.stand(db, st), stichtag=st, stats=stats, methoden=bx.METHODE_LABEL))


@router.post("/abos/{vertrag}/rueckerstattung")
def abo_rueckerstattung(vertrag: int, betrag: str = Form(...), zahlungsart: str = Form("bar"),
                        datum: str = Form(...), beenden: str = Form(""), db: Session = Depends(get_db),
                        user=Depends(require_buero)):
    from app.services import buchhaltung_abo as ba
    d, b = bh.parse_datum(datum), bh.parse_betrag(betrag)
    if d is None or b is None:
        return _redirect("/buchhaltung/abos", fehler="Datum oder Betrag ungültig.")
    try:
        r = ba.rueckerstattung(db, vertrag, b, zahlungsart, d, bool(beenden), user.username)
    except bh.BuchungsFehler as e:
        db.rollback()
        return _redirect("/buchhaltung/abos", fehler=str(e))
    _bereit(db, user, voll=True)
    return _redirect(f"/buchhaltung/abos?stichtag={d}", ok=f"Gutschrift {r['gutschrift']} erfasst: CHF {b:.2f} "
                     f"(netto {r['netto']:.2f}, MWST-Korrektur {r['mwst']:.2f}).")


@router.get("/abos.csv")
def abos_csv(stichtag: str = "", db: Session = Depends(get_db), user=Depends(require_buero)):
    _bereit(db, user, voll=True)
    st = bh.parse_datum(stichtag, date.today())
    k = bx.ExportKontext(db, st, st, f"{st}")
    kopf, zeilen = k.tabellen["abo-abgrenzung"]
    return Response(bx.csv_bytes(kopf, zeilen), media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="abo-abgrenzung-{st}.csv"'})


# ── Einstellungen ────────────────────────────────────────────────────────────
@router.get("/einstellungen", response_class=HTMLResponse)
def einstellungen(request: Request, db: Session = Depends(get_db), user=Depends(require_buero)):
    _bereit(db, user)
    heute = date.today()
    q = (heute.month - 1) // 3 + 1
    naechste = bh.quartal_grenzen(heute.year + (q == 4), 1 if q == 4 else q + 1)[0]
    return templates.TemplateResponse("buchhaltung/einstellungen.html", _ctx(
        request, user, einst={k: bh.einstellung(db, k) for k in bh.EINSTELLUNG_VORGABEN},
        aktuell={k: bh.einstellung_per(db, k) for k in bh.VERLAUF_KEYS},
        verlauf={k: bh.verlauf(db, k) for k in bh.VERLAUF_KEYS}, konto_felder=bh.KONTO_EINSTELLUNGEN,
        konten=bh.konten_map(db), naechste=naechste, sperre_bis=bh.sperre_bis(db)))


@router.post("/einstellungen/mwst")
def einstellungen_mwst(mwst_pflichtig: str = Form("1"), mwst_methode: str = Form("vereinbart"),
                       abrechnungsart: str = Form("effektiv"), gueltig_ab: str = Form(...),
                       sss_satz: str = Form(""), sss_taetigkeit: str = Form(""),
                       null_satz_code: str = Form("ausgenommen"), db: Session = Depends(get_db),
                       user=Depends(require_buero)):
    bh.ensure_setup(db)
    url = "/buchhaltung/einstellungen"
    if mwst_pflichtig not in ("1", "0") or mwst_methode not in ("vereinbart", "vereinnahmt") \
            or abrechnungsart not in ("effektiv", "saldo") or null_satz_code not in ("ausgenommen", "befreit"):
        return _redirect(url, fehler="Ungültige Einstellung.")
    ab = bh.parse_datum(gueltig_ab)
    if ab is None:
        return _redirect(url, fehler="Gültig-ab-Datum fehlt.")
    neu = {"mwst_pflichtig": mwst_pflichtig, "mwst_methode": mwst_methode, "abrechnungsart": abrechnungsart}
    geaendert = [k for k, v in neu.items() if bh.einstellung_per(db, k, ab) != v
                 or any(e["ab"] > ab.isoformat() for e in bh.verlauf(db, k))]
    if geaendert:
        sp = bh.sperre_bis(db)
        if sp and ab <= sp:
            return _redirect(url, fehler=f"Ein Methodenwechsel gilt nur für offene Perioden – Datum nach dem "
                                         f"{sp:%d.%m.%Y} wählen.")
        abr = db.query(MwstAbrechnung).filter(MwstAbrechnung.status == "abgerechnet",
                                              MwstAbrechnung.bis >= ab).first()
        if abr:
            return _redirect(url, fehler=f"Für {abr.periode} ist eine MWST-Abrechnung festgehalten – Wechsel "
                                         f"erst danach möglich.")
        for k in geaendert:
            bh.einstellung_ab(db, k, neu[k], ab)
    bh.einstellung_setzen(db, "sss_satz", sss_satz.strip()[:10])
    bh.einstellung_setzen(db, "sss_taetigkeit", sss_taetigkeit.strip()[:10])
    bh.einstellung_setzen(db, "null_satz_code", null_satz_code)
    db.commit()
    return _redirect(url, ok="MWST-Einstellungen gespeichert" + (f" (gültig ab {ab:%d.%m.%Y})." if geaendert
                                                                  else "."))


@router.post("/einstellungen/konten")
async def einstellungen_konten(request: Request, db: Session = Depends(get_db), user=Depends(require_buero)):
    bh.ensure_setup(db)
    form = await request.form()
    konten = bh.konten_map(db)
    for key, _label in bh.KONTO_EINSTELLUNGEN:
        nr = str(form.get(key, "")).strip()
        if nr not in konten:
            return _redirect("/buchhaltung/einstellungen", fehler=f"Konto {nr or '(leer)'} existiert nicht.")
    for key, _label in bh.KONTO_EINSTELLUNGEN:
        bh.einstellung_setzen(db, key, str(form.get(key)).strip())
    db.commit()
    st = _bereit(db, user, voll=True)
    return _redirect("/buchhaltung/einstellungen", ok="Konten gespeichert" + (
        f" – Auto-Buchungen neu abgeglichen ({st['neu']} neu, {st['storniert']} storniert, "
        f"{st['gegenbuchungen']} Gegenbuchungen)." if st and "neu" in st else "."))


# ── Treuhand-Export ──────────────────────────────────────────────────────────
@router.get("/treuhand", response_class=HTMLResponse)
def treuhand(request: Request, db: Session = Depends(get_db), user=Depends(require_buero)):
    stats = _bereit(db, user)
    heute = date.today()
    vormonat = bh.monat_grenzen(heute.year, heute.month)[0] - timedelta(days=1)
    return templates.TemplateResponse("buchhaltung/treuhand.html", _ctx(
        request, user, jahre=list(range(heute.year, heute.year - 4, -1)), heute=heute, vormonat=vormonat,
        akt_quartal=(heute.month - 1) // 3 + 1, stats=stats, sperre_bis=bh.sperre_bis(db),
        befunde=bh.pruefungen(db), writer=bx.WRITER, standard=bx.STANDARD_FORMATE, weitere=bx.WEITERE_FORMATE))


@router.get("/treuhand/export")
def treuhand_export(request: Request, art: str = "monat", jahr: int = Query(...), nr: int = Query(default=1),
                    db: Session = Depends(get_db), user=Depends(require_buero)):
    if art not in ("monat", "quartal", "jahr") or (art == "monat" and not 1 <= nr <= 12) \
            or (art == "quartal" and not 1 <= nr <= 4) or not 2000 <= jahr <= 2100:
        raise HTTPException(status_code=400, detail="Ungültige Periode")
    st = _bereit(db, user, voll=True)
    if st and st.get("fehler"):
        raise HTTPException(status_code=500, detail=f"Abgleich fehlgeschlagen: {st['fehler']}")
    von, bis, label = bx.periode_aus(art, jahr, nr)
    extra = [f for f in request.query_params.getlist("format") if f in bx.WRITER]
    formate = bx.STANDARD_FORMATE + [f for f in extra if f not in bx.STANDARD_FORMATE]
    data = bx.treuhand_zip(db, von, bis, label, benutzer=user.username, formate=formate)
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="treuhand-{label}_{bx.dateiname_firma()}.zip"'})
