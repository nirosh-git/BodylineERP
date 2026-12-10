"""Bankabgleich: Bankbewegungen ablegen und mit offenen Rechnungen abgleichen.

Ablauf (gleich für EBICS-Abruf, camt-Upload und CSV/Excel):
1. importieren(): camt-Dokumente parsen, jede Bewegung genau einmal ablegen
   (Dedup-Schlüssel, siehe bankkanal/camt.py). Derselbe Auszug zweimal → nichts Neues.
2. auto_zuordnen(): Eingänge mit QR-Referenz/SCOR, die exakt zur Referenz einer
   offenen Rechnung passen, erzeugen eine Zahlung (payment_method "qr", Datum =
   Buchungsdatum) und führen den Rechnungsstatus nach (bank_import_service.zahlung_buchen,
   dieselbe Regel wie der Bank-Import und die manuelle Zahlung).
3. vorschlaege(): für die übrigen Eingänge Kandidaten nach Betrag, Name und
   Kundennummer/Rechnungsnummer. Zuordnen von Hand (eine Bewegung → eine Rechnung),
   Ignorieren, Rückgängig (löscht die erzeugte Zahlung).
Ausgänge (DBIT) werden als "Ausgabe" geführt und nie Rechnungen zugeordnet.

Die Buchhaltung bucht die erzeugten Zahlungen beim nächsten Abgleich selbst
(Bank/QR → 1020 an 1100); gelöschte Zahlungen storniert sie.
"""
from __future__ import annotations

import hashlib
import logging
import re
import secrets
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app import config
from app.models.bank import BankBewegung, BankProtokoll, EbicsVerbindung
from app.models.invoice import Invoice, Payment
from app.services.bank_import_service import rechnungsstatus_nachfuehren, zahlung_buchen
from app.services.bankkanal import Abruf
from app.services.bankkanal.camt import normalisiere_referenz, parse_viele

log = logging.getLogger("bodyline.bank")

OFFENE_STATUS = ("sent", "overdue", "partial")
VORSCHLAG_MIN = 40


class AbgleichFehler(ValueError):
    pass


# ── Protokoll ────────────────────────────────────────────────────────────────
def protokoll(db: Session, aktion: str, ok: bool = True, meldung: str = "", anzahl: Optional[int] = None,
              verbindung_id: Optional[int] = None, benutzer: Optional[str] = None) -> None:
    pw = config.EBICS_KEYRING_PASSWORD
    meldung = str(meldung or "")
    if pw:
        meldung = meldung.replace(pw, "***")
    db.add(BankProtokoll(aktion=aktion[:30], ok=ok, meldung=meldung[:2000], anzahl=anzahl,
                         verbindung_id=verbindung_id, benutzer=(benutzer or "")[:60] or None))


def letzte_protokolle(db: Session, n: int = 40) -> List[BankProtokoll]:
    return db.query(BankProtokoll).order_by(BankProtokoll.zeit.desc(), BankProtokoll.id.desc()).limit(n).all()


# ── EBICS-Verbindung ─────────────────────────────────────────────────────────
def verbindung(db: Session) -> Optional[EbicsVerbindung]:
    return db.query(EbicsVerbindung).order_by(EbicsVerbindung.id).first()


def verbindung_speichern(db: Session, daten: Dict[str, str]) -> EbicsVerbindung:
    """Bankparameter erfassen/ändern. EBICS-Kennungen nur, solange noch nichts gesendet ist."""
    v = verbindung(db)
    if v is None:
        v = EbicsVerbindung(connection_id="bodyline-" + secrets.token_hex(6), stufe="neu", status="neu")
        db.add(v)
    for feld in ("bezeichnung", "bank_name", "iban"):
        if feld in daten:
            wert = (daten.get(feld) or "").strip()
            if feld == "iban":
                wert = re.sub(r"\s", "", wert).upper()
            setattr(v, feld, wert[:120] or None)
    if (v.stufe or "neu") == "neu":
        for feld in ("host_id", "host_url", "partner_id", "user_id"):
            if feld in daten:
                setattr(v, feld, (daten.get(feld) or "").strip()[:300] or None)
        if daten.get("version") in ("VERSION_30", "VERSION_25", "VERSION_24"):
            v.version = daten["version"]
        if "is_certified" in daten:
            v.is_certified = bool(daten.get("is_certified"))
        if v.host_url and not v.host_url.lower().startswith("https://"):
            raise AbgleichFehler("Die EBICS-URL der Bank muss mit https:// beginnen.")
    return v


