"""
Tarif 595 – Belegdokumente: XML 5.0, Rückforderungsbeleg-PDF, Barcodeblatt
==========================================================================
Python-Port der Belegerzeugung von rechnung595.ch (src/lib/tarif595.ts und
src/lib/pdf.ts): gleiche Felder, gleiche Reihenfolge, gleiches Layout
(Koordinaten 1:1 übernommen, A4, Helvetica).

Eingabe überall: inp = {"company": {...}, "document": {...}}
  company:  name, street, zip, city, country, zsr, gln, phone, email, iban, canton
  document: id, guid, createdAt (Unix-Sekunden), customerName, customerBirthdate,
            customerInsuranceNo, customerGender, customerStreet, customerZip,
            customerCity, customerAhv, insurerGln, insurerName, invoiceNo, amount,
            currency, invoiceDate, validFrom, validTo, serviceType, quantity
Daten als ISO-Text (JJJJ-MM-TT) – so stehen sie auch auf dem Beleg.

Abweichung zu rechnung595: Zeitstempel (Identifikation, request_timestamp) ist
der Erstellungszeitpunkt des Belegs statt "jetzt beim Herunterladen", damit
PDF, XML und Barcodeblatt eines Belegs immer dieselbe Identifikation tragen.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import zlib
from datetime import datetime
from typing import Optional

from lxml import etree

from app.services.tarif595 import insurer_by_name, tariff_label, TARIFF_CODES, tariff_valid_on

NS = "http://www.forum-datenaustausch.ch/invoice"
# Pseudo-GLN für unbekannte Parteien (20999…-Bereich wie in den Forum-Beispielen)
UNKNOWN_GLN = "2099999999999"
FALLBACK_LABEL = "Angebote die keiner Tarifziffer entsprechen"
GENERATOR = {"name": "Bodyline ERP", "copyright": "Bodyline / rechnung595.ch", "version": "100"}


class Tarif595DataError(Exception):
    """Fehlende Pflichtangabe für ein schema-valides XML 5.0."""


def _required(value, label: str):
    if value is None or value == "":
        raise Tarif595DataError(f"{label} fehlt — Pflichtangabe für das XML 5.0 (generalInvoice).")
    return value


def invoice_guid(doc_id: str) -> str:
    """Stabile GUID (32 hex) je Beleg – verbindet XML <request guid> und den 2D-Code."""
    return hashlib.sha256(doc_id.encode("utf-8")).hexdigest()[:32]


def split_name(full: str) -> tuple[str, str]:
    """(Vorname(n), Nachname) – das letzte Wort gilt als Nachname."""
    parts = (full or "").strip().split()
    if len(parts) <= 1:
        return "", (parts[0] if parts else "")
    return " ".join(parts[:-1]), parts[-1]


def _iso_date(d: str) -> str:
    m = re.match(r"^(\d{2})\.(\d{2})\.(\d{4})$", (d or "").strip())
    return f"{m[3]}-{m[2]}-{m[1]}" if m else (d or "").strip()


def _clip(s: Optional[str], n: int) -> str:
    return (s or "")[:n]


def _position(code: Optional[str]) -> tuple[str, str]:
    if code and code in TARIFF_CODES:
        return code, tariff_label(code)
    return "9999", FALLBACK_LABEL


def _now(d: dict) -> datetime:
    ts = d.get("createdAt")
    return datetime.fromtimestamp(ts) if ts else datetime.now()


# ─── XML 5.0 (generalInvoiceRequest) ────────────────────────────────────

def _el(parent, tag, attrs: Optional[dict] = None, text: Optional[str] = None):
    e = etree.SubElement(parent, f"{{{NS}}}{tag}")
    for k, v in (attrs or {}).items():
        e.set(k, v)
    if text is not None:
        e.text = text
    return e


def _write_company(parent, c: dict) -> None:
    company = _el(parent, "company")
    _el(company, "companyname", text=_clip(c["name"], 35))
    postal = _el(company, "postal")
    if c.get("street"):
        _el(postal, "street", text=_clip(c["street"], 35))
    _el(postal, "zip", text=_clip(c["zip"], 9))
    _el(postal, "city", text=_clip(c["city"], 35))
    if c.get("phone"):
        _el(_el(company, "telecom"), "phone", text=_clip(c["phone"], 25))
    if c.get("email"):
        _el(_el(company, "online"), "email", text=c["email"])


def _write_person(parent, p: dict) -> None:
    person = _el(parent, "person", {"salutation": p["salutation"]} if p.get("salutation") else None)
    _el(person, "familyname", text=_clip(p["family"], 35))
    # givenname ist Pflicht (stringType1_35) — bei Einzelnamen Platzhalter "-"
    _el(person, "givenname", text=_clip(p["given"] or "-", 35))
    postal = _el(person, "postal")
    if p.get("street"):
        _el(postal, "street", text=_clip(p["street"], 35))
    _el(postal, "zip", text=_clip(p["zip"], 9))
    _el(postal, "city", text=_clip(p["city"], 35))


def generate_xml(inp: dict) -> str:
    """Schema-valides generalInvoiceRequest 5.0 (generalInvoiceRequest_500.xsd).
    Wirft Tarif595DataError mit der ersten fehlenden Pflichtangabe."""
    company, d = inp["company"], inp["document"]
    code, description = _position(d.get("serviceType"))
    now = _now(d)
    amount = f"{float(d['amount']):.2f}"
    guid = d.get("guid") or invoice_guid(d["id"])
    given, family = split_name(d["customerName"])

    _required((company.get("zsr") or "").strip(), "ZSR-Nummer des Betriebs")
    _required((company.get("gln") or "").strip(), "GLN des Betriebs")
    iban = re.sub(r"\s", "", _required(company.get("iban"), "IBAN des Betriebs")).upper()
    canton = _required(company.get("canton"), "Kanton des Betriebs")
    birthdate = _iso_date(_required(d.get("customerBirthdate"), "Geburtsdatum des Kunden"))
    ahv = re.sub(r"[.\s-]", "", _required(d.get("customerAhv"), "AHV-Nummer des Kunden"))
    cust_zip = _required(d.get("customerZip"), "PLZ des Kunden")
    cust_city = _required(d.get("customerCity"), "Ort des Kunden")
    gender = d.get("customerGender")
    if gender not in ("male", "female"):
        _required(None, "Geschlecht des Kunden")
    salutation = "Frau" if gender == "female" else "Herr"
    insured_id = _clip(_required((d.get("customerInsuranceNo") or "").strip(), "Versichertennummer des Kunden"), 35)

    invoice_date = _iso_date(d.get("invoiceDate") or d.get("validFrom") or now.date().isoformat())
    date_begin = _iso_date(d.get("validFrom") or invoice_date)
    date_end = _iso_date(d.get("validTo") or invoice_date)

    # Die Ziffer muss am Leistungsdatum (Abo-Beginn) gelten
    if code in TARIFF_CODES and not tariff_valid_on(code, datetime.fromisoformat(date_begin).date()):
        _, frm, until = TARIFF_CODES[code]
        raise Tarif595DataError(
            f"Tarifziffer {code} gilt am Abo-Beginn {date_begin} nicht"
            + (f" (nur bis {until.isoformat()})." if until else f" (erst ab {frm.isoformat()}).")
        )

    kunde = {"salutation": salutation, "family": family, "given": given,
             "street": d.get("customerStreet"), "zip": cust_zip, "city": cust_city}

    root = etree.Element(f"{{{NS}}}request", nsmap={None: NS})
    for k, v in (("language", "de"), ("modus", "production"), ("guid", guid), ("validation_status", "0")):
        root.set(k, v)

    processing = _el(root, "processing")
    _el(processing, "transport", {"from": company["gln"], "to": d.get("insurerGln") or UNKNOWN_GLN})

    payload = _el(root, "payload", {"request_type": "invoice", "request_subtype": "normal"})
    _el(payload, "invoice", {
        "request_timestamp": str(int(now.timestamp())),
        "request_date": f"{invoice_date}T00:00:00",
        "request_id": str(d["invoiceNo"]) if d.get("invoiceNo") else _clip(d["id"], 35),
    })

    body = _el(payload, "body", {"role_title": "Gesundheitsförderung / Prävention", "role": "other",
                                 "place": "company"})
    _el(_el(body, "prolog"), "generator", GENERATOR)

    tg = _el(body, "tiers_garant")
    billers = _el(tg, "billers")
    _write_company(_el(billers, "biller_gln", {"gln": company["gln"]}), company)
    _write_company(_el(billers, "biller_zsr", {"zsr": company["zsr"]}), company)

    # Debitor = Rechnungsempfänger (der Kunde; ohne eigene GLN → Pseudo-GLN)
    _write_person(_el(tg, "debitor", {"gln": UNKNOWN_GLN}), kunde)

    providers = _el(tg, "providers")
    _write_company(_el(providers, "provider_gln", {"gln": company["gln"], "gln_location": company["gln"]}), company)
    _write_company(_el(providers, "provider_zsr", {"zsr": company["zsr"]}), company)

    # Versicherer nur mit verifizierter GLN + Adresse aus der Kassenliste
    ins = insurer_by_name(d.get("insurerName"))
    if ins and ins.get("gln") and ins["gln"] == d.get("insurerGln") and ins.get("zip") and ins.get("city"):
        _write_company(_el(tg, "insurance", {"gln": ins["gln"]}), {
            "name": ins.get("vvgCompany") or ins.get("company") or ins["name"],
            "street": ins.get("street") or "", "zip": ins["zip"], "city": ins["city"],
        })

    _write_person(_el(tg, "patient", {"gender": gender, "sex": gender, "birthdate": birthdate, "ssn": ahv}), kunde)
    _write_person(_el(tg, "guarantor"), kunde)
    _el(tg, "partners")

    # Prävention (VVG): keine MWST auf der Rückforderung
    balance = _el(tg, "balance", {"currency": "CHF", "amount": amount, "amount_due": amount})
    vat = _el(balance, "vat", {"vat": "0.00"})
    _el(vat, "vat_rate", {"vat_rate": "0", "amount": amount, "vat": "0.00"})

    # Zahlteil (QR-Rechnung ohne Referenz — IBAN des Betriebs)
    esr = _el(body, "esrQRRed", {"iban": iban})
    _write_company(_el(esr, "creditor"), company)

    _el(body, "law", {"type": "VVG", "insured_id": insured_id})
    _el(body, "treatment", {"date_begin": date_begin, "date_end": date_end, "canton": canton,
                            "reason": "prevention"})

    qty = max(1, round(float(d.get("quantity") or 1)))
    unit = f"{float(amount) / qty:.2f}"
    services = _el(body, "services")
    _el(services, "service", {
        "record_id": "1", "tariff_type": "595", "code": code, "name": _clip(description, 350),
        "quantity": str(qty),
        # Wegleitung 4.1: Zeilendatum = Abo-Beginn, kein Von-bis
        "date_begin": f"{date_begin}T00:00:00",
        "provider_id": company["gln"], "responsible_id": company["gln"],
        "unit": unit, "unit_factor": "1", "amount": amount,
    })

    etree.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + etree.tostring(root, encoding="unicode")


def validate_xml(xml: str, xsd_path: str) -> Optional[str]:
    """XSD-Prüfung (für Tests/Diagnose). None = gültig, sonst erste Fehlermeldung."""
    schema = etree.XMLSchema(etree.parse(xsd_path))
    doc = etree.fromstring(xml.encode("utf-8"))
    if schema.validate(doc):
        return None
    return str(schema.error_log.last_error)


def receipt_qr_payload(inp: dict) -> str:
    """2D-Code auf dem Beleg (nicht Teil von XML 5.0): GUID + Aussteller-GLN + Kerndaten."""
    company, d = inp["company"], inp["document"]
    code, _ = _position(d.get("serviceType"))
    amount = round(float(d["amount"]), 2)
    return json.dumps({
        "typ": "tarif595-rueckforderungsbeleg",
        "guid": d.get("guid") or invoice_guid(d["id"]),
        "portalGln": None,
        "issuerGln": company.get("gln"),
        "zsr": company.get("zsr"),
        "tariff": "595",
        "code": code,
        "amount": int(amount) if amount == int(amount) else amount,
        "currency": d.get("currency") or "CHF",
        "date": d.get("invoiceDate") or d.get("validFrom") or None,
    }, ensure_ascii=False, separators=(",", ":"))


# ─── QR-Codes (inkl. Structured Append, ISO/IEC 18004) ───────────────────

def _qr_matrix(data: bytes, sa: Optional[tuple[int, int, int]] = None) -> list[list[bool]]:
    """QR-Matrix (Fehlerkorrektur M, Byte-Modus). sa = (index, total, parity):
    Structured-Append-Header (Modus 0011, 4 Bit Position, 4 Bit Anzahl-1,
    8 Bit Parität) vor den Daten – wie der gepatchte Encoder von rechnung595."""
    from qrcode import QRCode, util, base, constants
    ec = constants.ERROR_CORRECT_M
    sa_bits = 20 if sa else 0
    version = None
    for v in range(1, 41):
        need = sa_bits + 4 + util.mode_sizes_for_version(v)[util.MODE_8BIT_BYTE] + 8 * len(data)
        if need <= util.BIT_LIMIT_TABLE[ec][v]:
            version = v
            break
    if version is None:
        raise Tarif595DataError("Daten zu gross für einen QR-Code.")
    buf = util.BitBuffer()
    if sa:
        buf.put(0b0011, 4)
        buf.put(sa[0], 4)
        buf.put(sa[1] - 1, 4)
        buf.put(sa[2], 8)
    buf.put(util.MODE_8BIT_BYTE, 4)
    buf.put(len(data), util.mode_sizes_for_version(version)[util.MODE_8BIT_BYTE])
    for b in data:
        buf.put(b, 8)
    rs_blocks = base.rs_blocks(version, ec)
    bit_limit = sum(block.data_count * 8 for block in rs_blocks)
    for _ in range(min(bit_limit - len(buf), 4)):
        buf.put_bit(False)
    if len(buf) % 8:
        for _ in range(8 - len(buf) % 8):
            buf.put_bit(False)
    for i in range((bit_limit - len(buf)) // 8):
        buf.put(util.PAD0 if i % 2 == 0 else util.PAD1, 8)
    qr = QRCode(version=version, error_correction=ec, border=0)
    qr.data_cache = util.create_bytes(buf, rs_blocks)
    qr.makeImpl(False, qr.best_mask_pattern())
    return [[bool(c) for c in row] for row in qr.modules]


def _qr_simple(text: str) -> list[list[bool]]:
    import qrcode
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=0)
    qr.add_data(text.encode("utf-8"))
    qr.make(fit=True)
    return [[bool(c) for c in row] for row in qr.modules]


# ─── PDF (reportlab, Koordinaten wie pdf.ts) ────────────────────────────

W, H = 595.28, 841.89  # A4
M = 40
FS = 7.5
RH = 10
BLACK = (0.1, 0.1, 0.1)
GRAY = (0.45, 0.45, 0.45)
COL_SECTION = M + 4
COL_LABEL = M + 72
COL_VALUE = M + 150
COL_VALUE2 = M + 230
COL_RLABEL = M + 330
COL_RVALUE = M + 425
RELEASE_TEXT = "Release 5.0/General/de"


def _safe(s) -> str:
    s = str(s or "")
    s = re.sub("[’‘]", "'", s)
    s = re.sub("[“”]", '"', s)
    s = re.sub("[–—]", "-", s)
    return re.sub(r"[^ -ÿ]", "?", s)


def _fmt_dt(d: datetime) -> str:
    return d.strftime("%d.%m.%Y %H:%M:%S")


class _Page:
    def __init__(self, c):
        self.c = c

    def text(self, s, x, y, size=FS, bold=False, color=BLACK):
        if not s:
            return
        self.c.setFillColorRGB(*color)
        self.c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        self.c.drawString(x, y, _safe(s))

    def width(self, s, size=FS, bold=False):
        from reportlab.pdfbase.pdfmetrics import stringWidth
        return stringWidth(_safe(s), "Helvetica-Bold" if bold else "Helvetica", size)

    def line(self, x1, y1, x2, y2, color=BLACK):
        self.c.setStrokeColorRGB(*color)
        self.c.setLineWidth(0.6)
        self.c.line(x1, y1, x2, y2)

    def hline(self, y, x1=M, x2=W - M):
        self.line(x1, y, x2, y)

    def box(self, x, y, w, h):
        self.c.setStrokeColorRGB(*BLACK)
        self.c.setLineWidth(0.6)
        self.c.rect(x, y, w, h, stroke=1, fill=0)

    def qr(self, matrix, x, y_top, size, quiet=0):
        """QR als Vektor-Rechtecke (zeilenweise Läufe dunkler Module)."""
        n = len(matrix)
        m = size / (n + 2 * quiet)
        c = self.c
        if quiet:
            c.setFillColorRGB(1, 1, 1)
            c.rect(x, y_top - size, size, size, stroke=0, fill=1)
        c.setFillColorRGB(0, 0, 0)
        for row in range(n):
            run = -1
            for col in range(n + 1):
                dark = col < n and matrix[row][col]
                if dark and run < 0:
                    run = col
                if not dark and run >= 0:
                    c.rect(x + (quiet + run) * m, y_top - (quiet + row + 1) * m, (col - run) * m, m,
                           stroke=0, fill=1)
                    run = -1


def _new_canvas(buf, title):
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(buf, pagesize=(W, H))
    c.setTitle(title)
    c.setAuthor("Bodyline ERP")
    c.setCreator("Bodyline ERP – Tarif 595")
    return c


def _draw_beleg(c, inp: dict) -> None:
    company, d = inp["company"], inp["document"]
    p = _Page(c)
    code, label = _position(d.get("serviceType"))
    amount = f"{float(d['amount']):.2f}"
    qty = max(1, round(float(d.get("quantity") or 1)))
    unit_price = f"{float(amount) / qty:.2f}"
    guid = d.get("guid") or invoice_guid(d["id"])
    now = _now(d)
    given, family = split_name(d["customerName"])
    g = d.get("customerGender")
    salutation = "Frau" if g == "female" else "Herr" if g == "male" else ""
    gender_text = "Frau / F" if g == "female" else "Herr / M" if g == "male" else ""

    # Kopfbereich
    p.text("Rückforderungsbeleg", M, H - 62, size=19, bold=True)
    qr_size = 58
    qr_x = W - M - qr_size
    qr_y_top = H - 38
    p.qr(_qr_simple(receipt_qr_payload(inp)), qr_x, qr_y_top, qr_size)
    rel_w = p.width(RELEASE_TEXT, 7, True) + 8
    rel_x = qr_x - 10 - rel_w
    p.box(rel_x, H - 52, rel_w, 12)
    p.text(RELEASE_TEXT, rel_x + 4, H - 48.5, size=7, bold=True)
    p.text("Der Versicherung zustellen", rel_x, H - 64, size=7)

    identification = f"{int(now.timestamp())} / {_fmt_dt(now)} / {guid}"
    vf, vt = d.get("validFrom"), d.get("validTo")
    treatment = f"{vf or ''} - {vt or ''}" if (vf or vt) else (d.get("invoiceDate") or "")
    addr = f"{company.get('street', '')} · {company.get('zip', '')} {company.get('city', '')}"

    sections = [
        {"title": "Dokument", "left": [("Identifikation", identification)],
         "right": [{"row": 0, "text": "Seite: 1", "x": W - M - 40}]},
        {"title": "Rechnungs-\nsteller",
         "left": [("GLN-Nr.(B)", company.get("gln")), ("ZSR-Nr.(B)", company.get("zsr"))],
         "right": [{"row": 0, "text": company.get("name"), "x": COL_VALUE2},
                   {"row": 1, "text": addr, "x": COL_VALUE2}]},
        {"title": "Kunde",
         "left": [("Name", family), ("Vorname", given), ("Strasse", d.get("customerStreet") or ""),
                  ("PLZ", d.get("customerZip") or ""), ("Ort", d.get("customerCity") or ""),
                  ("Geburtsdatum", d.get("customerBirthdate") or ""), ("Geschlecht", gender_text),
                  ("Falldatum", ""), ("Fall-Nr.", ""), ("AHV-Nr.", d.get("customerAhv") or ""),
                  ("VEKA-Nr.", ""), ("Versicherten-Nr.", d.get("customerInsuranceNo") or ""),
                  ("Kanton", company.get("canton") or ""), ("Kopie", "nein"), ("Vergütungsart", "TG"),
                  ("Gesetz", "VVG"), ("Behandlung", treatment), ("Behandlungsart", "ambulant"),
                  ("Behandlungsgrund", "Prävention"), ("Rolle/Ort", "Anderer · Unternehmen")],
         "right": [{"row": 0, "label": "GLN-Nr.", "value": d.get("insurerGln") or ""},
                   {"row": 1, "label": "Versicherer", "value": d.get("insurerName") or ""},
                   {"row": 2, "text": salutation},
                   {"row": 3, "text": d.get("customerName")},
                   {"row": 4, "text": d.get("customerStreet") or ""},
                   {"row": 5, "text": " ".join(x for x in (d.get("customerZip"), d.get("customerCity")) if x)},
                   {"row": 15, "label": "KoGu-Datum/-Nr.", "value": ""},
                   {"row": 16, "label": "Rechnungs-Datum/-Nr.",
                    "value": " / ".join(str(v) for v in (d.get("invoiceDate"), d.get("invoiceNo"))
                                        if v not in (None, ""))},
                   {"row": 17, "label": "Mahn-Datum/-Nr.", "value": ""}]},
        {"title": "Leistungs-\nerbringer",
         "left": [("GLN-Nr.(P)", company.get("gln")), ("GLN-Nr.(L)", company.get("gln")),
                  ("ZSR-Nr.(P)", company.get("zsr"))],
         "right": [{"row": 0, "text": company.get("name"), "x": COL_VALUE2},
                   {"row": 1, "text": addr, "x": COL_VALUE2},
                   {"row": 2, "text": " · ".join(x for x in (company.get("phone"), company.get("email")) if x),
                    "x": COL_VALUE2}]},
        {"title": "Diagnose", "left": [], "minRows": 1},
        {"title": "Bemerkung", "left": [], "minRows": 1},
    ]

    y = H - 102
    table_top = y
    p.hline(y)
    for s in sections:
        rows_right = max((r["row"] + 1 for r in s.get("right", [])), default=0)
        rows = max(len(s["left"]), rows_right, s.get("minRows", 1))
        y_start = y - RH
        for i, t in enumerate(s["title"].split("\n")):
            p.text(t, COL_SECTION, y_start - i * (RH - 1), bold=True)
        for i, (lab, val) in enumerate(s["left"]):
            p.text(lab, COL_LABEL, y_start - i * RH)
            p.text(val or "", COL_VALUE, y_start - i * RH)
        for r in s.get("right", []):
            ry = y_start - r["row"] * RH
            if "label" in r:
                p.text(r["label"], r.get("x", COL_RLABEL), ry)
                p.text(r.get("value") or "", COL_RVALUE, ry)
            else:
                p.text(r.get("text") or "", r.get("x", COL_RLABEL), ry)
        y -= rows * RH + 4
        p.hline(y)
    p.line(M, table_top, M, y)
    p.line(W - M, table_top, W - M, y)

    # Partner-Legende
    y -= RH
    p.text("Partner", COL_SECTION, y, bold=True)
    p.text("GLN-/ZSR-/Sektion-Nr.", COL_VALUE, y)
    p.text("Adresse", COL_RLABEL, y)
    for lab in ("1 - Zuweiser", "2 - Arbeitgeber", "3 - Fallführender", "4 - Leistungserbringer"):
        y -= RH - 1
        p.text(lab, COL_SECTION, y, size=7)

    # Leistungen
    y -= 26
    p.text("Leistungen", COL_SECTION, y, size=9, bold=True)
    y -= 14
    cols = {"datum": M + 4, "tarif": M + 110, "ziffer": M + 150, "bez": M + 205, "anzahl": M + 385,
            "preis": M + 470, "betrag": W - M - 4}

    def right_align(s, x_right, yy, bold=False):
        p.text(s, x_right - p.width(s, FS, bold), yy, bold=bold)

    for key, title in (("datum", "Datum"), ("tarif", "Tarif"), ("ziffer", "Tarifziffer"),
                       ("bez", "Bezeichnung"), ("anzahl", "Anzahl")):
        p.text(title, cols[key], y, bold=True)
    right_align("Preis", cols["preis"], y, True)
    right_align("Betrag", cols["betrag"], y, True)
    y -= 4
    p.hline(y)
    y -= RH
    p.text(d.get("validFrom") or d.get("invoiceDate") or "", cols["datum"], y)
    p.text("595", cols["tarif"], y)
    p.text(code, cols["ziffer"], y)
    bez = label
    while len(bez) > 8 and p.width(bez + "...") > cols["anzahl"] - cols["bez"] - 8:
        bez = bez[:-1]
    p.text(bez if bez == label else f"{bez.rstrip()}...", cols["bez"], y)
    p.text(str(qty), cols["anzahl"], y)
    right_align(unit_price, cols["preis"], y)
    right_align(amount, cols["betrag"], y)
    y -= 6
    p.hline(y)
    y -= RH + 2
    p.text(f"Gesamtbetrag {d.get('currency') or 'CHF'}", cols["bez"], y, bold=True)
    right_align(amount, cols["betrag"], y, True)

    # Fussnoten
    y -= 30
    for n in ("Hinweis: Tarif 595 ist ein Abrechnungsformat. Dieser Beleg garantiert keine",
              "Rückerstattung durch eine Zusatzversicherung und ersetzt keine Anerkennung.",
              "2D-Code enthält GUID + Aussteller-GLN (nicht Teil von XML 5.0; Inhalt portal-/kassenspezifisch)."):
        p.text(n, M, y, size=8, color=GRAY)
        y -= 11


BARCODE_MAX_CODES = 12
BARCODE_CHUNK_SIZE = 650  # Base64-Zeichen pro QR-Code


def barcode_chunks(xml: str) -> list[str]:
    """XML → deflate (raw) → Base64 → Teile à 650 Zeichen (max. 12 QR-Codes)."""
    comp = zlib.compressobj(level=zlib.Z_DEFAULT_COMPRESSION, method=zlib.DEFLATED, wbits=-15)
    raw = comp.compress(xml.encode("utf-8")) + comp.flush()
    b64 = base64.b64encode(raw).decode("ascii")
    chunks = [b64[i:i + BARCODE_CHUNK_SIZE] for i in range(0, len(b64), BARCODE_CHUNK_SIZE)]
    if len(chunks) > BARCODE_MAX_CODES:
        raise Tarif595DataError(f"Rechnung zu gross für das Barcodeblatt: {len(chunks)} QR-Codes nötig, "
                                f"erlaubt sind {BARCODE_MAX_CODES}.")
    return chunks


def _draw_barcode_sheet(c, inp: dict, xml: str) -> None:
    company, d = inp["company"], inp["document"]
    p = _Page(c)
    guid = d.get("guid") or invoice_guid(d["id"])
    now = _now(d)
    chunks = barcode_chunks(xml)
    total = len(chunks)
    b64 = "".join(chunks)
    parity = 0
    for ch in b64:
        parity ^= ord(ch)
    symbols = [_qr_matrix(ch.encode("ascii"), (i, total, parity) if total > 1 else None)
               for i, ch in enumerate(chunks)]

    p.text("Tiers Garant Barcodeblatt", M, H - 62, size=19, bold=True)
    rel_w = p.width(RELEASE_TEXT, 7, True) + 8
    rel_x = W - M - rel_w
    p.box(rel_x, H - 52, rel_w, 12)
    p.text(RELEASE_TEXT, rel_x + 4, H - 48.5, size=7, bold=True)
    p.text("Der Versicherung zustellen", rel_x, H - 64, size=7)

    code, _ = _position(d.get("serviceType"))
    rows = [
        ("Identifikation", f"{int(now.timestamp())} / {_fmt_dt(now)} / {guid}"),
        ("Rechnungssteller", f"GLN {company.get('gln')} · ZSR {company.get('zsr')} · {company.get('name')}"),
        ("Kunde", " · ".join(x for x in (d.get("customerName"), d.get("customerBirthdate")) if x)),
        ("Rechnung", " · ".join(x for x in (d.get("invoiceDate"),
                                            f"{d.get('currency') or 'CHF'} {float(d['amount']):.2f}",
                                            f"Tarif 595 / Ziffer {code}") if x)),
        ("Inhalt", f"Vollständige Rechnung als XML 5.0 (generalInvoice), deflate + Base64, {total} QR-Code(s)"),
    ]
    y = H - 88
    p.hline(y)
    box_top = y
    for lab, val in rows:
        y -= RH
        p.text(lab, M + 4, y, bold=True)
        p.text(val, M + 110, y)
    y -= 6
    p.hline(y)
    p.line(M, box_top, M, y)
    p.line(W - M, box_top, W - M, y)

    y -= 14
    p.text(f"Die QR-Codes 1-{total} sind per Structured Append (ISO/IEC 18004) verkettet und werden beim "
           f"Scannen automatisch zusammengesetzt.", M, y, size=8, color=GRAY)

    qr_size = 140
    gap_x = (W - 2 * M - 3 * qr_size) / 2
    pitch_y = qr_size + 18
    grid_top = y - 16
    for i, sym in enumerate(symbols):
        col, row = i % 3, i // 3
        x = M + col * (qr_size + gap_x)
        top = grid_top - row * pitch_y
        p.qr(sym, x, top, qr_size, quiet=4)
        lab = f"QR {i + 1}/{total}"
        p.text(lab, x + qr_size / 2 - p.width(lab) / 2, top - qr_size - 10)


def beleg_pdf(inp: dict) -> bytes:
    buf = io.BytesIO()
    c = _new_canvas(buf, "Rückforderungsbeleg Tarif 595")
    _draw_beleg(c, inp)
    c.showPage()
    c.save()
    return buf.getvalue()


def barcode_pdf(inp: dict, xml: str) -> bytes:
    buf = io.BytesIO()
    c = _new_canvas(buf, "Tiers Garant Barcodeblatt")
    _draw_barcode_sheet(c, inp, xml)
    c.showPage()
    c.save()
    return buf.getvalue()


def kundendokumente_pdf(inp: dict, xml: str) -> bytes:
    """Rückforderungsbeleg + Barcodeblatt als eine PDF (2 Seiten, je eigenes Formular)."""
    buf = io.BytesIO()
    c = _new_canvas(buf, "Tarif 595 – Kundendokumente")
    barcode_chunks(xml)  # zu gross? → Fehler vor dem Zeichnen
    _draw_beleg(c, inp)
    c.showPage()
    _draw_barcode_sheet(c, inp, xml)
    c.showPage()
    c.save()
    return buf.getvalue()
