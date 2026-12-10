"""
Finanzbuchhaltung: Kontenplan, Auto-Buchungen, Journal, Auswertungen.

Portiert aus dem TechPrax-ERP (utils/autobuchung.py, utils/kontenrahmen_kmu.py,
utils/abschluss.py, routes/hauptbuch.py) und auf Bodyline zugeschnitten.

Regeln (aus den Rueckmeldungen der Treuhaender im TechPrax-ERP uebernommen):
- Auto-Buchungen sind idempotent ueber `herkunft` (rechnung:<id>, zahlung:<id>,
  kasse:<id>). `sync()` leitet die Soll-Buchungen aus den Belegen ab und
  vergleicht sie per Fingerabdruck mit dem Journal: unveraendert → nichts;
  geaendert/storniert/geloescht → Storno + Neubuchung.
- Rechnung: Debitoren 1100 an Ertrag 3400 je MWST-Satz + 2200 MWST. Netto je
  Satz kaufmaennisch gerundet, Rundungsrest auf die groesste Gruppe → Debitor
  = Rechnungstotal exakt. Negative Gruppen (Gutschrift, Minuszeile mit eigenem
  Satz) werden umgekehrt gebucht statt weggelassen.
- Zahlung: bar → 1000, Karte/TWINT → 1030, Bank/QR → 1020 an 1100.
- Fruehere Kassenverkaeufe (finanzen.pos_sales) → 1000/1030 an Ertrag/2200.
- Periodensperre: Buchungen in gesperrten Perioden werden nie veraendert.
  Aendert sich ein Beleg einer gesperrten Periode, entsteht im ersten offenen
  Tag eine Gegenbuchung (mit Verweis) und die Neubuchung; Belege mit Datum in
  einer gesperrten Periode werden am ersten offenen Tag gebucht (mit Notiz).
- Entwuerfe werden nicht gebucht (wie im TechPrax-ERP: erst beim Stellen).
- Geld kaufmaennisch (Decimal, ROUND_HALF_UP) wie utils/geld.py.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, List, Optional

from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.config import MWST_NORMAL
from app.models.buchhaltung import (
    Buchung, FibuEinstellung, Konto, MwstAbrechnung, Periodensperre,
)

# ── Geld (utils/geld.py) ─────────────────────────────────────────────────────
_RAPPEN = Decimal("0.01")


def dez(wert) -> Decimal:
    """Zahl → Decimal ueber die Dezimalschreibweise (nicht den Binaerwert)."""
    if isinstance(wert, Decimal):
        return wert
    return Decimal(str(wert if wert is not None else 0))


def rappen(wert) -> float:
    """Auf den Rappen, halber Rappen aufgerundet (143.025 → 143.03)."""
    return float(dez(wert).quantize(_RAPPEN, rounding=ROUND_HALF_UP))


# ── Kontenplan (Auszug KMU-Kontenrahmen fuer ein Fitnesscenter) ─────────────
# (nummer, bezeichnung, typ, mwst_relevant)
KONTENPLAN = [
    ("1000", "Kasse", "aktiven", False),
    ("1020", "Bankguthaben", "aktiven", False),
    ("1030", "Kreditkarten / TWINT (Durchlaufkonto Zahlungsdienstleister)", "aktiven", False),
    ("1090", "Transferkonto / Geldtransit", "aktiven", False),
    ("1100", "Forderungen aus Lieferungen und Leistungen (Debitoren)", "aktiven", False),
    ("1109", "Delkredere (Wertberichtigung Forderungen)", "aktiven", False),
    ("1170", "Vorsteuer MWST Material, Waren, Dienstleistungen", "aktiven", False),
    ("1171", "Vorsteuer MWST Investitionen und übriger Betriebsaufwand", "aktiven", False),
    ("1300", "Aktive Rechnungsabgrenzungen", "aktiven", False),
    ("1500", "Maschinen und Apparate (Trainingsgeräte)", "aktiven", False),
    ("1510", "Mobiliar und Einrichtungen", "aktiven", False),
    ("1520", "Büromaschinen, Informatik", "aktiven", False),
    ("2000", "Verbindlichkeiten aus Lieferungen und Leistungen (Kreditoren)", "passiven", False),
    ("2030", "Vorauszahlungen Kunden (Abos)", "passiven", False),
    ("2100", "Bankverbindlichkeiten (kurzfristig)", "passiven", False),
    ("2200", "Geschuldete MWST (Umsatzsteuer)", "passiven", False),
    ("2201", "Abrechnungskonto MWST (ESTV)", "passiven", False),
    ("2210", "Sonstige kurzfristige Verbindlichkeiten", "passiven", False),
    ("2300", "Passive Rechnungsabgrenzungen (im Voraus erhaltener Ertrag)", "passiven", False),
    ("2330", "Kurzfristige Rückstellungen", "passiven", False),
    ("2450", "Darlehen (langfristig)", "passiven", False),
    ("2800", "Stammkapital", "passiven", False),
    ("2950", "Gesetzliche Gewinnreserve", "passiven", False),
    ("2970", "Gewinnvortrag / Verlustvortrag", "passiven", False),
    ("2979", "Jahresgewinn oder Jahresverlust", "passiven", False),
    ("3200", "Handelserlöse (Getränke, Supplements, Shop)", "ertrag", True),
    ("3400", "Dienstleistungserlöse Abonnemente", "ertrag", True),
    ("3410", "Erlöse Mehrfach- und Punktekarten, Einzeleintritte", "ertrag", True),
    ("3420", "Erlöse Kurse, Personal Training, Analysen", "ertrag", True),
    ("3600", "Übrige Erlöse aus Lieferungen und Leistungen", "ertrag", True),
    ("3800", "Erlösminderungen (Rabatte, Skonti)", "ertrag", True),
    ("3805", "Verluste aus Forderungen (Debitorenverluste)", "ertrag", False),
    ("3809", "MWST-Differenzen (Rundung)", "ertrag", False),
    ("4200", "Handelswarenaufwand", "aufwand", True),
    ("4400", "Aufwand für bezogene Dienstleistungen", "aufwand", True),
    ("5000", "Lohnaufwand", "aufwand", False),
    ("5700", "Sozialversicherungsaufwand", "aufwand", False),
    ("6000", "Raumaufwand / Miete", "aufwand", True),
    ("6040", "Reinigung", "aufwand", True),
    ("6100", "Unterhalt und Reparaturen Geräte", "aufwand", True),
    ("6300", "Sachversicherungen", "aufwand", False),
    ("6400", "Energieaufwand (Strom, Heizung)", "aufwand", True),
    ("6500", "Verwaltungsaufwand", "aufwand", True),
    ("6510", "Telefon / Internet / Porti", "aufwand", True),
    ("6530", "Buchführungs- und Beratungsaufwand (Treuhand)", "aufwand", True),
    ("6570", "Informatikaufwand inkl. Software", "aufwand", True),
    ("6600", "Werbeaufwand", "aufwand", True),
    ("6700", "Sonstiger betrieblicher Aufwand", "aufwand", True),
    ("6800", "Abschreibungen", "aufwand", False),
    ("6900", "Finanzaufwand (Zinsen)", "aufwand", False),
    ("6940", "Bank- und Kartenkommissionen", "aufwand", False),
    ("6950", "Finanzertrag", "ertrag", False),
    ("8900", "Direkte Steuern", "aufwand", False),
    ("9200", "Gewinn / Verlust (Abschlusskonto)", "aufwand", False),
]
KONTENPLAN_NACH_NR = {n: (b, t, m) for n, b, t, m in KONTENPLAN}
ABSCHLUSSKONTO = "9200"

KONTO_DEBITOREN = "1100"
KONTO_ERTRAG_ABO = "3400"
KONTO_MWST = "2200"
KONTO_ABO_VORAUS = "2030"
# Zahlungsart → Einstellung des Geldkontos (TechPrax: bar 1000, Karte/TWINT 1030, Bank 1020)
GELDKONTO_KEY = {"bar": "konto_kasse", "karte": "konto_karten", "twint": "konto_karten",
                 "bank": "konto_bank", "qr": "konto_bank"}
ZAHLART_LABEL = {"bar": "bar", "karte": "Karte", "twint": "TWINT", "bank": "Bank", "qr": "QR-Rechnung"}

# ── Bilanz-/ER-Gliederung (utils/kontenrahmen_kmu.py, gekuerzt) ─────────────
GRUPPEN = {
    "100": ("Flüssige Mittel", "uv", 100),
    "110": ("Forderungen aus Lieferungen und Leistungen", "uv", 110),
    "114": ("Übrige kurzfristige Forderungen", "uv", 114),
    "120": ("Vorräte", "uv", 120),
    "130": ("Aktive Rechnungsabgrenzungen", "uv", 130),
    "140": ("Finanzanlagen", "av", 140),
    "150": ("Mobile Sachanlagen", "av", 150),
    "160": ("Immobile Sachanlagen", "av", 160),
    "170": ("Immaterielle Werte", "av", 170),
    "200": ("Verbindlichkeiten aus Lieferungen und Leistungen", "kfk", 200),
    "210": ("Kurzfristige verzinsliche Verbindlichkeiten", "kfk", 210),
    "220": ("Übrige kurzfristige Verbindlichkeiten", "kfk", 220),
    "230": ("Passive Rechnungsabgrenzungen und kurzfristige Rückstellungen", "kfk", 230),
    "240": ("Langfristige verzinsliche Verbindlichkeiten", "lfk", 240),
    "250": ("Übrige langfristige Verbindlichkeiten", "lfk", 250),
    "260": ("Rückstellungen", "lfk", 260),
    "280": ("Stammkapital / Eigenkapital", "ek", 280),
    "290": ("Reserven und Gewinn-/Verlustvortrag", "ek", 290),
    "297": ("Jahresgewinn oder Jahresverlust (verbucht)", "ek", 297),
    "3": ("Nettoerlöse aus Lieferungen und Leistungen", "er_ertrag", 300),
    "4": ("Aufwand für Material, Handelswaren und Dienstleistungen", "er_material", 400),
    "5": ("Personalaufwand", "er_personal", 500),
    "60": ("Raumaufwand", "er_betrieb", 600),
    "61": ("Unterhalt, Reparaturen, Ersatz", "er_betrieb", 610),
    "62": ("Fahrzeugaufwand", "er_betrieb", 620),
    "63": ("Sachversicherungen, Abgaben, Gebühren", "er_betrieb", 630),
    "64": ("Energie- und Entsorgungsaufwand", "er_betrieb", 640),
    "65": ("Verwaltungs- und Informatikaufwand", "er_betrieb", 650),
    "66": ("Werbeaufwand", "er_betrieb", 660),
    "67": ("Sonstiger betrieblicher Aufwand", "er_betrieb", 670),
    "68": ("Abschreibungen", "er_abschreibung", 680),
    "69": ("Finanzaufwand und Finanzertrag", "er_finanz", 690),
    "7": ("Betrieblicher Nebenerfolg", "er_neben", 700),
    "80": ("Betriebsfremder Aufwand und Ertrag", "er_ao", 800),
    "85": ("Ausserordentlicher Aufwand und Ertrag", "er_ao", 850),
    "89": ("Direkte Steuern", "er_steuern", 890),
}
_BILANZ_KREISE = [
    (100, 109, "100"), (110, 113, "110"), (114, 119, "114"), (120, 129, "120"),
    (130, 139, "130"), (140, 149, "140"), (150, 159, "150"), (160, 169, "160"),
    (170, 199, "170"), (200, 204, "200"), (205, 209, "220"), (210, 219, "210"),
    (220, 229, "220"), (230, 239, "230"), (240, 249, "240"), (250, 259, "250"),
    (260, 279, "260"), (280, 289, "280"), (290, 296, "290"), (297, 299, "297"),
]
BILANZ_STRUKTUR = [
    ("aktiven", "Aktiven", [("uv", "Umlaufvermögen"), ("av", "Anlagevermögen")]),
    ("passiven", "Passiven", [("kfk", "Kurzfristiges Fremdkapital"),
                              ("lfk", "Langfristiges Fremdkapital"), ("ek", "Eigenkapital")]),
]
ER_STRUKTUR = [
    ("pos", "er_ertrag", "Betrieblicher Ertrag aus Lieferungen und Leistungen", +1),
    ("pos", "er_material", "Aufwand für Material, Handelswaren und Dienstleistungen", -1),
    ("sum", "brutto1", "Bruttoergebnis nach Material- und Warenaufwand"),
    ("pos", "er_personal", "Personalaufwand", -1),
    ("sum", "brutto2", "Bruttoergebnis nach Personalaufwand"),
    ("pos", "er_betrieb", "Übriger betrieblicher Aufwand", -1),
    ("sum", "ebitda", "Betriebsergebnis vor Abschreibungen, Zinsen und Steuern (EBITDA)"),
    ("pos", "er_abschreibung", "Abschreibungen und Wertberichtigungen", -1),
    ("sum", "ebit", "Betriebsergebnis vor Zinsen und Steuern (EBIT)"),
    ("pos", "er_finanz", "Finanzaufwand und Finanzertrag", -1),
    ("pos", "er_neben", "Betrieblicher Nebenerfolg", -1),
    ("sum", "betrieb", "Betriebliches Ergebnis"),
    ("pos", "er_ao", "Betriebsfremder und ausserordentlicher Aufwand und Ertrag", -1),
    ("sum", "vor_steuern", "Unternehmensergebnis vor Steuern"),
    ("pos", "er_steuern", "Direkte Steuern", -1),
    ("sum", "jahresergebnis", "Jahresgewinn / Jahresverlust"),
]


def gruppe_fuer_nummer(nummer: str, typ: Optional[str] = None) -> str:
    n = "".join(ch for ch in (nummer or "") if ch.isdigit())
    if n and n[0] in "12":
        p3 = int(n[:3].ljust(3, "0"))
        for lo, hi, code in _BILANZ_KREISE:
            if lo <= p3 <= hi:
                return code
    elif n and n[0] in "345":
        return n[0]
    elif n and n[0] == "6":
        return n[:2].ljust(2, "0")
    elif n and n[0] == "7":
        return "7"
    elif n and n[0] == "8":
        p2 = int(n[:2].ljust(2, "0"))
        return "80" if p2 < 85 else ("85" if p2 < 89 else "89")
    return {"aktiven": "114", "passiven": "220", "aufwand": "67", "ertrag": "3"}.get(typ, "67")


def gruppe_info(code: str) -> dict:
    label, abschnitt, sort = GRUPPEN.get(code, (f"Gruppe {code}", "er_betrieb", 999))
    return {"label": label, "abschnitt": abschnitt, "sort": sort}


# ── MWST-Codes ───────────────────────────────────────────────────────────────
MWST_CODES = [
    ("", "Keine MWST", None),
    ("normal", f"Normalsatz {MWST_NORMAL:g} %", MWST_NORMAL),
    ("reduziert", "Reduzierter Satz 2.6 %", 2.6),
    ("beherbergung", "Beherbergung 3.8 %", 3.8),
    ("ausgenommen", "Von der Steuer ausgenommen (Art. 21 MWSTG)", 0.0),
    ("befreit", "Befreit 0 % (Art. 23 MWSTG, Export)", 0.0),
]
MWST_CODE_LABELS = {c: l for c, l, _ in MWST_CODES}
MWST_CODE_SAETZE = {c: s for c, _, s in MWST_CODES}


def code_fuer_satz(satz: float, null_code: str = "ausgenommen") -> str:
    """Steuersatz eines Belegs → MWST-Code. 0 % gilt im Fitnesscenter als
    «ausgenommen» (Inland, Art. 21 MWSTG, z.B. Kurse mit Bildungscharakter),
    einstellbar «befreit» (Art. 23). Fitness-Abo, Kurse, Sauna: 8.1 % (ESTV
    MWST-Branchen-Info 24 Sport, Ziff. 17.2.3)."""
    s = float(satz or 0)
    if s <= 0:
        return null_code if null_code in ("ausgenommen", "befreit") else "ausgenommen"
    if s >= 5:
        return "normal"
    if 3.5 <= s < 4.5:
        return "beherbergung"
    return "reduziert"


# ── Einstellungen ────────────────────────────────────────────────────────────
EINSTELLUNG_VORGABEN = {
    # MWST (ESTV): pflichtig 1/0; Methode vereinbart (Vorgabe) | vereinnahmt (braucht
    # Bewilligung der ESTV); Abrechnungsart effektiv | saldo (Saldosteuersatz)
    "mwst_pflichtig": "1",
    "mwst_methode": "vereinbart",
    "abrechnungsart": "effektiv",
    "sss_satz": "5.3",                 # Vorschlag – mit der ESTV-Verfuegung pruefen
    "sss_taetigkeit": "",              # Taetigkeits-ID der ESTV
    "null_satz_code": "ausgenommen",   # 0 %-Positionen: ausgenommen (Art. 21) | befreit (Art. 23)
    # Konten der Auto-Buchungen
    "konto_debitoren": "1100",
    "konto_abo_voraus": "2030",        # Vorauszahlungen Kunden (Abos); alternativ 2300
    "konto_abo_ertrag": "3400",
    "konto_ertrag_rechnung": "3400",   # Rechnungen ohne Vertrag
    "konto_kasse": "1000",
    "konto_karten": "1030",
    "konto_bank": "1020",
    "konto_mwst": "2200",
    "sync_signatur": "",
}
KONTO_EINSTELLUNGEN = [
    ("konto_debitoren", "Debitoren"),
    ("konto_abo_voraus", "Abo-Vorauszahlungen (Verbindlichkeit)"),
    ("konto_abo_ertrag", "Abo-Ertrag (Auflösung)"),
    ("konto_ertrag_rechnung", "Ertrag Rechnungen ohne Vertrag"),
    ("konto_kasse", "Kasse (bar)"),
    ("konto_karten", "Karten / TWINT (Durchlauf)"),
    ("konto_bank", "Bank / QR-Rechnung"),
    ("konto_mwst", "Geschuldete MWST"),
]


def einstellung(db: Session, key: str) -> str:
    e = db.get(FibuEinstellung, key)
    if e is None or e.wert is None:
        return EINSTELLUNG_VORGABEN.get(key, "")
    return e.wert


def einstellung_setzen(db: Session, key: str, wert: str) -> None:
    e = db.get(FibuEinstellung, key)
    if e is None:
        db.add(FibuEinstellung(schluessel=key, wert=wert))
    else:
        e.wert = wert


# Einstellungen mit Gueltigkeit ab Datum: ein Wechsel gilt nur fuer kuenftige
# Perioden, abgeschlossene/gesperrte Perioden rechnen nie anders.
VERLAUF_KEYS = ("mwst_pflichtig", "mwst_methode", "abrechnungsart")


def verlauf(db: Session, key: str) -> list:
    """[{'ab': 'JJJJ-MM-TT', 'wert': …}] aufsteigend; leer = Vorgabe seit jeher."""
    try:
        v = json.loads(einstellung(db, key + "_verlauf") or "[]")
    except ValueError:
        v = []
    return sorted(v, key=lambda e: e["ab"])


def einstellung_per(db: Session, key: str, datum: Optional[date] = None) -> str:
    """Wert einer Verlaufs-Einstellung, gueltig am `datum` (Vorgabe: heute)."""
    datum = datum or date.today()
    wert = EINSTELLUNG_VORGABEN.get(key, "")
    for e in verlauf(db, key):
        if date.fromisoformat(e["ab"]) <= datum:
            wert = e["wert"]
    return wert


def einstellung_ab(db: Session, key: str, wert: str, ab: date) -> None:
    """Neuen Wert ab Datum festlegen (spaetere Eintraege werden ersetzt)."""
    v = [e for e in verlauf(db, key) if date.fromisoformat(e["ab"]) < ab]
    vorher = v[-1]["wert"] if v else EINSTELLUNG_VORGABEN.get(key, "")
    if vorher != wert:
        v.append({"ab": ab.isoformat(), "wert": wert})
    einstellung_setzen(db, key + "_verlauf", json.dumps(v))
    einstellung_setzen(db, key, einstellung_per(db, key, date.today()))


def mwst_pflichtig(db: Session, datum: Optional[date] = None) -> bool:
    return einstellung_per(db, "mwst_pflichtig", datum) != "0"


def vorsteuerabzug(db: Session, datum: Optional[date] = None) -> bool:
    """Vorsteuer abziehbar? Nur MWST-pflichtig mit effektiver Methode (TechPrax)."""
    return mwst_pflichtig(db, datum) and einstellung_per(db, "abrechnungsart", datum) != "saldo"


def konto(db: Session, key: str) -> str:
    """Kontonummer aus den Einstellungen (konto_kasse, konto_abo_voraus …)."""
    return (einstellung(db, key) or EINSTELLUNG_VORGABEN[key]).strip()


def kontoset(db: Session) -> dict:
    return {k: konto(db, k) for k, _ in KONTO_EINSTELLUNGEN}


# ── Einrichtung ──────────────────────────────────────────────────────────────
_SETUP_DONE = False


def ensure_setup(db: Session) -> int:
    """Tabellen anlegen (falls fehlend) und den Kontenplan ergaenzen.
    Idempotent; bestehende Konten (auch umbenannte) bleiben unveraendert.
    Rueckgabe: Anzahl neu angelegter Konten."""
    global _SETUP_DONE
    from app.database import Base, engine
    from app.models import buchhaltung as m
    if not _SETUP_DONE:
        Base.metadata.create_all(bind=engine, tables=[
            m.Konto.__table__, m.Buchung.__table__, m.Periodensperre.__table__,
            m.MwstAbrechnung.__table__, m.FibuEinstellung.__table__,
        ])
    vorhanden = {n for (n,) in db.query(Konto.nummer).all()}
    neu = 0
    for nr, bez, typ, mw in KONTENPLAN:
        if nr not in vorhanden:
            db.add(Konto(nummer=nr, bezeichnung=bez, typ=typ, mwst_relevant=mw, aktiv=True))
            neu += 1
    if neu:
        db.commit()
    _SETUP_DONE = True
    return neu


def konto_sicherstellen(db: Session, nr: str) -> str:
    """Konto fuer eine Auto-Buchung: fehlt es, wird es angelegt (aus dem
    Kontenplan bzw. als Ertragskonto fuer 3xxx). Rueckgabe: Nummer."""
    nr = (nr or "").strip() or KONTO_ERTRAG_ABO
    if db.query(Konto.id).filter(Konto.nummer == nr).first():
        return nr
    bez, typ, mw = KONTENPLAN_NACH_NR.get(nr, (f"Konto {nr}", _typ_aus_nummer(nr), nr.startswith("3")))
    db.add(Konto(nummer=nr, bezeichnung=bez, typ=typ, mwst_relevant=mw, aktiv=True))
    db.flush()
    return nr


def _typ_aus_nummer(nr: str) -> str:
    c = (nr or "9")[0]
    return {"1": "aktiven", "2": "passiven", "3": "ertrag"}.get(c, "aufwand")


def konten_map(db: Session) -> Dict[str, Konto]:
    return {k.nummer: k for k in db.query(Konto).order_by(Konto.nummer).all()}


# ── Periodensperre ───────────────────────────────────────────────────────────
def sperre(db: Session) -> Optional[Periodensperre]:
    """Gueltige Sperre = zuletzt erfasster Eintrag (Aufheben = neuer Eintrag)."""
    return db.query(Periodensperre).order_by(Periodensperre.id.desc()).first()


def sperre_bis(db: Session) -> Optional[date]:
    s = sperre(db)
    return s.gesperrt_bis if s else None


def ist_gesperrt(datum: date, bis: Optional[date]) -> bool:
    return bool(bis and datum and datum <= bis)


def erster_offener_tag(bis: Optional[date]) -> Optional[date]:
    return bis + timedelta(days=1) if bis else None


# ── Belege → Soll-Buchungszeilen ─────────────────────────────────────────────
def _satz(item) -> float:
    v = item.get("vat_rate")
    return float(MWST_NORMAL if v is None else v)


def rechnung_teile(inv, null_code: str = "ausgenommen") -> List[dict]:
    """Aufteilung einer Rechnung je Steuersatz: [{satz, code, brutto, netto, mwst}].
    Summe brutto = Rechnungstotal exakt (Rundungsrest auf die groesste Gruppe),
    je Gruppe netto + mwst = brutto. Wie TechPrax mwst._aufteilen_kaufmaennisch,
    erweitert um Rechnungen mit Nettopreisen (manuelle Rechnungen)."""
    total = dez(inv.total or 0)
    items = list(inv.items or [])
    if not items:
        sub, vat = dez(inv.subtotal or 0), dez(inv.vat_amount or 0)
        satz = float((vat / sub * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)) if sub and vat else 0.0
        if not total:
            return []
        netto = dez(rappen(total - vat))
        return [{"satz": satz, "code": code_fuer_satz(satz, null_code), "brutto": rappen(total),
                 "netto": float(netto), "mwst": rappen(total - netto)}]

    inkl = bool(inv.prices_include_vat)
    basis: Dict[float, Decimal] = {}
    for it in items:
        s = _satz(it)
        basis[s] = basis.get(s, Decimal(0)) + dez(it.get("quantity", 1) or 0) * dez(it.get("unit_price", 0) or 0)
    zeilen = []
    if inkl:
        summe = sum(basis.values(), Decimal(0))
        for s, b in basis.items():
            brutto = dez(rappen(b * total / summe)) if summe else dez(rappen(b))
            zeilen.append({"satz": s, "brutto": brutto})
        rest = total - sum((z["brutto"] for z in zeilen), Decimal(0))
        if rest:
            g = max(zeilen, key=lambda z: abs(z["brutto"]))
            g["brutto"] += rest
        for z in zeilen:
            z["netto"] = dez(rappen(z["brutto"] / (1 + dez(z["satz"]) / 100)))
            z["mwst"] = z["brutto"] - z["netto"]
    else:
        for s, b in basis.items():
            netto = dez(rappen(b))
            mwst = dez(rappen(b * dez(s) / 100))
            zeilen.append({"satz": s, "netto": netto, "mwst": mwst, "brutto": netto + mwst})
        # Abgleich mit den gespeicherten Totalen (MWST wurde ueber alle Zeilen
        # gerundet) – Differenz auf die groesste Gruppe, Debitor = Total
        g = max(zeilen, key=lambda z: abs(z["brutto"]))
        d_mwst = dez(inv.vat_amount or 0) - sum((z["mwst"] for z in zeilen), Decimal(0))
        if d_mwst and abs(d_mwst) <= Decimal("0.05") * len(zeilen):
            g["mwst"] += d_mwst
            g["brutto"] += d_mwst
        rest = total - sum((z["brutto"] for z in zeilen), Decimal(0))
        if rest:
            g["netto"] += rest
            g["brutto"] += rest
    out = []
    for z in zeilen:
        out.append({"satz": z["satz"], "code": code_fuer_satz(z["satz"], null_code), "brutto": rappen(z["brutto"]),
                    "netto": rappen(z["netto"]), "mwst": rappen(z["mwst"])})
    return sorted(out, key=lambda z: -z["satz"])


def _zeile(datum, beleg, text_, soll, haben, betrag, code=None, satz=None, rolle=None) -> dict:
    """Buchungszeile vorzeichenrichtig: negativer Betrag → Soll/Haben getauscht."""
    betrag = rappen(betrag)
    if betrag < 0:
        soll, haben, betrag = haben, soll, -betrag
    return {"datum": datum, "beleg_nr": (beleg or "")[:50], "text": (text_ or "")[:300], "soll": soll,
            "haben": haben, "betrag": betrag, "mwst_code": code, "mwst_satz": satz, "mwst_rolle": rolle}


def rechnung_zeilen(inv, kunde: str = "", pflichtig: bool = True, ertrag: str = KONTO_ERTRAG_ABO,
                    ks: Optional[dict] = None, null_code: str = "ausgenommen") -> List[dict]:
    """Rechnung: Debitor an Ertrag je Satz + MWST (TechPrax buche_rechnung).
    Abo-Rechnungen: `ertrag` = Abo-Vorauszahlungen (2030) – der Ertrag wird ueber
    die Vertragsdauer aufgeloest, die MWST ist sofort geschuldet."""
    ks = ks or {}
    deb, mwst_k = ks.get("konto_debitoren", KONTO_DEBITOREN), ks.get("konto_mwst", KONTO_MWST)
    text_ = f"Rechnung {inv.invoice_nr} {kunde}".strip()
    zeilen = []
    for t in rechnung_teile(inv, null_code):
        code = t["code"] if pflichtig else None
        netto, mwst = t["netto"], t["mwst"]
        if not pflichtig:          # nicht MWST-pflichtig: alles Ertrag
            netto, mwst = t["brutto"], 0.0
        if netto:
            zeilen.append(_zeile(inv.date, inv.invoice_nr, text_, deb, ertrag, netto,
                                 code, t["satz"] if pflichtig else None, "netto" if code else None))
        if mwst:
            zeilen.append(_zeile(inv.date, inv.invoice_nr, f"{text_} (MWST {t['satz']:g}%)", deb,
                                 mwst_k, mwst, code, t["satz"], "steuer"))
    return [z for z in zeilen if z["betrag"]]


def zahlung_zeilen(p, inv=None, kunde: str = "", ks: Optional[dict] = None) -> List[dict]:
    """Zahlung: Geldkonto an Debitor (TechPrax buche_zahlung). Negativ = Rueckerstattung."""
    ks = ks or {}
    art = (p.payment_method or "bank").lower()
    geld = ks.get(GELDKONTO_KEY.get(art, "konto_bank"), {"konto_kasse": "1000", "konto_karten": "1030"}
                  .get(GELDKONTO_KEY.get(art, "konto_bank"), "1020"))
    nr = inv.invoice_nr if inv is not None else f"Z{p.id}"
    text_ = f"Zahlung {ZAHLART_LABEL.get(art, art)} {nr} {kunde}".strip()
    if not rappen(p.amount or 0):
        return []
    return [_zeile(p.date, nr, text_, geld, ks.get("konto_debitoren", KONTO_DEBITOREN), p.amount or 0)]


def _pos_datum(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return datetime.fromisoformat(str(v)).date()
    except (TypeError, ValueError):
        return None


def kasse_zeilen(r, pflichtig: bool = True, ertrag: str = KONTO_ERTRAG_ABO, ks: Optional[dict] = None,
                 null_code: str = "ausgenommen") -> List[dict]:
    """Frueherer Kassenverkauf: Geldkonto an Ertrag + MWST (Barverkauf)."""
    datum = _pos_datum(r.sale_date)
    brutto = rappen(r.total_price or 0)
    if not datum or not brutto:
        return []
    satz = float(MWST_NORMAL if r.vat_rate is None else r.vat_rate)
    sub, vat = rappen(r.subtotal or 0), rappen(r.vat_amount or 0)
    if satz and not (sub and rappen(sub + vat) == brutto):
        sub = rappen(dez(brutto) / (1 + dez(satz) / 100))
        vat = rappen(dez(brutto) - dez(sub))
    elif not satz:
        sub, vat = brutto, 0.0
    if not pflichtig:
        sub, vat = brutto, 0.0
    ks = ks or {}
    art = (r.payment_method or "bar").lower()
    key = GELDKONTO_KEY.get(art, "konto_kasse")
    geld = ks.get(key, {"konto_kasse": "1000", "konto_karten": "1030"}.get(key, "1020"))
    mwst_k = ks.get("konto_mwst", KONTO_MWST)
    beleg = r.receipt_nr or f"K-{r.id}"
    text_ = f"Kassenverkauf {r.article_name or ''}".strip()
    code = code_fuer_satz(satz, null_code) if pflichtig else None
    zeilen = [_zeile(datum, beleg, text_, geld, ertrag, sub, code, satz if pflichtig else None,
                     "netto" if code else None)]
    if vat:
        zeilen.append(_zeile(datum, beleg, f"{text_} (MWST {satz:g}%)", geld, mwst_k, vat,
                             code, satz, "steuer"))
    return [z for z in zeilen if z["betrag"]]


def fingerprint(zeilen: List[dict]) -> str:
    """Fingerabdruck der Soll-Zeilen eines Belegs (ohne Buchungstext)."""
    key = sorted((z["datum"].isoformat(), z["beleg_nr"], z["soll"], z["haben"], f"{z['betrag']:.2f}",
                  z["mwst_code"] or "", f"{z['mwst_satz'] or 0:g}") for z in zeilen)
    return hashlib.sha1(json.dumps(key).encode("utf-8")).hexdigest()


# ── Abgleich (Sync) ──────────────────────────────────────────────────────────
SYNC_PRAEFIXE = ("rechnung:", "zahlung:", "kasse:", "abgrenzung:")


def _pos_rows(db: Session, since: Optional[date] = None):
    try:
        sql = ("SELECT id, receipt_nr, article_name, total_price, subtotal, vat_amount, vat_rate, "
               "payment_method, booking_account, sale_date, is_cancelled FROM finanzen.pos_sales")
        params = {}
        if since:
            sql += " WHERE sale_date >= :since"
            params["since"] = since.isoformat()
        return db.execute(text(sql), params).fetchall()
    except Exception:
        return []


def _signatur(db: Session) -> str:
    """Billiger Aenderungs-Detektor der Quelldaten (damit nicht jede Seite
    alle Belege neu vergleicht)."""
    from app.models.invoice import Invoice, Payment
    teile = [
        db.query(func.count(Invoice.id), func.max(Invoice.id), func.max(Invoice.updated_at),
                 func.sum(Invoice.total)).one(),
        db.query(func.count(Payment.id), func.max(Payment.id), func.sum(Payment.amount),
                 func.max(Payment.date)).one(),
        db.query(func.count(Buchung.id), func.max(Buchung.id)).one(),
        (sperre(db).id if sperre(db) else 0,
         tuple(einstellung(db, k) for k in EINSTELLUNG_VORGABEN if k != "sync_signatur")),
    ]
    from app.services import buchhaltung_abo as ba
    teile += ba.signatur_teile(db)
    try:
        teile.append(tuple(db.execute(text(
            "SELECT count(*), max(id), sum(is_cancelled), sum(total_price) FROM finanzen.pos_sales")).one()))
    except Exception:
        pass
    return hashlib.sha1(repr(teile).encode("utf-8")).hexdigest()


def sync_bei_bedarf(db: Session, benutzer: str = "system") -> Optional[dict]:
    """sync() nur, wenn sich die Quelldaten seit dem letzten Lauf geaendert haben."""
    ensure_setup(db)
    sig = _signatur(db)
    if sig == einstellung(db, "sync_signatur"):
        return None
    return sync(db, benutzer=benutzer)


def sync(db: Session, since: Optional[date] = None, benutzer: str = "system") -> dict:
    """Auto-Buchungen aus Rechnungen, Zahlungen und frueheren Kassenverkaeufen
    idempotent ableiten. since: nur Belege ab diesem Datum (ohne Waisen-Pruefung)."""
    from app.models.invoice import Invoice, Payment
    from app.models.member import Member

    from app.services import buchhaltung_abo as ba

    ensure_setup(db)
    bis = sperre_bis(db)
    _pv = [(date.fromisoformat(e["ab"]), e["wert"] != "0") for e in verlauf(db, "mwst_pflichtig")]

    def pflichtig(d):            # MWST-Pflicht am Belegdatum
        w = EINSTELLUNG_VORGABEN["mwst_pflichtig"] != "0"
        for ab, val in _pv:
            if ab <= d:
                w = val
        return w

    null_code = einstellung(db, "null_satz_code")
    ks = kontoset(db)
    for nr in set(ks.values()):
        konto_sicherstellen(db, nr)
    vertraege = ba.vertraege(db, ks, pflichtig, null_code)
    abo_rechnungen = {i.id for v in vertraege.values() for i in v.rechnungen}
    stats = {"neu": 0, "storniert": 0, "gegenbuchungen": 0, "verschoben": 0, "belege": 0, "geaendert": 0}

    aktive = defaultdict(list)
    q = db.query(Buchung).filter(Buchung.storniert == False, Buchung.herkunft.isnot(None))  # noqa: E712
    for b in q.all():
        if b.herkunft.startswith(SYNC_PRAEFIXE):
            aktive[b.herkunft].append(b)

    namen = {}

    def kunde(member_id):
        if member_id not in namen:
            m = db.get(Member, member_id) if member_id else None
            namen[member_id] = (m.display_name if m else "") or ""
        return namen[member_id]

    soll: Dict[str, tuple] = {}   # herkunft → (zeilen, text_fn)
    iq = db.query(Invoice)
    if since:
        iq = iq.filter(Invoice.date >= since)
    rechnungen = {}
    for inv in iq.all():
        rechnungen[inv.id] = inv
        h = f"rechnung:{inv.id}"
        if inv.status in ("draft", "cancelled"):
            soll[h] = []
        else:
            ertrag = ks["konto_abo_voraus"] if inv.id in abo_rechnungen else ks["konto_ertrag_rechnung"]
            soll[h] = rechnung_zeilen(inv, "", pflichtig(inv.date), ertrag, ks, null_code)
            soll[h + "#"] = inv  # Merker fuer den Text
    pq = db.query(Payment)
    if since:
        pq = pq.filter(Payment.date >= since)
    for p in pq.all():
        inv = rechnungen.get(p.invoice_id) or (db.get(Invoice, p.invoice_id) if p.invoice_id else None)
        soll[f"zahlung:{p.id}"] = zahlung_zeilen(p, inv, "", ks)
        soll[f"zahlung:{p.id}#"] = (p, inv)
    for r in _pos_rows(db, since):
        h = f"kasse:{r.id}"
        if r.is_cancelled:
            soll[h] = []
        else:
            ertrag = konto_sicherstellen(db, r.booking_account or KONTO_ERTRAG_ABO)
            soll[h] = kasse_zeilen(r, pflichtig(_pos_datum(r.sale_date) or date.today()), ertrag, ks,
                                   null_code)
    heute = date.today()
    for v in vertraege.values():                 # Abo-Ertragsaufloesung je Monat
        soll.update(ba.aufloesung_zeilen(v, heute, ks))
    if since is None:
        for h in aktive:
            if h not in soll:
                soll[h] = []        # Beleg geloescht → stornieren

    for h, zeilen in list(soll.items()):
        if h.endswith("#"):
            continue
        # Buchungstexte mit Mitgliedname erst jetzt (nur fuer neue Buchungen noetig)
        merker = soll.get(h + "#")

        def texte(zs, merker=merker, h=h):
            if merker is None:
                return zs
            if h.startswith("rechnung:"):
                name = kunde(merker.member_id)
                for z in zs:
                    z["text"] = z["text"].replace(f"Rechnung {merker.invoice_nr}",
                                                  f"Rechnung {merker.invoice_nr} {name}".rstrip(), 1)[:300]
            else:
                p, inv = merker
                name = kunde(inv.member_id) if inv is not None else ""
                for z in zs:
                    z["text"] = f"{z['text']} {name}".strip()[:300]
            return zs

        _abgleich(db, h, zeilen, aktive.get(h, []), bis, stats, benutzer, texte)
    stats["belege"] = len([h for h in soll if not h.endswith("#")])
    einstellung_setzen(db, "sync_signatur", "")
    db.commit()
    einstellung_setzen(db, "sync_signatur", _signatur(db))
    db.commit()
    return stats


def _abgleich(db, herkunft, zeilen, aktive, bis, stats, benutzer, texte=None) -> None:
    fp = fingerprint(zeilen) if zeilen else None
    umgekehrt = {b.storno_von_id for b in aktive if b.storno_von_id}
    wirksam = [b for b in aktive if not b.storno_von_id and b.id not in umgekehrt]
    if zeilen and wirksam and all(b.fingerprint == fp for b in wirksam):
        return
    if not zeilen and not wirksam:
        return
    jetzt = datetime.now()
    offen = erster_offener_tag(bis)
    if (herkunft or "").startswith("abgrenzung:"):
        grund = "Abo-Auflösung neu berechnet"
    else:
        grund = "Beleg geändert" if zeilen else "Beleg storniert, Entwurf oder gelöscht"
    if wirksam:
        stats["geaendert"] += 1
    for b in wirksam:
        if ist_gesperrt(b.datum, bis):
            db.add(Buchung(datum=offen, beleg_nr=b.beleg_nr, text=f"Korrektur: {b.text}"[:300],
                           soll=b.haben, haben=b.soll, betrag=b.betrag, mwst_code=b.mwst_code,
                           mwst_satz=b.mwst_satz, mwst_rolle=b.mwst_rolle, herkunft=herkunft,
                           storno_von_id=b.id, erfasst_von=benutzer,
                           notiz=f"Gegenbuchung zu #{b.id} vom {b.datum:%d.%m.%Y} ({grund}, Periode gesperrt)"))
            stats["gegenbuchungen"] += 1
        else:
            b.storniert, b.storniert_am, b.storniert_von, b.storno_grund = True, jetzt, benutzer, grund
            stats["storniert"] += 1
    if texte and zeilen:
        zeilen = texte([dict(z) for z in zeilen])
    for z in zeilen:
        datum, notiz = z["datum"], None
        if ist_gesperrt(datum, bis):
            notiz = f"Belegdatum {datum:%d.%m.%Y} liegt in gesperrter Periode – im ersten offenen Tag gebucht"
            datum = offen
            stats["verschoben"] += 1
        db.add(Buchung(datum=datum, beleg_nr=z["beleg_nr"], text=z["text"] or herkunft, soll=z["soll"],
                       haben=z["haben"], betrag=z["betrag"], mwst_code=z["mwst_code"],
                       mwst_satz=z["mwst_satz"], mwst_rolle=z["mwst_rolle"], herkunft=herkunft,
                       fingerprint=fp, manuell=False, erfasst_von=benutzer, notiz=notiz))
        stats["neu"] += 1


# ── Manuelle Buchungen ───────────────────────────────────────────────────────
class BuchungsFehler(ValueError):
    pass


def vorsteuer_konto_nr(soll_nr: str) -> str:
    """1170 / Ziff. 400 = Material, Waren, DL (Klasse 4, Vorraete 12xx);
    1171 / Ziff. 405 = Investitionen und uebriger Betriebsaufwand (TechPrax)."""
    nr = (soll_nr or "").strip()
    return "1170" if not nr or nr.startswith(("4", "12")) else "1171"


def steuerseite(soll: Konto, haben: Konto) -> Optional[str]:
    if haben is not None and haben.typ == "ertrag":
        return "umsatzsteuer"
    if soll is not None and (soll.typ == "aufwand" or soll.nummer.startswith(("14", "15", "16", "17"))):
        return "vorsteuer"
    if soll is not None and soll.typ == "ertrag":
        return "umsatzsteuer"       # Erloesminderung
    return None


def aufteilen(betrag: float, code: str, art: str = "inkl"):
    """(netto, steuer, brutto) eines Buchungsbetrags (TechPrax mwst.aufteilen)."""
    b = dez(rappen(betrag))
    s = MWST_CODE_SAETZE.get(code or "")
    if not s:
        return float(b), 0.0, float(b)
    if art == "exkl":
        steuer = dez(rappen(b * dez(s) / 100))
        return float(b), float(steuer), float(b + steuer)
    steuer = dez(rappen(b * dez(s) / (100 + dez(s))))
    return float(b - steuer), float(steuer), float(b)


def manuell_buchen(db: Session, datum: date, beleg_nr: str, text_: str, soll: str, haben: str,
                   betrag: float, mwst_code: str = "", mwst_art: str = "inkl", benutzer: str = "") -> List[Buchung]:
    """Manuelle Buchung, optional mit MWST-Aufteilung in Netto- und Steuerzeile."""
    konten = konten_map(db)
    ks, kh = konten.get(soll), konten.get(haben)
    if not ks or not kh:
        raise BuchungsFehler("Soll- oder Haben-Konto existiert nicht.")
    if soll == haben:
        raise BuchungsFehler("Soll- und Haben-Konto müssen verschieden sein.")
    if not text_.strip():
        raise BuchungsFehler("Buchungstext fehlt.")
    if not betrag or rappen(betrag) <= 0:
        raise BuchungsFehler("Betrag muss grösser als 0 sein.")
    if ist_gesperrt(datum, sperre_bis(db)):
        raise BuchungsFehler(f"Das Datum {datum:%d.%m.%Y} liegt in einer gesperrten Periode.")
    if not (ks.aktiv and kh.aktiv):
        raise BuchungsFehler("Inaktive Konten können nicht bebucht werden.")
    mwst_code = (mwst_code or "").strip()
    if mwst_code and mwst_code not in MWST_CODE_SAETZE:
        raise BuchungsFehler("Unbekannter MWST-Code.")
    gruppe = f"manuell:{datetime.now():%Y%m%d%H%M%S}-{uuid.uuid4().hex[:6]}"
    netto, steuer, brutto = aufteilen(betrag, mwst_code, mwst_art)
    satz = MWST_CODE_SAETZE.get(mwst_code) if mwst_code else None
    seite = steuerseite(ks, kh) if mwst_code else None
    if mwst_code and steuer and seite is None:
        raise BuchungsFehler("MWST-Code nur bei Ertrags- oder Aufwandsbuchungen möglich.")
    if seite == "vorsteuer" and not vorsteuerabzug(db, datum):
        # Saldosteuersatz / nicht pflichtig: kein Vorsteuerabzug → Aufwand brutto
        netto, steuer = brutto, 0.0
    zeilen = []
    gemeinsam = dict(datum=datum, beleg_nr=(beleg_nr or "")[:50], herkunft=gruppe, manuell=True,
                     erfasst_von=benutzer, mwst_code=mwst_code or None, mwst_satz=satz)
    if not steuer:
        zeilen.append(Buchung(text=text_[:300], soll=soll, haben=haben, betrag=brutto,
                              mwst_rolle="netto" if mwst_code else None, **gemeinsam))
    else:
        zeilen.append(Buchung(text=text_[:300], soll=soll, haben=haben, betrag=netto,
                              mwst_rolle="netto", **gemeinsam))
        if seite == "vorsteuer":
            vst = konto_sicherstellen(db, vorsteuer_konto_nr(soll))
            s_soll, s_haben = vst, haben
        elif kh.typ == "ertrag":
            s_soll, s_haben = soll, konto(db, "konto_mwst")
        else:                       # Erloesminderung: Ertrag im Soll
            s_soll, s_haben = konto(db, "konto_mwst"), haben
        zeilen.append(Buchung(text=f"{text_} (MWST {satz:g}%)"[:300], soll=s_soll, haben=s_haben,
                              betrag=steuer, mwst_rolle="steuer", **gemeinsam))
    for z in zeilen:
        db.add(z)
    db.commit()
    return zeilen


def stornieren(db: Session, buchung_id: int, benutzer: str = "", grund: str = "") -> int:
    """Manuelle Buchung (alle Zeilen derselben Gruppe) stornieren. Auto-Buchungen
    folgen ihrem Beleg und lassen sich hier nicht stornieren."""
    b = db.get(Buchung, buchung_id)
    if b is None:
        raise BuchungsFehler("Buchung nicht gefunden.")
    if b.storniert:
        raise BuchungsFehler("Buchung ist bereits storniert.")
    if not b.manuell:
        raise BuchungsFehler("Automatische Buchungen folgen ihrem Beleg – bitte die Rechnung, Zahlung "
                             "bzw. den Beleg ändern oder stornieren.")
    gruppe = db.query(Buchung).filter(Buchung.herkunft == b.herkunft, Buchung.storniert == False).all() \
        if b.herkunft else [b]  # noqa: E712
    bis = sperre_bis(db)
    if any(ist_gesperrt(x.datum, bis) for x in gruppe):
        raise BuchungsFehler("Die Buchung liegt in einer gesperrten Periode und kann nicht storniert werden. "
                             "Korrektur als neue Buchung im offenen Zeitraum erfassen.")
    jetzt = datetime.now()
    for x in gruppe:
        x.storniert, x.storniert_am, x.storniert_von = True, jetzt, benutzer
        x.storno_grund = (grund or "manuell storniert")[:200]
    db.commit()
    return len(gruppe)


# ── Salden und Auswertungen ──────────────────────────────────────────────────
def _gueltig(q):
    return q.filter(Buchung.storniert == False)  # noqa: E712


def konto_salden(db: Session, bis: Optional[date] = None, von: Optional[date] = None,
                 ohne_herkunft_praefix: tuple = ()) -> Dict[str, tuple]:
    """{kontonummer: (soll, haben)} aus nicht stornierten Buchungen."""
    def summe(spalte):
        q = _gueltig(db.query(spalte, func.coalesce(func.sum(Buchung.betrag), 0.0)))
        if bis is not None:
            q = q.filter(Buchung.datum <= bis)
        if von is not None:
            q = q.filter(Buchung.datum >= von)
        for p in ohne_herkunft_praefix:
            q = q.filter((Buchung.herkunft.is_(None)) | (~Buchung.herkunft.like(p + "%")))
        return dict(q.group_by(spalte).all())
    s, h = summe(Buchung.soll), summe(Buchung.haben)
    return {k: (rappen(s.get(k, 0.0)), rappen(h.get(k, 0.0))) for k in set(s) | set(h)}


def saldo(db: Session, nr: str, bis: Optional[date] = None, von: Optional[date] = None) -> float:
    """Saldo Soll − Haben."""
    s, h = konto_salden(db, bis, von).get(nr, (0.0, 0.0))
    return rappen(dez(s) - dez(h))


def saldenliste(db: Session, von: date, bis: date) -> dict:
    konten = konten_map(db)
    vor = konto_salden(db, von - timedelta(days=1))
    per = konto_salden(db, bis, von)
    zeilen, ts, th = [], Decimal(0), Decimal(0)
    for nr in sorted(set(vor) | set(per) | set(konten)):
        k = konten.get(nr)
        vs, vh = vor.get(nr, (0.0, 0.0))
        ps, ph = per.get(nr, (0.0, 0.0))
        if not (vs or vh or ps or ph):
            continue
        anfang = dez(vs) - dez(vh) if (k is None or k.ist_bilanzkonto) else Decimal(0)
        ende = anfang + dez(ps) - dez(ph)
        ts += dez(ps)
        th += dez(ph)
        zeilen.append({"nr": nr, "konto": k, "bezeichnung": k.bezeichnung if k else "(unbekanntes Konto)",
                       "typ": k.typ if k else "", "anfang": float(anfang), "soll": ps, "haben": ph,
                       "ende": float(ende)})
    return {"von": von, "bis": bis, "zeilen": zeilen, "total_soll": float(ts), "total_haben": float(th),
            "differenz": float(ts - th)}


def kontoblatt(db: Session, nr: str, von: date, bis: date) -> dict:
    k = db.query(Konto).filter(Konto.nummer == nr).first()
    bilanz = k is None or k.ist_bilanzkonto
    anfang = saldo(db, nr, von - timedelta(days=1)) if bilanz else 0.0
    rows = (_gueltig(db.query(Buchung)).filter((Buchung.soll == nr) | (Buchung.haben == nr),
                                               Buchung.datum >= von, Buchung.datum <= bis)
            .order_by(Buchung.datum, Buchung.id).all())
    lauf = dez(anfang)
    zeilen = []
    ts = th = Decimal(0)
    for b in rows:
        s = dez(b.betrag) if b.soll == nr else Decimal(0)
        h = dez(b.betrag) if b.haben == nr else Decimal(0)
        lauf += s - h
        ts += s
        th += h
        zeilen.append({"b": b, "gegen": b.haben if b.soll == nr else b.soll, "soll": float(s),
                       "haben": float(h), "saldo": float(lauf)})
    return {"konto": k, "nr": nr, "von": von, "bis": bis, "anfang": anfang, "zeilen": zeilen,
            "total_soll": float(ts), "total_haben": float(th), "ende": float(lauf)}


def _netto(salden, k: Konto) -> float:
    s, h = salden.get(k.nummer, (0.0, 0.0))
    return rappen(dez(s) - dez(h)) if k.orientierung == "soll" else rappen(dez(h) - dez(s))


def ergebnis(db: Session, bis: date, von: Optional[date] = None) -> float:
    """Ertrag − Aufwand (ohne Abschlusskonto 9200)."""
    salden = konto_salden(db, bis, von)
    total = Decimal(0)
    for k in db.query(Konto).filter(Konto.typ.in_(("ertrag", "aufwand")), Konto.nummer != ABSCHLUSSKONTO):
        s, h = salden.get(k.nummer, (0.0, 0.0))
        total += dez(h) - dez(s)
    return float(total)


def bilanz(db: Session, stichtag: date) -> dict:
    """Bilanz per Stichtag (OR 959a), laufendes Ergebnis im Eigenkapital."""
    salden = konto_salden(db, stichtag)
    je_gruppe = defaultdict(list)
    for k in db.query(Konto).filter(Konto.typ.in_(("aktiven", "passiven"))).order_by(Konto.nummer):
        b = _netto(salden, k)
        if b:
            je_gruppe[gruppe_fuer_nummer(k.nummer, k.typ)].append({"konto": k, "betrag": b})
    erg = rappen(ergebnis(db, stichtag))
    seiten = []
    for code, label, abschnitte in BILANZ_STRUKTUR:
        seite = {"code": code, "label": label, "abschnitte": [], "total": 0.0}
        for ab, ab_label in abschnitte:
            a = {"code": ab, "label": ab_label, "positionen": [], "total": 0.0}
            for c in sorted((c for c in je_gruppe if gruppe_info(c)["abschnitt"] == ab),
                            key=lambda c: gruppe_info(c)["sort"]):
                pos = {"label": gruppe_info(c)["label"], "konten": je_gruppe[c],
                       "betrag": rappen(sum(dez(z["betrag"]) for z in je_gruppe[c]))}
                a["positionen"].append(pos)
                a["total"] = rappen(dez(a["total"]) + dez(pos["betrag"]))
            if ab == "ek":
                a["positionen"].append({"label": "Jahresergebnis (laufend, nicht verbucht)", "konten": [],
                                        "betrag": erg, "ist_ergebnis": True})
                a["total"] = rappen(dez(a["total"]) + dez(erg))
            seite["abschnitte"].append(a)
            seite["total"] = rappen(dez(seite["total"]) + dez(a["total"]))
        seiten.append(seite)
    return {"stichtag": stichtag, "seiten": seiten, "ergebnis": erg,
            "differenz": rappen(dez(seiten[0]["total"]) - dez(seiten[1]["total"]))}


def erfolgsrechnung(db: Session, von: date, bis: date) -> dict:
    """Mehrstufige Erfolgsrechnung (OR 959b Abs. 2)."""
    salden = konto_salden(db, bis, von)
    je_ab = defaultdict(list)
    for k in db.query(Konto).filter(Konto.typ.in_(("ertrag", "aufwand")),
                                    Konto.nummer != ABSCHLUSSKONTO).order_by(Konto.nummer):
        s, h = salden.get(k.nummer, (0.0, 0.0))
        netto_ertrag = rappen(dez(h) - dez(s))     # Ertrag positiv, Aufwand negativ
        if netto_ertrag:
            je_ab[gruppe_info(gruppe_fuer_nummer(k.nummer, k.typ))["abschnitt"]].append(
                {"konto": k, "ertrag": netto_ertrag})
    zeilen, lauf = [], Decimal(0)
    for schritt in ER_STRUKTUR:
        if schritt[0] == "pos":
            _, ab, label, vz = schritt
            konten = je_ab.get(ab, [])
            netto = sum((dez(z["ertrag"]) for z in konten), Decimal(0))
            lauf += netto
            anzeige = [{"konto": z["konto"], "betrag": rappen(dez(z["ertrag"]) * vz)} for z in konten]
            zeilen.append({"art": "pos", "label": label, "betrag": rappen(netto * vz), "konten": anzeige})
        else:
            zeilen.append({"art": "sum", "label": schritt[2], "betrag": rappen(lauf)})
    return {"von": von, "bis": bis, "zeilen": zeilen, "ergebnis": rappen(lauf)}


# ── Pruefungen ───────────────────────────────────────────────────────────────
def debitoren_offen(db: Session, stichtag: Optional[date] = None) -> List[dict]:
    """Offene Posten per Stichtag: Total gestellter Rechnungen − Zahlungen bis Stichtag."""
    from app.models.invoice import Invoice
    stichtag = stichtag or date.today()
    out = []
    for inv in (db.query(Invoice).filter(Invoice.status.notin_(("draft", "cancelled")),
                                         Invoice.date <= stichtag).order_by(Invoice.date, Invoice.id)):
        bezahlt = sum((dez(p.amount or 0) for p in inv.payments if p.date <= stichtag), Decimal(0))
        offen = dez(inv.total or 0) - bezahlt
        out.append({"inv": inv, "bezahlt": float(bezahlt), "offen": float(offen)})
    return out


def pruefungen(db: Session) -> List[dict]:
    """Konsistenz-Checks (TechPrax utils/konsistenz.py, Auswahl)."""
    from app.models.invoice import Invoice
    befunde = []
    st = konto_salden(db)
    ts = sum(dez(s) for s, _ in st.values())
    th = sum(dez(h) for _, h in st.values())
    if ts != th:
        befunde.append({"art": "fehler", "text": f"Journal unausgeglichen: Soll {ts} ≠ Haben {th}."})
    offen = sum((dez(x["offen"]) for x in debitoren_offen(db)), Decimal(0))
    deb = dez(saldo(db, konto(db, "konto_debitoren")))
    if offen != deb:
        befunde.append({"art": "fehler", "text": f"Debitoren {konto(db, 'konto_debitoren')} (CHF {deb}) ≠ offene Rechnungen "
                                                   f"(CHF {offen}) – Differenz CHF {deb - offen}."})
    abw = [inv.invoice_nr for inv in db.query(Invoice).filter(Invoice.status.notin_(("draft",))).all()
           if rappen(sum(dez(p.amount or 0) for p in inv.payments)) != rappen(inv.paid_amount or 0)]
    if abw:
        befunde.append({"art": "hinweis", "text": "Bezahlt-Betrag der Rechnung stimmt nicht mit den erfassten "
                                                    "Zahlungen überein (nur Zahlungen werden gebucht): "
                                                    + ", ".join(abw[:10]) + (" …" if len(abw) > 10 else "")})
    try:
        from app.services import buchhaltung_abo as ba
        a = ba.stand(db, date.today())
        if abs(a["differenz"]) >= 0.005:
            befunde.append({"art": "fehler", "text": f"Abo-Vorauszahlungen {a['konto']}: Saldo CHF "
                            f"{a['saldo_konto']:.2f} ≠ Summe offene Abo-Schulden CHF {a['summe_journal']:.2f}."})
        if abs(a["uebrige"]) >= 0.005:
            befunde.append({"art": "hinweis", "text": f"Auf {a['konto']} liegen CHF {a['uebrige']:.2f} aus "
                                                        "Buchungen ohne Abo-Vertrag (manuell)."})
    except Exception as e:  # noqa: BLE001
        befunde.append({"art": "hinweis", "text": f"Abo-Abstimmung nicht möglich: {e}"})
    unbekannt = sorted(set(st) - set(konten_map(db)))
    if unbekannt:
        befunde.append({"art": "fehler", "text": "Buchungen auf Konten ohne Kontenplan-Eintrag: "
                                                   + ", ".join(unbekannt)})
    return befunde


# ── Perioden-Hilfen ──────────────────────────────────────────────────────────
def monat_grenzen(jahr: int, monat: int):
    import calendar
    return date(jahr, monat, 1), date(jahr, monat, calendar.monthrange(jahr, monat)[1])


def quartal_grenzen(jahr: int, q: int):
    ende = {1: (3, 31), 2: (6, 30), 3: (9, 30), 4: (12, 31)}[q]
    return date(jahr, 3 * q - 2, 1), date(jahr, *ende)


def parse_datum(wert, vorgabe: Optional[date] = None) -> Optional[date]:
    if not wert:
        return vorgabe
    w = str(wert).strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(w, fmt).date()
        except ValueError:
            continue
    return vorgabe


def parse_betrag(wert) -> Optional[float]:
    if wert is None or not str(wert).strip():
        return None
    try:
        return float(str(wert).replace("'", "").replace("’", "").replace(" ", "").replace(",", "."))
    except ValueError:
        return None