def verbindung_zuruecksetzen(db: Session) -> Optional[EbicsVerbindung]:
    """Neu beginnen: neue connection_id (= neue Schlüssel), Stufe "neu". Der alte Keyring
    bleibt im Sidecar-Volume liegen (Datei <alte connection_id>.json) und kann dort gelöscht werden."""
    v = verbindung(db)
    if v is None:
        return None
    alt = v.connection_id
    v.connection_id = "bodyline-" + secrets.token_hex(6)
    v.stufe = v.status = "neu"
    v.fehler_text = None
    protokoll(db, "zuruecksetzen", True, f"Verbindung zurückgesetzt; alter Keyring {alt}.json im Sidecar "
                                         "kann gelöscht werden.", verbindung_id=v.id)
    return v


def stufe_setzen(v: EbicsVerbindung, stufe: str) -> None:
    v.stufe = stufe
    v.status = stufe
    v.fehler_text = None


def fehler_setzen(v: EbicsVerbindung, text: str) -> None:
    v.status = "fehler"
    v.fehler_text = (text or "")[:1000]


# ── Import ───────────────────────────────────────────────────────────────────
def _neue_bewegung(db: Session, d: dict, quelle: str, datei: str) -> BankBewegung:
    status = "ausgabe" if d["richtung"] == "DBIT" else "offen"
    notiz = None
    if d.get("sammel"):
        status = "ignoriert"
        notiz = "Sammelbuchung ohne Einzelheiten – die einzelnen Zahlungen kommen per camt.054."
    b = BankBewegung(
        dedup_key=d["dedup_key"], konto_iban=d.get("konto_iban") or None,
        buchungsdatum=d["buchungsdatum"], valutadatum=d.get("valutadatum"),
        betrag=d["betrag"], waehrung=d.get("waehrung") or "CHF", richtung=d["richtung"],
        referenz=d.get("referenz") or None, referenz_typ=d.get("referenz_typ") or None,
        gegenpartei=d.get("gegenpartei") or None, gegenpartei_iban=d.get("gegenpartei_iban") or None,
        text=d.get("text") or None, acct_svcr_ref=d.get("acct_svcr_ref") or None,
        end_to_end_id=d.get("end_to_end_id") or None, quelle=quelle, quelle_datei=(datei or "")[:200],
        camt_typ=d.get("camt_typ"), camt_id=d.get("camt_id"), status=status, notiz=notiz,
    )
    db.add(b)
    return b


def _ablegen(db: Session, bewegungen: List[tuple], quelle: str) -> dict:
    """[(dict, datei)] → neue BankBewegungen, Doppelte überspringen."""
    keys = [d["dedup_key"] for d, _ in bewegungen]
    vorhanden = set()
    for i in range(0, len(keys), 500):
        teil = keys[i:i + 500]
        vorhanden |= {k for (k,) in db.query(BankBewegung.dedup_key).filter(BankBewegung.dedup_key.in_(teil))}
    neu = doppelt = eingang = ausgang = 0
    for d, datei in bewegungen:
        if d["dedup_key"] in vorhanden:
            doppelt += 1
            continue
        vorhanden.add(d["dedup_key"])
        _neue_bewegung(db, d, quelle, datei)
        neu += 1
        if d["richtung"] == "DBIT":
            ausgang += 1
        else:
            eingang += 1
    db.flush()
    return {"neu": neu, "doppelt": doppelt, "eingang": eingang, "ausgang": ausgang}


def importieren(db: Session, abruf: Abruf, benutzer: str = "system", verbindung_id: Optional[int] = None) -> dict:
    """camt-Dokumente eines Kanals ablegen und automatisch zuordnen. Idempotent."""
    ergebnisse = parse_viele(abruf.dateien)
    fehler = [e["fehler"] for e in ergebnisse if e.get("fehler")]
    alle = [(b, e["datei"]) for e in ergebnisse if not e.get("fehler") for b in e["bewegungen"]]
    eigene = re.sub(r"\s", "", config.FIRMA_IBAN or "").upper()
    fremd = sorted({k for e in ergebnisse for k in e.get("konten", []) if eigene and k and k != eigene})
    stats = _ablegen(db, alle, abruf.quelle)
    stats.update({"dokumente": len(ergebnisse) - len(fehler), "fehler": fehler,
                  "hinweise": list(abruf.hinweise), "typen": sorted({e.get("camt_typ") for e in ergebnisse
                                                                     if e.get("camt_typ")})})
    if fremd:
        stats["hinweise"].append("Auszug enthält Konten, die nicht FIRMA_IBAN entsprechen: " + ", ".join(fremd))
    stats["auto"] = auto_zuordnen(db, benutzer)
    protokoll(db, "abruf" if abruf.quelle == "ebics" else "upload", not fehler,
              meldung(stats) + (" Fehler: " + " · ".join(fehler) if fehler else ""),
              anzahl=stats["neu"], verbindung_id=verbindung_id, benutzer=benutzer)
    db.commit()
    return stats


