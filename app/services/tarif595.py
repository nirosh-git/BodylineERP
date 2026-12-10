"""
Tarif 595 – Mapping der Bodyline-Vertragsarten auf Tarifziffern
================================================================
Portiert aus rechnung595.ch (src/lib/bodylineContracts.ts, ahv.ts, gln.ts,
insurers.ts, companyIds.ts, invoiceNumber.ts, receipts-Validierung). Bodyline
erstellt die Rückforderungsbelege selbst: PDF, Barcodeblatt und XML 5.0 in
app/services/tarif595_docs.py.

WICHTIG – Nummernkollision: Die Vertragsart-Nummer von Bodyline ist NICHT die
Tarifziffer nach Tarif 595 (z.B. Bodyline 3001 "Kombi" vs. Tarif 3001 "Antara").

Die Tarifziffer hängt vom Abo-Beginn ab (contract_tariff):
                bis 31.12.2026                 ab 1.1.2027 (erweiterter Tarif)
Fitness         1001 x Monate                  Jahresabo 1000 x 1, sonst 1001 x Monate
Kombi           1002 x Monate                  Jahresabo 1015 x 1, sonst 1016 x Monate
Gruppenkurse    3009 x Monate                  Jahresabo 1021 x 1, sonst 1022 x Monate
10er-Abo        3010 x 10 Lektionen            1023 (Groupfitness, Einzeleintritt) x 10
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

# Ab diesem Abo-Beginn gilt der erweiterte Tarif 595.
TARIFF_2027_FROM = date(2027, 1, 1)

ARTEN = {
    "fitness": "Fitness (Training auf der Trainingsfläche)",
    "kombi": "Kombi (Trainingsfläche + Gruppenkurse)",
    "gruppenkurse": "Gruppenkurse (Groupfitness)",
}

# Verwendete Tarifziffern: offizieller Tariftext (unverändert) und Gültigkeit.
# Quelle: Tarif_595_..._20260603.xlsx via rechnung595 tarif595Catalog.ts
TARIFF_CODES = {
    "1000": ("Training auf der Trainingsfläche, pro 1 Jahr", date(2027, 1, 1), None),
    "1001": ("Training auf der Trainingsfläche, pro 1 Monat", date(2019, 1, 1), None),
    "1002": ("Training auf der Trainingsfläche und Wellness, pro 1 Monat", date(2019, 1, 1), None),
    "1015": ("Training auf der Trainingsfläche und Groupfitness, pro 1 Jahr", date(2027, 1, 1), None),
    "1016": ("Training auf der Trainingsfläche und Groupfitness, pro 1 Monat", date(2027, 1, 1), None),
    "1021": ("Groupfitness, pro 1 Jahr", date(2027, 1, 1), None),
    "1022": ("Groupfitness, pro 1 Monat", date(2027, 1, 1), None),
    "1023": ("Groupfitness, Einzeleintritt", date(2027, 1, 1), None),
    "3009": ("Körper- und Bewegungsschulung, pro 1 Monat", date(2021, 1, 1), date(2026, 12, 31)),
    "3010": ("Körper- und Bewegungsschulung, pro 1 Lektion", date(2021, 1, 1), date(2026, 12, 31)),
}


def tariff_label(code: str) -> str:
    entry = TARIFF_CODES.get(code)
    return entry[0] if entry else ""


def tariff_valid_on(code: str, d: date) -> bool:
    entry = TARIFF_CODES.get(code)
    if not entry:
        return False  # unbekannte Ziffer: nicht abrechenbar
    _, frm, until = entry
    return d >= frm and (until is None or d <= until)


# ─── Bodyline-Preisliste "Vertragsarten" (Center-ID 100010) ─────────────

EHEPAAR_NOTE = "Preis pro Person – für jede versicherte Person einen eigenen Beleg erstellen."
KURS_NOTE = (
    "Ab 2027 als Groupfitness abgerechnet: nur zulässig, wenn das Abo mindestens zwei Kursmethoden "
    "aus Aerobic, Krafttraining, Ausdauertraining, Indoorcycling, Bewegung und Koordination oder Yoga "
    "umfasst – und nur mit QualiCert-Zertifizierung «Fitness / Yoga». Bis Ende 2026: Körper- und "
    "Bewegungsschulung."
)
KOMBI_NOTE = (
    "Ab 2027: «Training auf der Trainingsfläche und Groupfitness». Enthält das Abo zusätzlich "
    "Sauna/Wellness, stattdessen die Ziffer mit Wellness (1018/1019) wählen. Bis Ende 2026: "
    "Kombinationsziffer 1002."
)
MTT_NOTE = ("Medizinische Trainingstherapie auf ärztliche Verordnung – läuft über die Physiotherapie "
            "(KVG), nicht über Tarif 595.")
FIRMA_NOTE = ("Arbeitgeberanteil – wird der Firma verrechnet und ist kein Rückforderungsbeleg für eine "
              "versicherte Person.")


@dataclass(frozen=True)
class BodylineContract:
    number: str            # Vertragsart-Nummer von Bodyline
    label: str             # Beschreibung laut Preisliste
    group: str
    months: int
    price: float           # Listenpreis CHF (brutto)
    kind: Optional[str]    # fitness | kombi | gruppenkurse | None = nicht abrechenbar
    lessons: Optional[int] = None
    note: str = ""


def _c(number, label, group, months, price, kind, lessons=None, note=""):
    return BodylineContract(number, label, group, months, float(price), kind, lessons, note)


BODYLINE_CONTRACTS: list[BodylineContract] = [
    # --- Fitness (Training im Fitnesscenter) ---
    _c("1001", "Fitness", "Fitness", 12, 1035, "fitness"),
    _c("1002", "Fitness bis 17.00 Uhr", "Fitness", 12, 960, "fitness"),
    _c("1003", "Fitness Lehrl./Stud./AHV/IV", "Fitness", 12, 960, "fitness"),
    _c("1004", "Fitness Schüler bis 9.Klasse", "Fitness", 12, 885, "fitness"),
    _c("1005", "Fitness Halbjahr", "Fitness", 6, 615, "fitness"),
    _c("1006", "Fitness bis 17.00 Uhr", "Fitness", 6, 555, "fitness"),
    _c("1007", "Fitness Lehrl./Stud./AHV/IV", "Fitness", 6, 555, "fitness"),
    _c("1008", "Fitness Halbjahr Schüler bis 9.Klasse", "Fitness", 6, 525, "fitness"),
    _c("1020", "Fitness Monat", "Fitness", 1, 113, "fitness"),
    _c("1021", "Fitness Monat bis 17.00 Uhr", "Fitness", 1, 103, "fitness"),
    _c("1022", "Fitness Monat Lehrl./Stud./AHV/IV", "Fitness", 1, 103, "fitness"),
    _c("1023", "Fitness Monat Schüler bis 9.Klasse", "Fitness", 1, 95, "fitness"),
    # --- Gruppenkurse ---
    _c("2001", "Gruppenkurse", "Gruppenkurse", 12, 905, "gruppenkurse", note=KURS_NOTE),
    _c("2002", "Gruppenkurse bis 17.00 Uhr", "Gruppenkurse", 12, 830, "gruppenkurse", note=KURS_NOTE),
    _c("2003", "Gruppenkurse Lehrl./Stud./AHV/IV", "Gruppenkurse", 12, 830, "gruppenkurse", note=KURS_NOTE),
    _c("2005", "Gruppenkurse Halbjahr", "Gruppenkurse", 6, 550, "gruppenkurse", note=KURS_NOTE),
    _c("2006", "Gruppenkurse Halbjahr bis 17.00 Uhr", "Gruppenkurse", 6, 490, "gruppenkurse", note=KURS_NOTE),
    _c("2007", "Gruppenkurse Halbjahr Lehrl./Stud./AHV/IV", "Gruppenkurse", 6, 490, "gruppenkurse", note=KURS_NOTE),
    _c("2008", "Gruppenkurse Halbjahr Schüler bis 9.Klasse", "Gruppenkurse", 6, 460, "gruppenkurse", note=KURS_NOTE),
    _c("2020", "Gruppenkurse Monat", "Gruppenkurse", 1, 103, "gruppenkurse", note=KURS_NOTE),
    _c("2021", "Gruppenkurse Monat bis 17.00 Uhr", "Gruppenkurse", 1, 93, "gruppenkurse", note=KURS_NOTE),
    _c("2022", "Gruppenkurse Monat Lehrl./Stud./AHV/IV", "Gruppenkurse", 1, 93, "gruppenkurse", note=KURS_NOTE),
    _c("2023", "Gruppenkurse Monat Schüler bis 9.Klasse", "Gruppenkurse", 1, 85, "gruppenkurse", note=KURS_NOTE),
    # --- Kombi (Training + Gruppenkurse) ---
    _c("3001", "Kombi", "Kombi", 12, 1200, "kombi", note=KOMBI_NOTE),
    _c("3002", "Kombi bis 17.00 Uhr", "Kombi", 12, 1125, "kombi", note=KOMBI_NOTE),
    _c("3003", "Kombi Lehrl./Stud./AHV/IV", "Kombi", 12, 1125, "kombi", note=KOMBI_NOTE),
    _c("3004", "Kombi Schüler bis 9.Klasse", "Kombi", 12, 1050, "kombi", note=KOMBI_NOTE),
    _c("3005", "Kombi Halbjahr", "Kombi", 6, 690, "kombi", note=KOMBI_NOTE),
    _c("3006", "Kombi Halbjahr bis 17.00 Uhr", "Kombi", 6, 630, "kombi", note=KOMBI_NOTE),
    _c("3007", "Kombi Halbjahr Lehrl./Stud./AHV/IV", "Kombi", 6, 630, "kombi", note=KOMBI_NOTE),
    _c("3008", "Kombi Halbjahr Schüler bis 9.Klasse", "Kombi", 6, 600, "kombi", note=KOMBI_NOTE),
    _c("3020", "Kombi Monat", "Kombi", 1, 124, "kombi", note=KOMBI_NOTE),
    _c("3021", "Kombi Monat bis 17.00 Uhr", "Kombi", 1, 114, "kombi", note=KOMBI_NOTE),
    _c("3022", "Kombi Monat Lehrl./Stud./AHV/IV", "Kombi", 1, 114, "kombi", note=KOMBI_NOTE),
    _c("3023", "Kombi Monat Schüler bis 9.Klasse", "Kombi", 1, 106, "kombi", note=KOMBI_NOTE),
    # --- Ehepaar-Abos (Preis pro Person) ---
    _c("5001", "Ehepaar Fitness", "Ehepaar", 12, 960, "fitness", note=EHEPAAR_NOTE),
    _c("5002", "Ehepaar Fitness bis 17.00 Uhr", "Ehepaar", 12, 885, "fitness", note=EHEPAAR_NOTE),
    _c("5003", "Ehepaar Fitness Lehrl./Stud./AHV/IV", "Ehepaar", 12, 885, "fitness", note=EHEPAAR_NOTE),
    _c("5004", "Ehepaar Gruppenkurse", "Ehepaar", 12, 830, "gruppenkurse", note=f"{EHEPAAR_NOTE} {KURS_NOTE}"),
    _c("5005", "Ehepaar Gruppenkurse bis 17.00 Uhr", "Ehepaar", 12, 755, "gruppenkurse", note=f"{EHEPAAR_NOTE} {KURS_NOTE}"),
    _c("5006", "Ehepaar Gruppenkurse Lehrl./Stud./AHV/IV", "Ehepaar", 12, 755, "gruppenkurse", note=f"{EHEPAAR_NOTE} {KURS_NOTE}"),
    _c("5007", "Ehepaar Kombi", "Ehepaar", 12, 1125, "kombi", note=f"{EHEPAAR_NOTE} {KOMBI_NOTE}"),
    _c("5008", "Ehepaar Kombi bis 17.00 Uhr", "Ehepaar", 12, 1050, "kombi", note=f"{EHEPAAR_NOTE} {KOMBI_NOTE}"),
    _c("5009", "Ehepaar Kombi Lehrl./Stud./AHV/IV", "Ehepaar", 12, 1050, "kombi", note=f"{EHEPAAR_NOTE} {KOMBI_NOTE}"),
    # --- 10er-Abos (10 Lektionen, 3 Monate gültig) ---
    _c("7001", "Gruppenkurse 10er Abo", "10er-Abo", 3, 215, "gruppenkurse", lessons=10, note=KURS_NOTE),
    _c("7002", "Gruppenkurse 10er Abo Lehrl./Stud./AHV/IV", "10er-Abo", 3, 189, "gruppenkurse", lessons=10, note=KURS_NOTE),
    _c("7003", "Gruppenkurse 10er Abo Schüler bis 9.Klasse", "10er-Abo", 3, 169, "gruppenkurse", lessons=10, note=KURS_NOTE),
    # --- Nicht über Tarif 595 abrechenbar ---
    _c("8001", "MTT Physio-Kipfer", "Nicht über Tarif 595", 3, 0, None, note=MTT_NOTE),
    _c("9001", "Firmenanteil für die Bodyline-Abos 2025", "Nicht über Tarif 595", 12, 780, None, note=FIRMA_NOTE),
    _c("9002", "Firmenanteil für die Bodyline-Abos 2025", "Nicht über Tarif 595", 12, 780, None, note=FIRMA_NOTE),
]

_BY_NUMBER = {c.number: c for c in BODYLINE_CONTRACTS}


def contract_by_number(number: Optional[str]) -> Optional[BodylineContract]:
    return _BY_NUMBER.get((number or "").strip()) if number else None


def contract_tariff(kind: Optional[str], months: Optional[int], lessons: Optional[int],
                    start: Optional[date]) -> Optional[tuple[str, int]]:
    """Tarifziffer und Menge für ein Abo, das am `start` beginnt.

    1:1 wie contractTariff() in rechnung595 (bodylineContracts.ts).
    None = nicht über Tarif 595 abrechenbar.
    """
    if not kind or kind not in ARTEN:
        return None
    months = int(months or 0)
    from2027 = bool(start) and start >= TARIFF_2027_FROM
    yearly = months == 12
    if kind == "fitness":
        return ("1000", 1) if (from2027 and yearly) else ("1001", months)
    if kind == "kombi":
        if not from2027:
            return ("1002", months)
        return ("1015", 1) if yearly else ("1016", months)
    if kind == "gruppenkurse":
        if lessons:
            return ("1023" if from2027 else "3010", int(lessons))
        if not from2027:
            return ("3009", months)
        return ("1021", 1) if yearly else ("1022", months)
    return None


def ctype_tariff(ctype, start: Optional[date]) -> Optional[tuple[str, int]]:
    if not ctype:
        return None
    return contract_tariff(ctype.tarif595_art or None, ctype.duration_months, ctype.lektionen, start)


def ctype_note(ctype) -> str:
    """Hinweis zur Vertragsart (aus der Bodyline-Preisliste bzw. nach Art)."""
    if not ctype:
        return ""
    cat = contract_by_number(ctype.vertragsart_nr)
    if cat:
        return cat.note
    if ctype.tarif595_art == "kombi":
        return KOMBI_NOTE
    if ctype.tarif595_art == "gruppenkurse":
        return KURS_NOTE
    return ""


def mapping_examples(kind, months, lessons) -> dict:
    """Ergebnis für einen Abo-Beginn 2026 vs. 2027 (für Hinweise im Formular)."""
    out = {}
    for key, start in (("2026", date(2026, 6, 1)), ("2027", date(2027, 2, 1))):
        t = contract_tariff(kind, months, lessons, start)
        out[key] = {"code": t[0], "quantity": t[1], "label": tariff_label(t[0])} if t else None
    return out


# ─── AHV-Nummer (AHVN13) ────────────────────────────────────────────────

def normalize_ahv(raw: Optional[str]) -> str:
    return "".join(ch for ch in (raw or "") if ch not in ". -\t")


def format_ahv(raw: Optional[str]) -> str:
    d = "".join(ch for ch in normalize_ahv(raw) if ch.isdigit())[:13]
    parts = [d[0:3], d[3:7], d[7:11], d[11:13]]
    return ".".join(p for p in parts if p)


def _ean13_check(first12: str) -> int:
    s = sum(int(first12[i]) * (1 if i % 2 == 0 else 3) for i in range(12))
    return (10 - (s % 10)) % 10


def ahv_error(raw: Optional[str]) -> Optional[str]:
    """Konkrete Fehlermeldung oder None (gültig)."""
    cleaned = normalize_ahv(raw).strip()
    if not cleaned:
        return "Bitte AHV-Nummer eintragen (steht auf der Versichertenkarte)."
    if not cleaned.isdigit():
        return "Nur Ziffern und Punkte – bitte Buchstaben oder Sonderzeichen entfernen."
    if len(cleaned) != 13:
        return f"13 Ziffern erwartet, eingegeben sind {len(cleaned)}. Format: 756.XXXX.XXXX.XX"
    if not cleaned.startswith("756"):
        return f"AHV-Nummern beginnen immer mit 756 – eingegeben ist {cleaned[:3]}. Zahlendreher?"
    if _ean13_check(cleaned) != int(cleaned[12]):
        return "Prüfziffer stimmt nicht – bitte die Nummer auf einen Zahlendreher prüfen."
    return None


# ─── GLN ────────────────────────────────────────────────────────────────

def normalize_gln(raw: Optional[str]) -> str:
    return "".join(ch for ch in (raw or "") if ch not in " .-")


def gln_error(raw: Optional[str]) -> Optional[str]:
    g = normalize_gln(raw)
    if len(g) != 13 or not g.isdigit():
        return "GLN = 13 Ziffern."
    if _ean13_check(g) != int(g[12]):
        return "Prüfziffer der GLN stimmt nicht – bitte Nummer prüfen."
    return None


# ─── Krankenversicherer ─────────────────────────────────────────────────
# Namen: BAG-Verzeichnis der zugelassenen Krankenversicherer, Stand 1.1.2026.
# GLN + Adresse: Refdata Partner-refdatabase (Krankenversicherer), Stand 4.11.2026.
# Tarif 595 wird über die Zusatzversicherung (VVG) abgerechnet; wo Refdata die
# VVG-Gesellschaft separat führt, steht sie in vvgCompany (und deren GLN).
# Sonst ist die GLN der Kassen-Hauptgesellschaft hinterlegt; im Formular änderbar.
INSURERS: list[dict] = [
    {"name": 'Agrisano', "gln": '7601003000436', "company": 'Agrisano Krankenkasse AG', "street": 'Laurstrasse 10', "zip": '5200', "city": 'Brugg AG'},
    {"name": 'AMB Assurances (Groupe Mutuel)', "gln": '7601003005486', "vvgCompany": 'Groupe Mutuel Assurances GMA SA', "street": 'Rue des Cèdres 5', "zip": '1920', "city": 'Martigny'},
    {"name": 'Aquilana', "gln": '7601003000184', "company": 'Aquilana Versicherungen', "street": 'Bruggerstrasse 46', "zip": '5400', "city": 'Baden'},
    {"name": 'Assura', "gln": '7601007465897', "vvgCompany": 'Assura SA', "street": 'Avenue Charles-Ferdinand-Ramuz 70', "zip": '1009', "city": 'Pully'},
    {"name": 'Atupri', "gln": '7601003000290', "company": 'Atupri Gesundheitsversicherung AG', "street": 'Laupenstrasse 18', "zip": '3008', "city": 'Bern'},
    {"name": 'Avenir (Groupe Mutuel)', "gln": '7601003005486', "vvgCompany": 'Groupe Mutuel Assurances GMA SA', "street": 'Rue des Cèdres 5', "zip": '1920', "city": 'Martigny'},
    {"name": 'AXA', "gln": '7601003898064', "vvgCompany": 'AXA-Health Zusatzversicherung', "street": 'General-Guisan-Strasse 40', "zip": '8400', "city": 'Winterthur'},
    {"name": 'Birchmeier', "gln": '7601003000863', "company": 'Krankenkasse Birchmeier', "street": 'Hauptstrasse 22', "zip": '5444', "city": 'Künten'},
    {"name": 'CONCORDIA', "gln": '7601003001099', "company": 'CONCORDIA Schweiz. Kranken- und Unfallversicherung', "street": 'Bundesplatz 15', "zip": '6003', "city": 'Luzern'},
    {"name": 'CSS', "gln": '7601003001082', "company": 'CSS Kranken-Versicherung AG', "street": 'Tribschenstrasse 21', "zip": '6005', "city": 'Luzern'},
    {"name": 'curaulta', "gln": '7601003001839', "company": 'curaulta', "street": 'Palius 33c', "zip": '7144', "city": 'Vella'},
    {"name": 'EGK', "gln": '7601003000924', "company": 'EGK Grundversicherungen AG', "street": 'Birspark 1', "zip": '4242', "city": 'Laufen'},
    {"name": 'Einsiedler Krankenkasse', "gln": '7601003000566', "company": 'Einsiedler Krankenkasse', "street": 'Kronenstrasse 19', "zip": '8840', "city": 'Einsiedeln'},
    {"name": 'Galenos', "gln": '7601003000054', "company": 'Galenos AG', "street": 'Militärstrasse 36', "zip": '8021', "city": 'Zürich'},
    {"name": 'Glarner', "gln": '7601003000610', "company": 'Genossenschaft Glarner Krankenversicherung', "street": 'Abläsch 8', "zip": '8762', "city": 'Schwanden GL'},
    {"name": 'Groupe Mutuel', "gln": '7601003005486', "vvgCompany": 'Groupe Mutuel Assurances GMA SA', "street": 'Rue des Cèdres 5', "zip": '1920', "city": 'Martigny'},
    {"name": 'Helsana', "gln": '7601003002775', "company": 'Helsana Versicherungen AG', "street": 'Zürichstrasse 130', "zip": '8600', "city": 'Dübendorf'},
    {"name": 'Innova', "gln": '7601003366976', "vvgCompany": 'innova Versicherungen AG', "street": 'Bahnhofstrasse 4', "zip": '3073', "city": 'Gümligen'},
    {"name": 'KPT', "gln": '7601003000382', "company": 'KPT/CPT Krankenkasse AG', "street": 'Wankdorfallee 3', "zip": '3014', "city": 'Bern'},
    {"name": 'Luzerner Hinterland', "gln": '7601003002140', "company": 'Krankenkasse Luzerner Hinterland', "street": 'Luzernstrasse 19', "zip": '6144', "city": 'Zell LU'},
    {"name": 'Mutuel (Groupe Mutuel)', "gln": '7601003367270', "vvgCompany": 'Mutuel Assurances SA', "street": 'Rue des Cèdres 5', "zip": '1920', "city": 'Martigny'},
    {"name": 'ÖKK', "gln": '7601003000894', "company": 'ÖKK Kranken- und Unfallversicherungen AG', "street": 'Bahnhofstrasse 13', "zip": '7302', "city": 'Landquart'},
    {"name": 'Philos (Groupe Mutuel)', "gln": '7601003005486', "vvgCompany": 'Groupe Mutuel Assurances GMA SA', "street": 'Rue des Cèdres 5', "zip": '1920', "city": 'Martigny'},
    {"name": 'rhenusana', "gln": '7601003000788', "company": 'rhenusana', "street": 'Widnauerstrasse 6', "zip": '9435', "city": 'Heerbrugg'},
    {"name": 'sana24', "gln": '7601003010220', "company": 'sana24 AG', "street": 'Weltpoststrasse 19/21', "zip": '3000', "city": 'Bern 15'},
    {"name": 'Sanitas', "gln": '7601003002294', "company": 'Sanitas Grundversicherungen AG', "street": 'Jägergasse 3', "zip": '8021', "city": 'Zürich'},
    {"name": 'SLKK', "gln": '7601003002263', "company": 'Genossenschaft Krankenkasse SLKK', "street": 'Hofwiesenstrasse 370', "zip": '8050', "city": 'Zürich'},
    {"name": 'sodalis', "gln": '7601003001891', "company": 'sodalis gesundheitsgruppe', "street": 'Balfrinstrasse 15', "zip": '3930', "city": 'Visp'},
    {"name": 'Steffisburg', "gln": '7601003001686', "company": 'Genossenschaft Krankenkasse Steffisburg', "street": 'Unterdorfstrasse 37', "zip": '3612', "city": 'Steffisburg'},
    {"name": 'Sumiswalder', "gln": '7601003001693', "company": 'Sumiswalder Krankenkasse', "street": 'Spitalstrasse 47', "zip": '3454', "city": 'Sumiswald'},
    {"name": 'SWICA', "gln": '7601003002041', "company": 'SWICA Krankenversicherung AG', "street": 'Römerstrasse 37', "zip": '8401', "city": 'Winterthur'},
    {"name": 'Sympany', "gln": '7601003000207', "company": 'Vivao Sympany AG', "street": 'Peter Merian-Weg 4', "zip": '4002', "city": 'Basel'},
    {"name": "Vallée d'Entremont", "gln": '7601003001273', "company": "Caisse-maladie Vallée d'Entremont", "street": 'Place Centrale 5', "zip": '1937', "city": 'Orsières'},
    {"name": 'Visana', "gln": '7601003000023', "company": 'Visana AG', "street": 'Weltpoststrasse 19/21', "zip": '3000', "city": 'Bern 15'},
    {"name": 'Visperterminen', "gln": '7601003001907', "company": 'KKV Krankenkasse Visperterminen', "street": 'Wierastrasse', "zip": '3932', "city": 'Visperterminen'},
    {"name": 'vita surselva', "gln": '7601003000795', "company": 'vita surselva', "street": 'Bahnhofstrasse 33', "zip": '7130', "city": 'Ilanz'},
    {"name": 'Wädenswil', "gln": '7601003001921', "company": 'Krankenkasse Wädenswil', "street": 'Industriestrasse 15', "zip": '8820', "city": 'Wädenswil'},
]
INSURER_GLN = {i["name"]: i["gln"] for i in INSURERS}
INSURER_NAMES = [(i["name"], i["gln"]) for i in INSURERS]


def insurer_by_name(name: Optional[str]) -> Optional[dict]:
    return next((i for i in INSURERS if i["name"] == name), None) if name else None


# ─── Mitglied: Vollständigkeit für den Beleg ────────────────────────────

def member_checklist(member) -> list[dict]:
    """Angaben für den Tarif-595-Beleg. required=True: ohne sie erstellt
    Bodyline keinen Beleg; die übrigen braucht das XML 5.0 für die
    Einreichung bei der Kasse."""
    if member is None:
        return []
    ahv_err = ahv_error(member.ahv_nr) if member.ahv_nr else "fehlt"
    items = [
        {"key": "versicherten_nr", "label": "Versichertennummer", "ok": bool((member.versicherten_nr or "").strip()),
         "required": True, "hint": "Nummer auf der Versichertenkarte"},
        {"key": "krankenkasse", "label": "Krankenkasse", "ok": bool((member.krankenkasse or "").strip()),
         "required": True, "hint": "Zusatzversicherung (VVG)"},
        {"key": "geburtsdatum", "label": "Geburtsdatum", "ok": bool(member.geburtsdatum), "required": False, "hint": ""},
        {"key": "geschlecht", "label": "Geschlecht", "ok": bool(member.gender_t595), "required": False,
         "hint": "Anrede Herr/Frau oder Feld Geschlecht"},
        {"key": "plz_ort", "label": "PLZ / Ort", "ok": bool((member.plz or "").strip() and (member.ort or "").strip()),
         "required": False, "hint": ""},
        {"key": "ahv_nr", "label": "AHV-Nummer", "ok": ahv_err is None, "required": False,
         "hint": "" if ahv_err in (None, "fehlt") else ahv_err},
    ]
    return items


def member_status(member) -> str:
    """complete | partial (Beleg möglich, XML unvollständig) | missing (kein Beleg möglich)."""
    items = member_checklist(member)
    if not items:
        return "missing"
    if not all(i["ok"] for i in items if i["required"]):
        return "missing"
    return "complete" if all(i["ok"] for i in items) else "partial"


# ─── Beleg-Daten aus Vertrag + Mitglied (+ Rechnung) ────────────────────

def _add_months(d: date, months: int) -> date:
    month = d.month - 1 + months
    year = d.year + month // 12
    month = month % 12 + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def contract_period(contract, ctype) -> tuple[Optional[date], Optional[date]]:
    """Abo-Zeitraum für den Beleg. Bodyline speichert als Vertragsende
    Start + Laufzeit (z.B. 1.1.2027 → 1.1.2028); auf dem Beleg steht der
    letzte Abo-Tag (31.12.2027)."""
    start = contract.start_date
    end = contract.end_date
    months = ctype.duration_months if ctype else None
    if start and months and (end is None or end == _add_months(start, months)):
        end = _add_months(start, months) - timedelta(days=1)
    return start, end


def contract_invoices(db, contract_id: int):
    from app.models.invoice import Invoice
    return db.query(Invoice).filter(
        (Invoice.notes == f"Vertrag #{contract_id}")
        | (Invoice.notes.like(f"Vertrag #{contract_id} - Rate %"))
    ).order_by(Invoice.invoice_nr).all()


def _iso(d: Optional[date]) -> Optional[str]:
    return d.isoformat() if d else None


def build_payload(db, contract, member=None, ctype=None, invoices=None, ext_suffix: str = "") -> dict:
    """JSON für POST /receipts. Schlüssel ohne Wert werden weggelassen."""
    from app.models.member import Member
    from app.models.contract import ContractType
    member = member or db.query(Member).filter(Member.id == contract.member_id).first()
    ctype = ctype or db.query(ContractType).filter(ContractType.id == contract.contract_type_id).first()
    if invoices is None:
        invoices = [i for i in contract_invoices(db, contract.id) if i.status != "cancelled"]
    first_inv = invoices[0] if invoices else None

    start, end = contract_period(contract, ctype)
    tariff = ctype_tariff(ctype, start)
    if invoices:
        amount = round(sum(float(i.total or 0) for i in invoices), 2)
    else:
        amount = contract.preis_effektiv if contract.preis is not None else (round(float(ctype.price or 0), 2) if ctype else 0.0)
    ext = (first_inv.invoice_nr if first_inv else f"V-{contract.id}") + ext_suffix
    street = " ".join(p for p in [(member.strasse or "").strip(), (member.hausnr or "").strip()] if p) if member else ""
    name = " ".join(p for p in [(member.vorname or "").strip(), (member.nachname or "").strip()] if p) if member else ""
    gln = normalize_gln(member.krankenkasse_gln) if member and member.krankenkasse_gln else ""
    payload = {
        "externalRef": ext,
        "customerName": name,
        "customerBirthdate": _iso(member.geburtsdatum) if member else None,
        "customerGender": member.gender_t595 if member else None,
        "customerStreet": street or None,
        "customerZip": (member.plz or "").strip() or None if member else None,
        "customerCity": (member.ort or "").strip() or None if member else None,
        "customerAhv": normalize_ahv(member.ahv_nr) or None if member else None,
        "customerInsuranceNo": (member.versicherten_nr or "").strip() if member else "",
        "insurerName": (member.krankenkasse or "").strip() if member else "",
        "insurerGln": gln or None,
        "amount": f"{amount:.2f}",
        "tariffCode": tariff[0] if tariff else None,
        "quantity": tariff[1] if tariff else None,
        "invoiceDate": _iso(first_inv.date if first_inv else date.today()),
        "validFrom": _iso(start),
        "validTo": _iso(end),
        "currency": "CHF",
    }
    return {k: v for k, v in payload.items() if v not in (None, "")}


def payload_problems(payload: dict) -> dict:
    """Feldprüfung vor dem Erstellen (wie die bodySchema-Prüfung in rechnung595).
    Liefert {feld: meldung}; leer = alle Felder in Ordnung."""
    p: dict = {}
    if not payload.get("customerName"):
        p["customerName"] = "Name des Mitglieds fehlt"
    ins = payload.get("customerInsuranceNo", "")
    if not ins:
        p["customerInsuranceNo"] = "Versichertennummer fehlt"
    elif len(ins) > 35:
        p["customerInsuranceNo"] = "Versichertennummer: höchstens 35 Zeichen"
    if not payload.get("insurerName"):
        p["insurerName"] = "Krankenkasse fehlt"
    elif len(payload["insurerName"]) > 80:
        p["insurerName"] = "Name der Krankenkasse: höchstens 80 Zeichen"
    try:
        if float(payload.get("amount") or 0) <= 0:
            p["amount"] = "Betrag muss grösser als 0 sein"
    except ValueError:
        p["amount"] = "Betrag ungültig"
    code = payload.get("tariffCode")
    if not code:
        p["tariffCode"] = "Vertragsart ist keiner Tarifziffer zugeordnet"
    else:
        sdate = payload.get("validFrom") or payload.get("invoiceDate") or date.today().isoformat()
        if not tariff_valid_on(code, date.fromisoformat(sdate)):
            p["tariffCode"] = f"Tarifziffer {code} gilt am Abo-Beginn {sdate} nicht"
    q = payload.get("quantity")
    if q is not None and not (1 <= int(q) <= 1000):
        p["quantity"] = "Menge: ganze Zahl von 1 bis 1000 (Laufzeit der Vertragsart prüfen)"
    vt, vf = payload.get("validTo"), payload.get("validFrom")
    inv = payload.get("invoiceDate") or date.today().isoformat()
    if vt and inv >= vt:
        p["invoiceDate"] = "Rechnungsdatum muss vor dem Abo-Ende liegen"
    if vf and vt and vf > vt:
        p["validTo"] = "Abo-Ende liegt vor dem Abo-Beginn"
    if payload.get("customerAhv") and ahv_error(payload["customerAhv"]):
        p["customerAhv"] = ahv_error(payload["customerAhv"])
    if payload.get("insurerGln") and gln_error(payload["insurerGln"]):
        p["insurerGln"] = "GLN der Krankenkasse: " + gln_error(payload["insurerGln"])
    if len(payload.get("customerStreet", "")) > 60:
        p["customerStreet"] = "Strasse: höchstens 60 Zeichen"
    if len(payload.get("customerZip", "")) > 9:
        p["customerZip"] = "PLZ: höchstens 9 Zeichen"
    if len(payload.get("customerCity", "")) > 35:
        p["customerCity"] = "Ort: höchstens 35 Zeichen"
    return p


FIELD_LABELS = {
    "customerName": "Name", "customerBirthdate": "Geburtsdatum", "customerGender": "Geschlecht",
    "customerStreet": "Strasse", "customerZip": "PLZ", "customerCity": "Ort", "customerAhv": "AHV-Nummer",
    "customerInsuranceNo": "Versichertennummer", "insurerName": "Krankenkasse", "insurerGln": "GLN Krankenkasse",
    "amount": "Betrag", "tariffCode": "Tarifziffer", "quantity": "Menge", "invoiceDate": "Rechnungsdatum",
    "validFrom": "Abo-Beginn", "validTo": "Abo-Ende", "externalRef": "Referenz",
}


# ─── Betrieb (Rechnungssteller) ─────────────────────────────────────────

# Provisorische GLN, nur für den Prüfmodus solange die echte GLN fehlt
GLN_PLACEHOLDER = "7601999999998"
ZSR_PLACEHOLDER = "Z999999"


def issuer() -> dict:
    """Angaben des Betriebs für den Beleg (aus app/config.py bzw. .env)."""
    from app import config
    street = " ".join(p for p in (config.FIRMA_STRASSE, config.FIRMA_HAUSNR) if p)
    return {
        "name": config.FIRMA_NAME, "street": street, "zip": config.FIRMA_PLZ, "city": config.FIRMA_ORT,
        "country": config.FIRMA_LAND or "CH", "zsr": config.FIRMA_ZSR, "gln": config.FIRMA_GLN,
        "phone": config.FIRMA_TELEFON or None, "email": config.FIRMA_EMAIL or None,
        "iban": config.FIRMA_IBAN or None, "canton": config.FIRMA_KANTON or None,
    }


def missing_company_ids(company: dict) -> list[str]:
    """ZSR und GLN des Betriebs sind für jeden Beleg Pflicht (Wegleitung 3.1)."""
    missing = []
    if not (company.get("zsr") or "").strip():
        missing.append("ZSR-Nummer")
    if not (company.get("gln") or "").strip():
        missing.append("GLN")
    return missing


def missing_company_ids_message(missing: list[str]) -> str:
    env = " und ".join({"ZSR-Nummer": "FIRMA_ZSR", "GLN": "FIRMA_GLN"}[m] for m in missing)
    return (f"Für den Betrieb ist noch keine {' und keine '.join(missing)} hinterlegt. Belege lassen sich "
            f"erst erstellen, wenn beide Nummern eingetragen sind (.env: {env}).")


def company_hints(company: dict) -> list[str]:
    """Hinweise zu Betriebsangaben, die fürs XML 5.0 fehlen (IBAN, Kanton)."""
    hints = []
    if not company.get("iban"):
        hints.append("IBAN des Betriebs fehlt (FIRMA_IBAN) – ohne sie entsteht kein XML 5.0 und kein Barcodeblatt.")
    if not company.get("canton"):
        hints.append("Kanton des Betriebs fehlt (FIRMA_KANTON).")
    gln = company.get("gln")
    if gln and gln_error(gln):
        hints.append("GLN des Betriebs: " + gln_error(gln))
    return hints


def doc_input(payload: dict, company: dict, doc_id: str, invoice_no: Optional[int],
              created_at: float) -> dict:
    """Beleg-Eingabe für XML/PDF (Format wie Tarif595Input in rechnung595)."""
    from app.services.tarif595_docs import invoice_guid
    return {
        "company": dict(company),
        "document": {
            "id": doc_id,
            "guid": invoice_guid(doc_id),
            "createdAt": created_at,
            "customerName": payload.get("customerName", ""),
            "customerBirthdate": payload.get("customerBirthdate"),
            "customerInsuranceNo": payload.get("customerInsuranceNo"),
            "customerGender": payload.get("customerGender"),
            "customerStreet": payload.get("customerStreet"),
            "customerZip": payload.get("customerZip"),
            "customerCity": payload.get("customerCity"),
            "customerAhv": payload.get("customerAhv"),
            "insurerGln": payload.get("insurerGln"),
            "insurerName": payload.get("insurerName"),
            "invoiceNo": invoice_no,
            "amount": round(float(payload.get("amount") or 0), 2),
            "currency": "CHF",
            "invoiceDate": payload.get("invoiceDate") or date.today().isoformat(),
            "validFrom": payload.get("validFrom"),
            "validTo": payload.get("validTo"),
            "serviceType": payload.get("tariffCode"),
            "quantity": int(payload.get("quantity") or 1),
        },
    }


def next_invoice_no(db) -> int:
    """Nächste fortlaufende Tarif-595-Rechnungsnummer (Wegleitung 3.16).
    Stornierte Belege behalten ihre Nummer, Nummern werden nie wiederverwendet."""
    from sqlalchemy import func
    from app.models.tarif595 import Tarif595Beleg
    return (db.query(func.max(Tarif595Beleg.invoice_no)).scalar() or 0) + 1


def tile_context(db, contract, result: Optional[dict] = None) -> dict:
    """Alles, was die Kachel "Krankenkasse · Tarif 595" anzeigt."""
    from app.config import TARIF595_AUTO
    from app.models.member import Member
    from app.models.contract import ContractType
    from app.models.tarif595 import Tarif595Beleg

    member = db.query(Member).filter(Member.id == contract.member_id).first()
    ctype = db.query(ContractType).filter(ContractType.id == contract.contract_type_id).first()
    start, end = contract_period(contract, ctype)
    tariff = ctype_tariff(ctype, start)
    cat = contract_by_number(ctype.vertragsart_nr) if ctype else None
    belege = db.query(Tarif595Beleg).filter(Tarif595Beleg.contract_id == contract.id) \
        .order_by(Tarif595Beleg.id.desc()).all()
    active = next((b for b in belege if b.status == "confirmed"), None)
    n_cancelled = sum(1 for b in belege if b.status == "cancelled")
    payload = build_payload(db, contract, member, ctype, ext_suffix=f"-K{n_cancelled}" if n_cancelled else "")
    company = issuer()
    missing = missing_company_ids(company)
    return {
        "ids_ok": not missing,
        "missing_ids": missing,
        "missing_ids_message": missing_company_ids_message(missing) if missing else "",
        "company_hints": company_hints(company),
        "auto": TARIF595_AUTO,
        "billable": tariff is not None,
        "art": ARTEN.get(ctype.tarif595_art or "") if ctype else None,
        "code": tariff[0] if tariff else None,
        "quantity": tariff[1] if tariff else None,
        "label": tariff_label(tariff[0]) if tariff else "",
        "note": ctype_note(ctype),
        "ehepaar": bool(cat and cat.group == "Ehepaar"),
        "catalog_kind_none": bool(cat and cat.kind is None),
        "checklist": member_checklist(member),
        "member_status": member_status(member),
        "member": member,
        "start": start,
        "end": end,
        "payload": payload,
        "problems": payload_problems(payload) if tariff else {},
        "belege": belege,
        "active": active,
        "result": result,
        "field_labels": FIELD_LABELS,
    }


# ─── Abläufe (Prüfen, Erstellen, Stornieren) ────────────────────────────

def _parse_iso(v) -> Optional[date]:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def check_contract(db, contract) -> dict:
    """Prüfmodus (wie POST /receipts?dryRun=1 bei rechnung595): prüft Felder und
    XML 5.0 vollständig, speichert nichts, vergibt keine Nummer – auch solange
    ZSR oder GLN des Betriebs fehlen (dann mit Platzhaltern)."""
    import time
    from app.models.tarif595 import Tarif595Beleg
    from app.services.tarif595_docs import generate_xml, Tarif595DataError
    ctx = tile_context(db, contract)
    if not ctx["billable"]:
        return {"kind": "error", "action": "check",
                "message": "Diese Vertragsart ist nicht über Tarif 595 abrechenbar."}
    if ctx["problems"]:
        return {"kind": "error", "action": "check", "message": "Validierung fehlgeschlagen.",
                "fields": ctx["problems"]}
    company = issuer()
    missing = ctx["missing_ids"]
    test_company = dict(company, zsr=company.get("zsr") or ZSR_PLACEHOLDER,
                        gln=company.get("gln") or GLN_PLACEHOLDER)
    xml_error = None
    try:
        generate_xml(doc_input(ctx["payload"], test_company, "pruefmodus", None, time.time()))
    except Tarif595DataError as e:
        xml_error = str(e)
    existing = db.query(Tarif595Beleg).filter(Tarif595Beleg.external_ref == ctx["payload"].get("externalRef"),
                                             Tarif595Beleg.status == "confirmed").first()
    data_ok = not xml_error
    if not data_ok:
        message = "Daten unvollständig: mit diesen Angaben entsteht kein gültiges XML 5.0."
    elif missing:
        message = "Daten in Ordnung. Der Beleg kann erstellt werden, sobald ZSR und GLN des Betriebs hinterlegt sind."
    elif existing:
        message = "Daten in Ordnung. Zu dieser Referenz besteht bereits ein Beleg."
    else:
        message = "Daten in Ordnung. «Beleg erstellen» erstellt den Beleg."
    return {
        "kind": "success" if data_ok and not missing else "warning",
        "action": "check",
        "ok": data_ok and not missing,
        "data_ok": data_ok,
        "message": message,
        "xml_error": xml_error,
        "company_message": missing_company_ids_message(missing) if missing else None,
        "duplicate": {"invoiceNo": existing.invoice_no} if existing else None,
    }


def create_for_contract(db, contract, invoice_id: Optional[int] = None, auto: bool = False):
    """Beleg erstellen und bestätigen: fortlaufende Nummer, eingefrorene Daten,
    XML 5.0 (falls alle Pflichtangaben da sind, sonst xml_error).
    Rückgabe (beleg, result-dict). Im Automatik-Modus werden Fehler als
    Eintrag mit status="error" gespeichert."""
    import time
    import uuid
    from sqlalchemy.exc import IntegrityError
    from app.models.tarif595 import Tarif595Beleg
    from app.services.tarif595_docs import generate_xml, Tarif595DataError

    ctx = tile_context(db, contract)
    if ctx["active"]:
        return ctx["active"], {"kind": "info", "message": f"Es besteht bereits Beleg Nr. {ctx['active'].invoice_no}. "
                                                          "Für eine Korrektur zuerst stornieren."}
    if not ctx["billable"]:
        return None, {"kind": "error", "message": "Diese Vertragsart ist nicht über Tarif 595 abrechenbar."}
    payload = ctx["payload"]
    if not invoice_id:
        invs = [i for i in contract_invoices(db, contract.id) if i.status != "cancelled"]
        invoice_id = invs[0].id if invs else None

    def _error(msg, fields=None):
        if auto:
            db.add(Tarif595Beleg(
                member_id=contract.member_id, contract_id=contract.id, invoice_id=invoice_id,
                external_ref=payload.get("externalRef"), tariff_code=payload.get("tariffCode"),
                quantity=payload.get("quantity"), amount=float(payload.get("amount") or 0),
                valid_from=_parse_iso(payload.get("validFrom")), valid_to=_parse_iso(payload.get("validTo")),
                status="error", xml_ok=False, xml_error="Automatik: " + msg))
            db.commit()
        return None, {"kind": "error", "message": msg, "fields": fields or {}}

    if ctx["problems"]:
        return _error("Daten unvollständig: " + "; ".join(ctx["problems"].values()), ctx["problems"])
    company = issuer()
    if ctx["missing_ids"]:
        return _error(missing_company_ids_message(ctx["missing_ids"]))

    # Idempotenz: gleiche Referenz bereits bestätigt → bestehenden Beleg liefern
    existing = db.query(Tarif595Beleg).filter(Tarif595Beleg.external_ref == payload.get("externalRef"),
                                             Tarif595Beleg.status == "confirmed").first()
    if existing:
        return existing, {"kind": "info", "message": f"Zu dieser Referenz besteht bereits Beleg Nr. {existing.invoice_no}."}

    for attempt in range(3):
        created = datetime_now()
        doc_id = f"bodyline-{uuid.uuid4().hex}"
        invoice_no = next_invoice_no(db)
        inp = doc_input(payload, company, doc_id, invoice_no, created.timestamp())
        xml, xml_error = None, None
        try:
            xml = generate_xml(inp)
        except Tarif595DataError as e:
            xml_error = str(e)
        beleg = Tarif595Beleg(
            member_id=contract.member_id, contract_id=contract.id, invoice_id=invoice_id,
            invoice_no=invoice_no, guid=inp["document"]["guid"], external_ref=payload.get("externalRef"),
            tariff_code=payload.get("tariffCode"), quantity=int(payload.get("quantity") or 1),
            amount=inp["document"]["amount"], invoice_date=_parse_iso(inp["document"]["invoiceDate"]),
            valid_from=_parse_iso(payload.get("validFrom")), valid_to=_parse_iso(payload.get("validTo")),
            status="confirmed", xml_ok=xml is not None, xml_error=xml_error,
            data=inp, xml=xml, created_at=created,
        )
        db.add(beleg)
        try:
            db.commit()
            break
        except IntegrityError:
            db.rollback()  # Nummer gleichzeitig vergeben → neu versuchen
    else:
        return _error("Rechnungsnummer konnte nicht vergeben werden. Bitte erneut versuchen.")

    msg = f"Beleg Nr. {beleg.invoice_no} erstellt."
    if beleg.xml_error:
        msg += " Das XML 5.0 ist unvollständig: " + beleg.xml_error
    return beleg, {"kind": "warning" if beleg.xml_error else "success", "message": msg}


def datetime_now():
    from datetime import datetime
    return datetime.now().replace(microsecond=0)


def cancel_beleg(db, beleg) -> dict:
    """Storno (Wegleitung Kap. 6): Beleg bleibt mit seiner Nummer erhalten, darf
    aber nicht mehr eingereicht werden. Fehler-Einträge werden entfernt."""
    if beleg.status == "cancelled":
        return {"kind": "info", "message": "Der Beleg ist bereits storniert."}
    if beleg.status == "error":
        db.delete(beleg)
        db.commit()
        return {"kind": "success", "message": "Fehlereintrag erledigt."}
    beleg.status = "cancelled"
    beleg.cancelled_at = datetime_now()
    db.commit()
    return {"kind": "success", "message": f"Beleg Nr. {beleg.invoice_no} storniert. "
                                          "Für eine Korrektur kann ein neuer Beleg erstellt werden."}


def auto_create_after_sale(contract_id: int) -> None:
    """TARIF595_AUTO: nach erfolgreichem Abo-Verkauf. Wirft nie eine Ausnahme."""
    from app.config import TARIF595_AUTO
    if not TARIF595_AUTO:
        return
    from app.database import SessionLocal
    from app.models.contract import MemberContract
    db = SessionLocal()
    try:
        contract = db.query(MemberContract).filter(MemberContract.id == contract_id).first()
        if not contract:
            return
        ctx = tile_context(db, contract)
        if not ctx["billable"] or ctx["active"] or ctx["member_status"] != "complete":
            return  # nicht abrechenbar oder Daten unvollständig: manuell ergänzen
        create_for_contract(db, contract, auto=True)
    except Exception as e:  # noqa: BLE001 – der Verkauf darf nie scheitern
        try:
            db.rollback()
            from app.models.tarif595 import Tarif595Beleg
            c = db.query(MemberContract).filter(MemberContract.id == contract_id).first()
            if c:
                db.add(Tarif595Beleg(member_id=c.member_id, contract_id=c.id, status="error", xml_ok=False,
                                     xml_error=f"Automatik: unerwarteter Fehler ({type(e).__name__})"))
                db.commit()
        except Exception:
            pass
        print(f"Tarif 595 Automatik: Fehler bei Vertrag #{contract_id}: {type(e).__name__}: {e}")
    finally:
        db.close()