def csv_importieren(db: Session, name: str, inhalt: bytes, benutzer: str = "system") -> dict:
    """CSV/Excel aus dem E-Banking (bisheriger Weg, app/services/bank_import_service.py) als
    Bankbewegungen ablegen. Nur Gutschriften (der Parser liest nur positive Beträge)."""
    from app.services.bank_import_service import parse_bank_file
    transaktionen = parse_bank_file(inhalt, name)
    zaehler: Dict[str, int] = {}
    bewegungen = []
    for tx in transaktionen:
        ref_roh = (tx.get("reference") or "").strip()
        ref_kompakt = re.sub(r"\s", "", ref_roh)
        ist_ref = bool(re.fullmatch(r"\d{26,27}", ref_kompakt) or re.fullmatch(r"RF\d{2}[0-9A-Z]{1,21}", ref_kompakt.upper()))
        basis = "|".join(["csv", tx["date"].isoformat(), f"{tx['amount']:.2f}", ref_roh, tx.get("name") or ""])
        n = zaehler.get(basis, 0)
        zaehler[basis] = n + 1
        bewegungen.append(({
            "dedup_key": hashlib.sha1(f"{basis}|{n}".encode("utf-8")).hexdigest(),
            "buchungsdatum": tx["date"], "valutadatum": None, "betrag": round(abs(tx["amount"]), 2),
            "waehrung": "CHF", "richtung": "CRDT",
            "referenz": ref_kompakt[:60] if ist_ref else "",
            "referenz_typ": ("SCOR" if ref_kompakt.upper().startswith("RF") else "QRR") if ist_ref else "",
            "gegenpartei": (tx.get("name") or "")[:200], "text": ref_roh if not ist_ref else "",
            "camt_typ": "csv", "camt_id": name[:120],
        }, name))
    stats = _ablegen(db, bewegungen, "csv")
    stats.update({"dokumente": 1, "fehler": [], "hinweise": [], "typen": ["CSV/Excel"]})
    stats["auto"] = auto_zuordnen(db, benutzer)
    protokoll(db, "upload", True, f"CSV/Excel {name}: " + _zusammenfassung(stats), anzahl=stats["neu"],
              benutzer=benutzer)
    db.commit()
    return stats


def _zusammenfassung(stats: dict) -> str:
    teile = [f"{stats.get('neu', 0)} neue Bewegung(en)"]
    if stats.get("doppelt"):
        teile.append(f"{stats['doppelt']} bereits vorhanden")
    if stats.get("auto"):
        teile.append(f"{stats['auto']} automatisch zugeordnet")
    if stats.get("ausgang"):
        teile.append(f"{stats['ausgang']} Ausgabe(n)")
    if stats.get("typen"):
        teile.append(", ".join(stats["typen"]))
    return " · ".join(teile) + "."


def meldung(stats: dict) -> str:
    text = _zusammenfassung(stats)
    if stats.get("hinweise"):
        text += " " + " ".join(stats["hinweise"])
    return text


# ── Zuordnen ─────────────────────────────────────────────────────────────────
def offene_rechnungen(db: Session) -> List[Invoice]:
    return (db.query(Invoice).filter(Invoice.status.in_(OFFENE_STATUS))
            .order_by(Invoice.due_date, Invoice.id).all())


def _ref_passt(bew: BankBewegung, inv: Invoice) -> bool:
    return bool(bew.referenz and inv.payment_reference
                and normalisiere_referenz(bew.referenz) == normalisiere_referenz(inv.payment_reference))


def zuordnen(db: Session, bew: BankBewegung, inv: Invoice, benutzer: str = "system", art: str = "manuell") -> Payment:
    """Eine Bewegung (Eingang) → eine Rechnung: Zahlung erfassen, Status nachführen."""
    if bew.status != "offen" or not bew.ist_eingang:
        raise AbgleichFehler("Nur offene Zahlungseingänge lassen sich zuordnen.")
    if inv.status in ("draft", "cancelled"):
        raise AbgleichFehler(f"Rechnung {inv.invoice_nr} ist {'ein Entwurf' if inv.status == 'draft' else 'storniert'}.")
    if (bew.waehrung or "CHF") != "CHF":
        raise AbgleichFehler(f"Bewegung in {bew.waehrung} – Rechnungen sind in CHF. Bitte von Hand erfassen.")
    vorher = inv.status
    offen_vorher = inv.open_amount
    methode = "qr" if _ref_passt(bew, inv) else "bank"
    quelle = {"ebics": "EBICS", "csv": "CSV/Excel"}.get(bew.quelle, "Datei")
    notiz = f"Bankabgleich {quelle}" + (f": {bew.gegenpartei}" if bew.gegenpartei else "")
    p = zahlung_buchen(db, inv, bew.betrag, bew.buchungsdatum,
                       reference=(bew.referenz or bew.acct_svcr_ref or "")[:100] or None,
                       notes=notiz[:500], method=methode)
    db.flush()
    bew.status = "zugeordnet"
    bew.zuordnung_art = art
    bew.invoice_id = inv.id
    bew.payment_id = p.id
    bew.rechnung_status_vorher = vorher
    bew.zugeordnet_am = datetime.now()
    bew.zugeordnet_von = (benutzer or "")[:60]
    if bew.betrag > offen_vorher + 0.005:
        bew.notiz = f"Überzahlung: CHF {bew.betrag - offen_vorher:.2f} mehr als offen (Guthaben des Mitglieds)."
    elif bew.betrag < offen_vorher - 0.005:
        bew.notiz = f"Teilzahlung: noch CHF {offen_vorher - bew.betrag:.2f} offen."
    protokoll(db, "zuordnen", True, f"{art}: CHF {bew.betrag:.2f} vom {bew.buchungsdatum:%d.%m.%Y} → "
                                   f"Rechnung {inv.invoice_nr} ({methode})", benutzer=benutzer)
    return p


def auto_zuordnen(db: Session, benutzer: str = "system") -> int:
    """Eingänge mit Referenz exakt der Referenz einer offenen Rechnung zuordnen."""
    kandidaten = (db.query(BankBewegung)
                  .filter(BankBewegung.status == "offen", BankBewegung.richtung == "CRDT",
                          BankBewegung.referenz.isnot(None), BankBewegung.referenz != "",
                          BankBewegung.auto_gesperrt.isnot(True))
                  .order_by(BankBewegung.buchungsdatum, BankBewegung.id).all())
    if not kandidaten:
        return 0
    je_ref: Dict[str, Invoice] = {}
    for inv in offene_rechnungen(db):
        if inv.payment_reference:
            je_ref.setdefault(normalisiere_referenz(inv.payment_reference), inv)
    n = 0
    for bew in kandidaten:
        if (bew.waehrung or "CHF") != "CHF":
            continue
        inv = je_ref.get(normalisiere_referenz(bew.referenz))
        if inv is None or inv.status not in OFFENE_STATUS:
            continue
        zuordnen(db, bew, inv, benutzer, art="auto")
        n += 1
    db.flush()
    return n


def ignorieren(db: Session, bew: BankBewegung, benutzer: str = "") -> None:
    if bew.status == "zugeordnet":
        raise AbgleichFehler("Zugeordnete Bewegung zuerst rückgängig machen.")
    bew.status = "ignoriert"
    bew.zugeordnet_von = (benutzer or "")[:60]
    bew.zugeordnet_am = datetime.now()


def wieder_oeffnen(db: Session, bew: BankBewegung) -> None:
    if bew.status != "ignoriert":
        raise AbgleichFehler("Nur ignorierte Bewegungen lassen sich wieder öffnen.")
    bew.status = "offen" if bew.ist_eingang else "ausgabe"


def rueckgaengig(db: Session, bew: BankBewegung, benutzer: str = "") -> None:
    """Zuordnung aufheben: die erzeugte Zahlung löschen, Rechnung zurücksetzen.
    Die Bewegung wird danach nicht mehr automatisch zugeordnet."""
    if bew.status != "zugeordnet":
        raise AbgleichFehler("Diese Bewegung ist nicht zugeordnet.")
    inv = db.get(Invoice, bew.invoice_id) if bew.invoice_id else None
    p = db.get(Payment, bew.payment_id) if bew.payment_id else None
    if p is not None and (inv is None or p.invoice_id == inv.id):
        betrag = p.amount or 0
        db.delete(p)
        if inv is not None:
            inv.paid_amount = (inv.paid_amount or 0) - betrag
            vorher = bew.rechnung_status_vorher
            if vorher in (None, "", "paid", "partial"):
                vorher = "overdue" if (inv.due_date and inv.due_date < date.today()) else "sent"
            rechnungsstatus_nachfuehren(inv, status_ohne_zahlung=vorher)
    protokoll(db, "rueckgaengig", True, f"Zuordnung CHF {bew.betrag:.2f} vom {bew.buchungsdatum:%d.%m.%Y}"
                                       + (f" → Rechnung {inv.invoice_nr}" if inv else "") + " aufgehoben, Zahlung gelöscht.",
              benutzer=benutzer)
    bew.status = "offen"
    bew.zuordnung_art = None
    bew.invoice_id = None
    bew.payment_id = None
    bew.rechnung_status_vorher = None
    bew.auto_gesperrt = True
    bew.notiz = None
    bew.zugeordnet_am = None
    bew.zugeordnet_von = None


# ── Vorschläge ───────────────────────────────────────────────────────────────
def _woerter(text: str) -> set:
    return {w for w in re.split(r"[^0-9a-zäöüéèàç]+", (text or "").lower()) if len(w) >= 2}


def vorschlaege(bew: BankBewegung, rechnungen: List[Invoice], alle_rechnungen_je_ref: Optional[dict] = None,
                n: int = 3) -> dict:
    """Kandidaten für einen offenen Eingang: {'treffer': [(inv, score, gruende)], 'hinweis': str|None}."""
    hinweis = None
    if bew.referenz and alle_rechnungen_je_ref:
        andere = alle_rechnungen_je_ref.get(normalisiere_referenz(bew.referenz))
        if andere is not None and andere.status not in OFFENE_STATUS:
            hinweis = (f"Referenz gehört zu Rechnung {andere.invoice_nr} "
                       f"({ {'paid': 'bereits bezahlt', 'cancelled': 'storniert', 'draft': 'Entwurf'}.get(andere.status, andere.status) })"
                       " – evtl. doppelt bezahlt.")
    name = (bew.gegenpartei or "").lower()
    name_w = _woerter(bew.gegenpartei)
    alles = " ".join(filter(None, [bew.gegenpartei, bew.text, bew.referenz])).lower()
    alles_w = _woerter(alles)
    ziffern = re.sub(r"\D", "", alles)
    out = []
    for inv in rechnungen:
        score, gruende = 0, []
        if _ref_passt(bew, inv):
            score += 100
            gruende.append("QR-Referenz")
        offen = inv.open_amount
        if abs(bew.betrag - offen) < 0.01:
            score += 50
            gruende.append("Betrag")
        elif abs(bew.betrag - (inv.total or 0)) < 0.01:
            score += 40
            gruende.append("Betrag (Rechnungstotal)")
        elif 0 < bew.betrag < offen:
            score += 5
            gruende.append("Teilbetrag")
        m = inv.member
        if m is not None:
            firma = (m.firma or "").lower().strip()
            nach = (m.nachname or "").lower().strip()
            vor = (m.vorname or "").lower().strip()
            if firma and firma in name:
                score += 35
                gruende.append("Firma")
            elif nach and (nach in name_w or (" " in nach and nach in name)):
                score += 25
                if vor and (vor in name_w or vor in name):
                    score += 10
                gruende.append("Name")
            if m.kundennummer and m.kundennummer in alles_w:
                score += 30
                gruende.append("Kundennummer")
        nr = (inv.invoice_nr or "").lower()
        nr_z = re.sub(r"\D", "", nr)
        if nr and (nr in alles or (len(nr_z) >= 6 and nr_z in ziffern)):
            score += 40
            gruende.append("Rechnungsnummer")
        if score >= VORSCHLAG_MIN:
            out.append((inv, score, gruende))
    out.sort(key=lambda t: (-t[1], t[0].due_date or date.max, t[0].id))
    return {"treffer": out[:n], "hinweis": hinweis}


def rechnungen_je_ref(db: Session) -> dict:
    out = {}
    for inv in db.query(Invoice).filter(Invoice.payment_reference.isnot(None)).all():
        out.setdefault(normalisiere_referenz(inv.payment_reference), inv)
    return out


# ── Kennzahlen ───────────────────────────────────────────────────────────────
def kpis(db: Session) -> dict:
    offen_q = db.query(func.count(BankBewegung.id), func.coalesce(func.sum(BankBewegung.betrag), 0.0)).filter(
        BankBewegung.status == "offen", BankBewegung.richtung == "CRDT")
    offen_n, offen_summe = offen_q.one()
    auto_n = db.query(func.count(BankBewegung.id)).filter(BankBewegung.status == "zugeordnet",
                                                          BankBewegung.zuordnung_art == "auto").scalar() or 0
    manuell_n = db.query(func.count(BankBewegung.id)).filter(BankBewegung.status == "zugeordnet",
                                                             BankBewegung.zuordnung_art == "manuell").scalar() or 0
    letzter = (db.query(BankProtokoll).filter(BankProtokoll.aktion.in_(("abruf", "upload")))
               .order_by(BankProtokoll.zeit.desc(), BankProtokoll.id.desc()).first())
    return {"offen": offen_n or 0, "offen_summe": float(offen_summe or 0), "auto": auto_n, "manuell": manuell_n,
            "letzter": letzter}


# ── EBICS-Abruf ──────────────────────────────────────────────────────────────
def abrufen_ebics(db: Session, von: Optional[date] = None, bis: Optional[date] = None,
                  benutzer: str = "system") -> dict:
    """camt.053 per EBICS abholen, ablegen, automatisch zuordnen. Wirft EbicsSidecarError/AbgleichFehler."""
    from app.services.bankkanal.ebics import EbicsKanal, EbicsSidecarError
    v = verbindung(db)
    if v is None or v.stufe != "aktiv":
        raise AbgleichFehler("EBICS ist noch nicht eingerichtet bzw. von der Bank freigeschaltet "
                             "(Bank → EBICS einrichten).")
    bis = bis or date.today()
    von = von or (bis - timedelta(days=config.EBICS_ABRUF_TAGE))
    if von > bis:
        von, bis = bis, von
    try:
        abruf = EbicsKanal(v).auszuege_holen(von, bis)
    except EbicsSidecarError as e:
        db.rollback()
        v = verbindung(db)
        if not e.unerreichbar:
            fehler_setzen(v, str(e))
        code = f" (EBICS-Code {e.code})" if getattr(e, "code", None) else ""
        protokoll(db, "abruf", False, f"{von:%d.%m.%Y}–{bis:%d.%m.%Y}: {e}{code}", verbindung_id=v.id,
                  benutzer=benutzer)
        db.commit()
        raise
    v.letzter_abruf = datetime.now()
    v.letzte_version = abruf.version
    stufe_setzen(v, "aktiv")
    abruf.hinweise.insert(0, f"Zeitraum {von:%d.%m.%Y}–{bis:%d.%m.%Y}.")
    return importieren(db, abruf, benutzer, verbindung_id=v.id)


def auto_abruf_faellig(db: Session, jetzt: Optional[datetime] = None) -> bool:
    if not config.EBICS_AUTO:
        return False
    v = verbindung(db)
    if v is None or v.stufe != "aktiv":
        return False
    jetzt = jetzt or datetime.now()
    return v.letzter_abruf is None or (jetzt - v.letzter_abruf) >= timedelta(hours=max(1, config.EBICS_AUTO_STUNDEN))


def auto_abruf_job() -> Optional[dict]:
    """Für einen Hintergrund-Task: abrufen, wenn EBICS_AUTO aktiv und fällig. Wirft nie."""
    from app.database import SessionLocal
    db = SessionLocal()
    try:
        if not auto_abruf_faellig(db):
            return None
        return abrufen_ebics(db, benutzer="auto")
    except Exception as e:  # noqa: BLE001 - Hintergrund darf nie abbrechen
        log.warning("EBICS-Autoabruf fehlgeschlagen: %s", e)
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return None
    finally:
        db.close()


async def auto_abruf_loop(intervall_s: int = 900):
    """Hintergrund-Task (in app/main.py lifespan starten): prüft alle 15 Minuten, ob ein
    EBICS-Abruf fällig ist (EBICS_AUTO=1, alle EBICS_AUTO_STUNDEN Stunden)."""
    import asyncio
    while True:
        try:
            erg = await asyncio.to_thread(auto_abruf_job)
            if erg:
                print(f"EBICS-Autoabruf: {meldung(erg)}")
        except Exception as e:  # noqa: BLE001
            print(f"EBICS-Autoabruf: {e}")
        await asyncio.sleep(intervall_s)
