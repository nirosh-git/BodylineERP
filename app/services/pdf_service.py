import os
import io
from datetime import date, datetime
from typing import Optional

import sys
from app.config import MWST_NORMAL

def _get_app_dir():
    if getattr(sys, 'frozen', False):
        return sys._MEIPASS
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def _get_user_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BASE_DIR = _get_app_dir()
# Nicht unter app/static: /static ist ohne Login erreichbar, die PDFs enthalten
# Kundendaten. Ausgeliefert werden sie nur über geschützte Routen.
from app.config import DATA_DIR as _DATA_DIR
PDF_DIR = os.path.join(_DATA_DIR, "pdf_cache")
os.makedirs(PDF_DIR, exist_ok=True)

# Firmendaten aus der Konfiguration (.env / Umgebungsvariablen)
from app import config as _cfg
COMPANY_NAME = _cfg.FIRMA_NAME
COMPANY_ADDRESS = f"{_cfg.FIRMA_STRASSE} {_cfg.FIRMA_HAUSNR}".strip()
COMPANY_PLZ = f"{_cfg.FIRMA_PLZ} {_cfg.FIRMA_ORT}".strip()
COMPANY_PHONE = _cfg.FIRMA_TELEFON
COMPANY_EMAIL = _cfg.FIRMA_EMAIL
COMPANY_VAT = _cfg.FIRMA_MWST_NR
COMPANY_IBAN = _cfg.FIRMA_IBAN


def generate_invoice_pdf(invoice) -> str:
    """Generate a Swiss-style invoice PDF and return path."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.colors import HexColor, black, white, grey
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable
    )
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.enums import TA_LEFT, TA_RIGHT, TA_CENTER
    from reportlab.pdfgen import canvas as pdfcanvas

    filename = f"rechnung_{invoice.invoice_nr}.pdf"
    filepath = os.path.join(PDF_DIR, filename)

    doc = SimpleDocTemplate(
        filepath,
        pagesize=A4,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=15 * mm,
        bottomMargin=40 * mm,
    )

    styles = getSampleStyleSheet()
    primary_color = HexColor("#2c3e50")
    accent_color = HexColor("#e74c3c")

    title_style = ParagraphStyle(
        "Title", parent=styles["Normal"],
        fontSize=22, fontName="Helvetica-Bold",
        textColor=primary_color, spaceAfter=4
    )
    heading_style = ParagraphStyle(
        "Heading", parent=styles["Normal"],
        fontSize=11, fontName="Helvetica-Bold",
        textColor=primary_color
    )
    normal_style = ParagraphStyle(
        "Body", parent=styles["Normal"],
        fontSize=9, fontName="Helvetica"
    )
    small_style = ParagraphStyle(
        "Small", parent=styles["Normal"],
        fontSize=8, fontName="Helvetica", textColor=grey
    )
    right_style = ParagraphStyle(
        "Right", parent=styles["Normal"],
        fontSize=9, fontName="Helvetica", alignment=TA_RIGHT
    )

    story = []

    # Header: Company info + Logo area
    header_data = [
        [
            Paragraph(f"<b>{COMPANY_NAME}</b>", heading_style),
            Paragraph(f"<b>RECHNUNG</b>", title_style),
        ],
        [
            Paragraph(f"{COMPANY_ADDRESS}<br/>{COMPANY_PLZ}<br/>Tel: {COMPANY_PHONE}<br/>Email: {COMPANY_EMAIL}<br/>{COMPANY_VAT}", small_style),
            Paragraph(
                f"Rechnungs-Nr: <b>{invoice.invoice_nr}</b><br/>"
                f"Datum: {invoice.date.strftime('%d.%m.%Y')}<br/>"
                f"Fällig: {invoice.due_date.strftime('%d.%m.%Y') if invoice.due_date else '30 Tage netto'}<br/>",
                right_style
            ),
        ]
    ]
    header_table = Table(header_data, colWidths=[100 * mm, 70 * mm])
    header_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(header_table)
    story.append(Spacer(1, 8 * mm))
    story.append(HRFlowable(width="100%", thickness=2, color=primary_color))
    story.append(Spacer(1, 6 * mm))

    # Recipient address
    member = invoice.member
    if member:
        addr_lines = []
        if member.firma:
            addr_lines.append(f"<b>{member.firma}</b>")
        name_line = " ".join(filter(None, [member.anrede, member.vorname, member.nachname]))
        if name_line.strip():
            addr_lines.append(name_line)
        if member.strasse:
            addr_lines.append(f"{member.strasse} {member.hausnr or ''}".strip())
        if member.plz or member.ort:
            addr_lines.append(f"{member.land or 'CH'}-{member.plz or ''} {member.ort or ''}".strip())
        story.append(Paragraph("<br/>".join(addr_lines), normal_style))
    story.append(Spacer(1, 8 * mm))

    # Invoice title line
    story.append(Paragraph(f"Rechnung Nr. {invoice.invoice_nr}", heading_style))
    story.append(Spacer(1, 4 * mm))

    # Items table
    item_headers = ["Beschreibung", "Menge", "Einzelpreis", "MwSt %", "Total CHF"]
    item_rows = [item_headers]

    items = invoice.items or []
    for item in items:
        qty = item.get("quantity", 1)
        price = item.get("unit_price", 0)
        vat = item.get("vat_rate", MWST_NORMAL)
        total = invoice.line_gross(item)
        item_rows.append([
            item.get("description", ""),
            f"{qty:.0f}",
            f"CHF {price:.2f}",
            f"{vat:.1f}%",
            f"CHF {total:.2f}",
        ])

    items_table = Table(
        item_rows,
        colWidths=[80 * mm, 15 * mm, 25 * mm, 15 * mm, 25 * mm]
    )
    items_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), primary_color),
        ("TEXTCOLOR", (0, 0), (-1, 0), white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [HexColor("#f8f9fa"), white]),
        ("GRID", (0, 0), (-1, -1), 0.5, HexColor("#dee2e6")),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(items_table)
    story.append(Spacer(1, 4 * mm))

    # Totals
    totals_data = [
        ["Subtotal:", f"CHF {invoice.subtotal:.2f}"],
        [f"MwSt:", f"CHF {invoice.vat_amount:.2f}"],
        ["", ""],
        ["TOTAL CHF:", f"CHF {invoice.total:.2f}"],
        ["Bezahlt:", f"CHF {invoice.paid_amount:.2f}"],
        ["Offen:", f"CHF {invoice.open_amount:.2f}"],
    ]
    totals_table = Table(totals_data, colWidths=[140 * mm, 30 * mm])
    totals_table.setStyle(TableStyle([
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("FONTNAME", (0, 3), (-1, 3), "Helvetica-Bold"),
        ("FONTSIZE", (0, 3), (-1, 3), 11),
        ("LINEABOVE", (0, 3), (-1, 3), 1.5, primary_color),
        ("LINEBELOW", (0, 3), (-1, 3), 1.5, primary_color),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
    ]))
    story.append(totals_table)
    story.append(Spacer(1, 6 * mm))

    if invoice.notes:
        story.append(Paragraph(f"<i>Bemerkung: {invoice.notes}</i>", small_style))
        story.append(Spacer(1, 4 * mm))

    # Payment details
    story.append(HRFlowable(width="100%", thickness=1, color=HexColor("#dee2e6")))
    story.append(Spacer(1, 3 * mm))
    fully_paid = (invoice.total or 0) > 0 and round(invoice.open_amount, 2) <= 0
    if fully_paid:
        # Bezahlt: Quittungsvermerk statt Zahlungsaufforderung, kein QR-Zahlteil
        from app.models.invoice import PAYMENT_METHODS
        pays = sorted(invoice.payments or [], key=lambda p: (p.date, p.id or 0))
        paid_txt = "BEZAHLT"
        if pays:
            methods = []
            for p in pays:
                lbl = PAYMENT_METHODS.get(p.payment_method or "bank", p.payment_method)
                if lbl not in methods:
                    methods.append(lbl)
            paid_txt += f" am {pays[-1].date.strftime('%d.%m.%Y')} ({', '.join(methods)})"
        paid_style = ParagraphStyle(
            "Paid", parent=styles["Normal"],
            fontSize=14, fontName="Helvetica-Bold",
            textColor=HexColor("#1e8449"), leading=18,
        )
        stamp = Table([[Paragraph(paid_txt, paid_style)]], colWidths=[170 * mm])
        stamp.setStyle(TableStyle([
            ("BOX", (0, 0), (-1, -1), 1.5, HexColor("#1e8449")),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ]))
        story.append(stamp)
        story.append(Spacer(1, 3 * mm))
        story.append(Paragraph(
            f"Besten Dank für Ihre Zahlung. Dieser Beleg gilt als Quittung. {COMPANY_NAME}",
            small_style
        ))
        doc.build(story)
        return filepath

    due_txt = f"bis {invoice.due_date.strftime('%d.%m.%Y')}" if invoice.due_date else "innert 30 Tagen"
    if COMPANY_IBAN:
        story.append(Paragraph(
            f"Zahlbar {due_txt} mit dem untenstehenden QR-Zahlteil "
            f"(IBAN {COMPANY_IBAN}, {COMPANY_NAME}).",
            small_style
        ))
    else:
        story.append(Paragraph(
            f"Zahlbar {due_txt}. <font color='#e74c3c'><b>Hinweis: Keine IBAN konfiguriert "
            f"(FIRMA_IBAN) – QR-Zahlteil fehlt.</b></font>",
            small_style
        ))

    # QR-Zahlteil (Swiss QR-bill) am unteren Rand der letzten Seite
    from app.services.qr_rechnung import qr_zahlteil, qr_flowable
    from reportlab.platypus import CondPageBreak
    drawing = qr_zahlteil(invoice)
    if drawing is not None:
        # Zahlteil ist 106 mm hoch und beginnt am Seitenrand; der Rahmen endet
        # bei bottomMargin → so viel Restplatz muss frei sein.
        story.append(CondPageBreak(106 * mm - doc.bottomMargin + 4 * mm))
        story.append(qr_flowable(drawing))

    doc.build(story)
    return filepath


# ---------------------------------------------------------------------------
# Mitgliederausweis (Kreditkartenformat ID-1, Falzvorlage auf A4)
# ---------------------------------------------------------------------------

_CARD_BG = "#14171C"
_CARD_BG_DEEP = "#0B0D10"
_CARD_LINE = "#262B33"
_CARD_TEXT = "#F3F5F8"
_CARD_MUTED = "#9AA3B2"
_IGNITE = "#FF6B1A"
_IGNITE_LIGHT = "#FF8A47"
_IGNITE_DARK = "#EA580C"

# Pulslinie des Logos (viewBox 40x40, SVG-Koordinaten, y nach unten)
_PULSE_POINTS = [(7, 21.5), (13.2, 21.5), (16.3, 13), (21.7, 30),
                 (25.3, 18.5), (27, 21.5), (33, 21.5)]


def _card_fit_size(text, font, max_size, min_size, width, char_space=0.0):
    """Grösste Schriftgrösse (max..min), bei der `text` in `width` passt."""
    from reportlab.pdfbase.pdfmetrics import stringWidth
    size = max_size
    while size > min_size:
        w = stringWidth(text, font, size) + char_space * max(len(text) - 1, 0)
        if w <= width:
            break
        size -= 0.25
    return size


def _card_width(text, font, size, char_space=0.0):
    from reportlab.pdfbase.pdfmetrics import stringWidth
    return stringWidth(text, font, size) + char_space * max(len(text) - 1, 0)


def _card_clip(text, font, size, width, char_space=0.0):
    """Text bei Bedarf mit Auslassungspunkten auf `width` kürzen."""
    if _card_width(text, font, size, char_space) <= width:
        return text
    while text and _card_width(text + "…", font, size, char_space) > width:
        text = text[:-1]
    return text.rstrip(" -") + "…"


def _card_text(c, x, y, text, font, size, color, char_space=0.0, align="left"):
    """Text mit optionaler Sperrung zeichnen (align: left/center/right)."""
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.lib.colors import HexColor
    w = stringWidth(text, font, size) + char_space * max(len(text) - 1, 0)
    if align == "center":
        x -= w / 2
    elif align == "right":
        x -= w
    t = c.beginText(x, y)
    t.setFont(font, size)
    t.setCharSpace(char_space)
    t.setFillColor(HexColor(color) if isinstance(color, str) else color)
    t.textOut(text)
    c.drawText(t)
    return w


def _card_logo(c, x, y, size):
    """Bildmarke (abgerundetes Ignite-Quadrat mit Pulslinie), unten links bei x/y."""
    from reportlab.lib.colors import HexColor
    s = size / 40.0
    c.saveState()
    p = c.beginPath()
    p.roundRect(x, y, size, size, 11 * s)
    c.clipPath(p, stroke=0, fill=0)
    # Verlauf wie im SVG: oben links hell -> unten rechts dunkel
    c.linearGradient(x, y + size, x + size, y,
                     (HexColor(_IGNITE_LIGHT), HexColor(_IGNITE_DARK)), extend=True)
    c.restoreState()
    c.saveState()
    c.setStrokeColor(HexColor(_CARD_BG_DEEP))
    c.setLineWidth(3.2 * s)
    c.setLineCap(1)
    c.setLineJoin(1)
    p = c.beginPath()
    for i, (px, py) in enumerate(_PULSE_POINTS):
        X, Y = x + px * s, y + size - py * s
        if i == 0:
            p.moveTo(X, Y)
        else:
            p.lineTo(X, Y)
    c.drawPath(p, stroke=1, fill=0)
    c.restoreState()


def _card_pulse(c, x, y, w, h, color, width, alpha=1.0):
    """Pulslinie (wie im Logo) gestreckt auf das Rechteck x/y/w/h zeichnen."""
    from reportlab.lib.colors import HexColor
    c.saveState()
    c.setStrokeColor(HexColor(color))
    c.setStrokeAlpha(alpha)
    c.setLineWidth(width)
    c.setLineCap(1)
    c.setLineJoin(1)
    p = c.beginPath()
    pts = [(0, 21.5)] + _PULSE_POINTS + [(40, 21.5)]
    for i, (px, py) in enumerate(pts):
        X = x + px / 40.0 * w
        Y = y + h - (py - 13) / 17.0 * h
        if i == 0:
            p.moveTo(X, Y)
        else:
            p.lineTo(X, Y)
    c.drawPath(p, stroke=1, fill=0)
    c.restoreState()


def _card_scissors(c, x, y, size, color):
    """Kleine Schere als Vektorgrafik (links Griffe, rechts Klingen), Mitte links bei x/y."""
    c.saveState()
    c.setStrokeColor(color)
    c.setFillColor(color)
    c.setLineWidth(size * 0.09)
    c.setLineCap(1)
    r = size * 0.17
    c.circle(x + r, y + size * 0.22, r, stroke=1, fill=0)
    c.circle(x + r, y - size * 0.22, r, stroke=1, fill=0)
    # Klingen kreuzen sich und laufen nach rechts spitz zu
    for sgn in (1, -1):
        p = c.beginPath()
        p.moveTo(x + 2 * r * 0.85, y + sgn * size * 0.16)
        p.lineTo(x + size, y - sgn * size * 0.10)
        p.lineTo(x + size * 0.96, y - sgn * size * 0.02)
        p.close()
        c.drawPath(p, stroke=1, fill=1)
    c.restoreState()


def _card_photo_reader(member, aspect=1.0):
    """Mitgliederfoto als ImageReader (zugeschnitten auf Breite/Höhe = aspect) oder None."""
    from reportlab.lib.utils import ImageReader
    rel = getattr(member, "photo_path", None)
    if not rel:
        return None
    candidates = [os.path.join(_get_user_dir(), rel)]
    # Fallback: konfigurierter Upload-Ordner (BODYLINE_UPLOADS_DIR)
    rel_norm = rel.replace("\\", "/")
    if rel_norm.startswith("uploads/"):
        candidates.append(os.path.join(_cfg.UPLOADS_DIR, *rel_norm[len("uploads/"):].split("/")))
    for path in candidates:
        if not os.path.exists(path):
            continue
        try:
            from PIL import Image as PILImage, ImageOps
            img = PILImage.open(path)
            img = ImageOps.exif_transpose(img)
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGBA")
                bg = PILImage.new("RGB", img.size, (20, 23, 28))
                bg.paste(img, mask=img.split()[-1])
                img = bg
            img = img.convert("RGB")
            # Schwarze Balken (Letterbox der Webcam-Aufnahme) wegschneiden
            bbox = img.convert("L").point(lambda v: 255 if v > 18 else 0).getbbox()
            if bbox and (bbox[2] - bbox[0]) > img.width * 0.4 and \
                    (bbox[3] - bbox[1]) > img.height * 0.4:
                img = img.crop(bbox)
            # Auf Zielformat zuschneiden, Ausschnitt leicht nach oben (Gesicht)
            w, h = img.size
            if w / h > aspect:
                cw, ch = int(h * aspect), h
            else:
                cw, ch = w, int(w / aspect)
            left = (w - cw) // 2
            top = max(0, min(h - ch, (h - ch) // 2 - ch // 12))
            img = img.crop((left, top, left + cw, top + ch))
            img = img.resize((420, int(420 / aspect)), PILImage.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=92)
            buf.seek(0)
            return ImageReader(buf)
        except Exception:
            return None
    return None


def _card_front(c, x0, y0, W, H, member, kundennummer):
    """Vorderseite: Logo, Foto, Name, Mitglied seit, Kundennummer."""
    from reportlab.lib.units import mm
    from reportlab.lib.colors import HexColor

    SAFE = 3.5 * mm
    top = y0 + H

    # Akzent: diagonale Ignite-Streifen rechts unten, dazu feine Pulslinie
    c.saveState()
    c.setFillColor(HexColor(_IGNITE))
    for i, (off, wid, a) in enumerate([(0, 9 * mm, 0.16), (11 * mm, 2.2 * mm, 0.30),
                                        (15 * mm, 0.9 * mm, 0.45)]):
        c.setFillAlpha(a)
        bx = x0 + W - 26 * mm + off
        p = c.beginPath()
        p.moveTo(bx, y0 - 1)
        p.lineTo(bx + wid, y0 - 1)
        p.lineTo(bx + wid + 30 * mm, y0 + H + 1)
        p.lineTo(bx + 30 * mm, y0 + H + 1)
        p.close()
        c.drawPath(p, stroke=0, fill=1)
    c.restoreState()

    # Kopf: Bildmarke + Wortmarke
    logo = 8.5 * mm
    _card_logo(c, x0 + SAFE, top - SAFE - logo, logo)
    tx = x0 + SAFE + logo + 2.2 * mm
    _card_text(c, tx, top - SAFE - 4.6 * mm, "BODYLINE", "Helvetica-Bold", 11.5,
               _CARD_TEXT, char_space=1.1)
    _card_text(c, tx, top - SAFE - logo + 0.6 * mm, "FITNESS STUDIO", "Helvetica", 5.2,
               _CARD_MUTED, char_space=1.3)
    _card_text(c, x0 + W - SAFE, top - SAFE - 3.0 * mm, "MITGLIEDERAUSWEIS",
               "Helvetica-Bold", 4.6, _IGNITE, char_space=0.9, align="right")

    # Foto (abgerundetes Hochformat mit Ignite-Ring) bzw. Initialen
    pw, ph = 25 * mm, 30 * mm
    px = x0 + SAFE
    py = y0 + SAFE
    radius = 3.2 * mm
    reader = _card_photo_reader(member, aspect=pw / ph)
    c.saveState()
    p = c.beginPath()
    p.roundRect(px, py, pw, ph, radius)
    c.clipPath(p, stroke=0, fill=0)
    if reader is not None:
        c.drawImage(reader, px, py, width=pw, height=ph)
    else:
        c.linearGradient(px, py + ph, px + pw, py,
                         (HexColor(_IGNITE_LIGHT), HexColor(_IGNITE_DARK)), extend=True)
    c.restoreState()
    if reader is None:
        initials = "".join(
            (n or "").strip()[:1].upper()
            for n in (getattr(member, "vorname", None), getattr(member, "nachname", None))
        ) or "?"
        size = _card_fit_size(initials, "Helvetica-Bold", 30, 10, pw - 6 * mm)
        _card_text(c, px + pw / 2, py + ph / 2 - size * 0.36, initials, "Helvetica-Bold",
                   size, _CARD_BG_DEEP, align="center")
    c.saveState()
    c.setStrokeColor(HexColor(_IGNITE))
    c.setLineWidth(1.1)
    c.roundRect(px, py, pw, ph, radius, stroke=1, fill=0)
    c.restoreState()

    # Textspalte rechts vom Foto
    cx = px + pw + 4 * mm
    cw = x0 + W - SAFE - cx
    vorname = (getattr(member, "vorname", None) or "").strip()
    nachname = (getattr(member, "nachname", None) or "").strip()

    y = py + ph - 0.6 * mm   # Oberkante Foto
    if vorname:
        s1 = _card_fit_size(vorname, "Helvetica", 10, 6.5, cw)
        vorname = _card_clip(vorname, "Helvetica", s1, cw)
        y -= s1 * 0.75
        _card_text(c, cx, y, vorname, "Helvetica", s1, _CARD_TEXT)
        y -= 1.4 * mm
    name2 = nachname.upper()
    s2 = _card_fit_size(name2, "Helvetica-Bold", 14, 9, cw, char_space=0.3)
    lines2 = [name2]
    if _card_width(name2, "Helvetica-Bold", s2, 0.3) > cw:
        # Zu lang: an einem Leerzeichen/Bindestrich nahe der Mitte umbrechen
        cuts = [i for i, ch in enumerate(name2) if ch in " -"]
        if cuts:
            i = min(cuts, key=lambda k: abs(k - len(name2) / 2))
            keep = name2[i] if name2[i] == "-" else ""
            lines2 = [name2[:i] + keep, name2[i + 1:].strip()]
        s2 = min(_card_fit_size(t, "Helvetica-Bold", 11, 7, cw, char_space=0.3)
                 for t in lines2)
        lines2 = [_card_clip(t, "Helvetica-Bold", s2, cw, 0.3) for t in lines2]
    for t in lines2:
        y -= s2 * 0.75
        _card_text(c, cx, y, t, "Helvetica-Bold", s2, _CARD_TEXT, char_space=0.3)
        y -= s2 * 0.3

    since = getattr(member, "eintrittsdatum", None) or getattr(member, "created_at", None)
    if since:
        try:
            since_txt = since.strftime("%d.%m.%Y")
        except Exception:
            since_txt = str(since)
        sy = py + 13.6 * mm
        _card_text(c, cx, sy, "MITGLIED SEIT", "Helvetica-Bold", 4.6, _CARD_MUTED,
                   char_space=0.9)
        _card_text(c, cx, sy - 3.1 * mm, since_txt, "Helvetica", 7.5, _CARD_TEXT)

    # Kundennummer gross in Ignite, Grundlinie auf Fotounterkante
    _card_text(c, cx, py + 6.4 * mm, "KUNDENNUMMER", "Helvetica-Bold", 4.6, _CARD_MUTED,
               char_space=0.9)
    sk = _card_fit_size(kundennummer, "Helvetica-Bold", 18, 9, cw, char_space=0.8)
    _card_text(c, cx, py + 0.2 * mm, kundennummer, "Helvetica-Bold", sk, _IGNITE,
               char_space=0.8)


def _card_back(c, x0, y0, W, H, kundennummer):
    """Rückseite: QR-Code (Check-in) auf weissem Feld, Studio-Kontakt."""
    from reportlab.lib.units import mm
    from reportlab.lib.colors import HexColor

    SAFE = 3.5 * mm
    top = y0 + H

    # Dezente Pulslinie im Hintergrund rechts
    _card_pulse(c, x0 + 37 * mm, y0 + 14 * mm, W - 37 * mm + 1, 12 * mm,
                _IGNITE, 1.2, alpha=0.18)

    # Weisses Feld für Scan-Kontrast
    pw, ph = 33 * mm, H - 2 * SAFE
    pxl, pyl = x0 + SAFE, y0 + SAFE
    c.saveState()
    c.setFillColor(HexColor("#FFFFFF"))
    c.roundRect(pxl, pyl, pw, ph, 2.6 * mm, stroke=0, fill=1)
    c.restoreState()

    # QR-Code – gleiche Nutzlast/Parameter wie bisher (Kiosk-Scanner),
    # als Vektor gezeichnet für scharfen Druck
    try:
        import qrcode
        qr = qrcode.QRCode(version=1, box_size=4, border=2)
        qr.add_data(kundennummer)
        qr.make(fit=True)
        matrix = qr.get_matrix()  # inkl. 2 Module Ruhezone
        n = len(matrix)
        qs = pw - 2.4 * mm
        mod = qs / n
        qx = pxl + (pw - qs) / 2
        qy = pyl + ph - (pw - qs) / 2 - qs
        c.saveState()
        c.setFillColor(HexColor("#000000"))
        for r, row in enumerate(matrix):
            yy = qy + qs - (r + 1) * mod
            col = 0
            while col < n:
                if row[col]:
                    start = col
                    while col < n and row[col]:
                        col += 1
                    # leichte Überlappung gegen Haarlinien beim Rastern
                    c.rect(qx + start * mod, yy - 0.05, (col - start) * mod + 0.05, mod + 0.1,
                           stroke=0, fill=1)
                else:
                    col += 1
        c.restoreState()
    except Exception:
        qy = pyl + ph - pw

    _card_text(c, pxl + pw / 2, pyl + 11.4 * mm, "ZUM CHECK-IN SCANNEN", "Helvetica-Bold",
               4.8, _CARD_BG_DEEP, char_space=0.4, align="center")
    c.saveState()
    c.setStrokeColor(HexColor("#E2E5EA"))
    c.setLineWidth(0.5)
    c.line(pxl + 4 * mm, pyl + 9.2 * mm, pxl + pw - 4 * mm, pyl + 9.2 * mm)
    c.restoreState()
    sk = _card_fit_size(kundennummer, "Helvetica-Bold", 11, 6, pw - 4 * mm, char_space=0.9)
    _card_text(c, pxl + pw / 2, pyl + 3.6 * mm, kundennummer, "Helvetica-Bold", sk,
               _IGNITE_DARK, char_space=0.9, align="center")

    # Rechte Spalte: Marke + Kontakt
    rx = pxl + pw + 4 * mm
    rw = x0 + W - SAFE - rx
    logo = 6 * mm
    _card_logo(c, rx, top - SAFE - logo, logo)
    _card_text(c, rx + logo + 1.8 * mm, top - SAFE - 3.4 * mm, "BODYLINE", "Helvetica-Bold",
               9, _CARD_TEXT, char_space=0.9)
    _card_text(c, rx + logo + 1.8 * mm, top - SAFE - logo + 0.3 * mm, "FITNESS STUDIO",
               "Helvetica", 4.4, _CARD_MUTED, char_space=1.1)

    lines = [s for s in (COMPANY_NAME, COMPANY_ADDRESS, COMPANY_PLZ) if s]
    contact = []
    if COMPANY_PHONE:
        contact.append(f"Tel. {COMPANY_PHONE}")
    if COMPANY_EMAIL:
        contact.append(COMPANY_EMAIL)
    ly = top - SAFE - logo - 4.6 * mm
    for i, s in enumerate(lines):
        font = "Helvetica-Bold" if i == 0 else "Helvetica"
        size = _card_fit_size(s, font, 6.2, 4.5, rw)
        _card_text(c, rx, ly, s, font, size, _CARD_TEXT)
        ly -= 2.9 * mm
    ly -= 0.8 * mm
    for s in contact:
        size = _card_fit_size(s, "Helvetica", 6.2, 4.5, rw)
        _card_text(c, rx, ly, s, "Helvetica", size, _CARD_MUTED)
        ly -= 2.9 * mm

    # Fusszeile
    c.saveState()
    c.setStrokeColor(HexColor(_IGNITE))
    c.setLineWidth(0.8)
    c.line(rx, pyl + 5.0 * mm, rx + 8 * mm, pyl + 5.0 * mm)
    c.restoreState()
    note = "Nicht übertragbar · Bei Verlust bitte melden"
    size = _card_fit_size(note, "Helvetica", 4.8, 3.8, rw)
    _card_text(c, rx, pyl + 1.4 * mm, note, "Helvetica", size, _CARD_MUTED)


def generate_member_card(member) -> str:
    """Mitgliederausweis als A4-Falzvorlage (PDF) erzeugen und Pfad zurückgeben.

    Auf einer A4-Hochformatseite liegen Vorder- und Rückseite einer Karte im
    Kreditkartenformat ID-1 (85.6 x 54 mm) nebeneinander und teilen sich die
    senkrechte Falzlinie. Ausschneiden (171.2 x 54 mm), nach hinten falzen,
    zusammenkleben oder laminieren -> doppelseitige Karte. Bei senkrechter
    Falzachse steht die Rückseite nach dem Wenden aufrecht, wird also normal
    (nicht gedreht) gezeichnet.
    """
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.colors import HexColor
    from reportlab.pdfgen import canvas as pdfcanvas

    filename = f"ausweis_{member.id}.pdf"
    filepath = os.path.join(PDF_DIR, filename)

    PAGE_W, PAGE_H = A4
    W, H = 85.6 * mm, 54 * mm          # ID-1
    R = 3 * mm                         # Eckenradius
    BLEED = 1.5 * mm                   # Beschnittzugabe (dunkle Fläche über Schnittlinie)
    X = (PAGE_W - 2 * W) / 2           # links aussen (19.4 mm)
    Y = PAGE_H - 52 * mm - H           # Unterkante Karte (Oberkante 52 mm vom Blattrand)
    FX = X + W                         # Falzlinie

    kundennummer = getattr(member, "kundennummer", None) or str(member.id)
    name_line = " ".join(filter(None, [getattr(member, "vorname", None),
                                       getattr(member, "nachname", None)]))

    c = pdfcanvas.Canvas(filepath, pagesize=A4)
    c.setTitle(f"Mitgliederausweis {name_line} ({kundennummer})")
    c.setAuthor(COMPANY_NAME)
    c.setSubject("Mitgliederausweis – Falzvorlage Kreditkartenformat")

    ink = HexColor("#111418")
    muted = HexColor("#5B6472")
    guide = HexColor("#9AA3B2")

    # ---- Seitenkopf -------------------------------------------------------
    hx, hy = 19.4 * mm, PAGE_H - 26 * mm
    _card_logo(c, hx, hy, 10 * mm)
    _card_text(c, hx + 13 * mm, hy + 5.2 * mm, "MITGLIEDERAUSWEIS", "Helvetica-Bold", 15,
               ink, char_space=1.0)
    sub = f"{name_line}  ·  Kundennummer {kundennummer}" if name_line else \
        f"Kundennummer {kundennummer}"
    sub = _card_clip(sub, "Helvetica", 9, PAGE_W - 2 * 19.4 * mm - 13 * mm - 42 * mm)
    _card_text(c, hx + 13 * mm, hy + 0.6 * mm, sub, "Helvetica", 9, muted)
    _card_text(c, PAGE_W - 19.4 * mm, hy + 5.2 * mm, COMPANY_NAME, "Helvetica-Bold", 8.5,
               ink, align="right")
    _card_text(c, PAGE_W - 19.4 * mm, hy + 0.6 * mm,
               f"Erstellt am {date.today().strftime('%d.%m.%Y')}", "Helvetica", 8, muted,
               align="right")
    c.setStrokeColor(HexColor("#E2E5EA"))
    c.setLineWidth(0.6)
    c.line(19.4 * mm, hy - 4 * mm, PAGE_W - 19.4 * mm, hy - 4 * mm)

    # ---- Kartenrohling ----------------------------------------------------
    def card_outline(path, x, y, w, h, r):
        """Umriss beider Seiten: aussen gerundet, an der Falz eingekerbt, damit
        auch die Ecken an der Falzkante rund werden."""
        f = x + w
        path.moveTo(x + r, y + h)
        path.lineTo(f - r, y + h)
        path.arcTo(f - 2 * r, y + h - 2 * r, f, y + h, 90, -90)
        path.arcTo(f, y + h - 2 * r, f + 2 * r, y + h, 180, -90)
        path.lineTo(x + 2 * w - r, y + h)
        path.arcTo(x + 2 * w - 2 * r, y + h - 2 * r, x + 2 * w, y + h, 90, -90)
        path.lineTo(x + 2 * w, y + r)
        path.arcTo(x + 2 * w - 2 * r, y, x + 2 * w, y + 2 * r, 0, -90)
        path.lineTo(f + r, y)
        path.arcTo(f, y, f + 2 * r, y + 2 * r, 270, -90)
        path.arcTo(f - 2 * r, y, f, y + 2 * r, 0, -90)
        path.lineTo(x + r, y)
        path.arcTo(x, y, x + 2 * r, y + 2 * r, 270, -90)
        path.lineTo(x, y + h - r)
        path.arcTo(x, y + h - 2 * r, x + 2 * r, y + h, 180, -90)
        path.close()

    # Hintergrund inkl. Beschnittzugabe
    c.saveState()
    p = c.beginPath()
    p.roundRect(X - BLEED, Y - BLEED, 2 * W + 2 * BLEED, H + 2 * BLEED, R + BLEED)
    c.clipPath(p, stroke=0, fill=0)
    c.linearGradient(X, Y + H, X + 2 * W, Y,
                     (HexColor(_CARD_BG), HexColor(_CARD_BG_DEEP)), extend=True)
    c.restoreState()

    # Vorderseite (links) und Rückseite (rechts, aufrecht) – je auf ihre Hälfte beschnitten
    c.saveState()
    p = c.beginPath()
    p.rect(X - BLEED, Y - BLEED, W + BLEED, H + 2 * BLEED)
    c.clipPath(p, stroke=0, fill=0)
    _card_front(c, X, Y, W, H, member, kundennummer)
    c.restoreState()

    c.saveState()
    p = c.beginPath()
    p.rect(FX, Y - BLEED, W + BLEED, H + 2 * BLEED)
    c.clipPath(p, stroke=0, fill=0)
    _card_back(c, FX, Y, W, H, kundennummer)
    c.restoreState()

    # Schnittlinie (durchgezogen, hellgrau)
    c.saveState()
    c.setStrokeColor(HexColor("#C9CED6"))
    c.setLineWidth(0.4)
    p = c.beginPath()
    card_outline(p, X, Y, W, H, R)
    c.drawPath(p, stroke=1, fill=0)

    # Falzlinie auf der Karte (dezent) und ausserhalb (deutlich)
    c.setDash(2.2, 1.8)
    c.setStrokeColor(HexColor("#3A414C"))
    c.setLineWidth(0.5)
    c.line(FX, Y + R, FX, Y + H - R)
    c.setStrokeColor(guide)
    c.setLineWidth(0.6)
    c.line(FX, Y + H + 2.5 * mm, FX, Y + H + 8 * mm)
    c.line(FX, Y - 2.5 * mm, FX, Y - 8 * mm)
    c.setDash()
    c.restoreState()
    _card_text(c, FX, Y + H + 9.4 * mm, "falzen", "Helvetica-Oblique", 7, muted,
               align="center")
    _card_text(c, FX, Y - 10.8 * mm, "falzen", "Helvetica-Oblique", 7, muted,
               align="center")

    # Schnittmarken an den Aussenecken (ausserhalb der Beschnittzugabe)
    c.saveState()
    c.setStrokeColor(HexColor("#111418"))
    c.setLineWidth(0.3)
    gap, ln = 2.5 * mm, 4.5 * mm
    for cx_, sx in ((X, -1), (X + 2 * W, 1)):
        for cy_, sy in ((Y, -1), (Y + H, 1)):
            c.line(cx_ + sx * gap, cy_, cx_ + sx * (gap + ln), cy_)
            c.line(cx_, cy_ + sy * gap, cx_, cy_ + sy * (gap + ln))
    c.restoreState()

    # Scheren-Hinweis
    sx_, sy_ = X + 10 * mm, Y + H + 6.0 * mm
    _card_scissors(c, sx_, sy_ + 0.9 * mm, 4.2 * mm, muted)
    _card_text(c, sx_ + 6 * mm, sy_, "hier ausschneiden", "Helvetica", 7, muted)

    # Beschriftung der Seiten
    _card_text(c, X + W / 2, Y - 6.5 * mm, "VORDERSEITE", "Helvetica-Bold", 6.5, guide,
               char_space=1.0, align="center")
    _card_text(c, FX + W / 2, Y - 6.5 * mm, "RÜCKSEITE", "Helvetica-Bold", 6.5, guide,
               char_space=1.0, align="center")

    # ---- Anleitung --------------------------------------------------------
    ax = 19.4 * mm
    ay = Y - 24 * mm
    _card_text(c, ax, ay, "SO ENTSTEHT DIE KARTE", "Helvetica-Bold", 9, ink, char_space=0.8)
    c.setStrokeColor(HexColor(_IGNITE))
    c.setLineWidth(1.2)
    c.line(ax, ay - 2.2 * mm, ax + 12 * mm, ay - 2.2 * mm)

    _card_text(c, ax, ay - 8 * mm,
               "Drucken in Originalgrösse (100 %, nicht 'an Seite anpassen'). Ausschneiden, "
               "an der gestrichelten Linie falzen,", "Helvetica", 8.5, ink)
    _card_text(c, ax, ay - 12 * mm, "zusammenkleben oder laminieren.", "Helvetica", 8.5, ink)

    steps = [
        ("1", "Drucken", "A4, Originalgrösse 100 %. Kontrollmass unten nachmessen."),
        ("2", "Ausschneiden", "Entlang der hellgrauen Linie (171.2 × 54 mm), Ecken rund."),
        ("3", "Falzen", "An der gestrichelten Linie nach hinten falzen, Druck aussen."),
        ("4", "Fixieren", "Innenseiten zusammenkleben oder die Karte laminieren."),
    ]
    col_w = (PAGE_W - 2 * ax) / 4
    sy0 = ay - 22 * mm
    for i, (num, title, text) in enumerate(steps):
        bx = ax + i * col_w
        c.setFillColor(HexColor(_IGNITE))
        c.circle(bx + 3 * mm, sy0 + 1.2 * mm, 3 * mm, stroke=0, fill=1)
        _card_text(c, bx + 3 * mm, sy0 - 0.3 * mm, num, "Helvetica-Bold", 9, _CARD_BG_DEEP,
                   align="center")
        _card_text(c, bx + 8 * mm, sy0, title, "Helvetica-Bold", 8.5, ink)
        # Beschreibung in Spaltenbreite umbrechen
        from reportlab.pdfbase.pdfmetrics import stringWidth
        words, line, ty = text.split(), "", sy0 - 5 * mm
        maxw = col_w - 6 * mm
        for wd in words:
            cand = (line + " " + wd).strip()
            if stringWidth(cand, "Helvetica", 7.5) > maxw and line:
                _card_text(c, bx, ty, line, "Helvetica", 7.5, muted)
                ty -= 3.4 * mm
                line = wd
            else:
                line = cand
        if line:
            _card_text(c, bx, ty, line, "Helvetica", 7.5, muted)

    # ---- Kontrollmass 50 mm ----------------------------------------------
    kx, ky = ax, sy0 - 26 * mm
    c.saveState()
    c.setStrokeColor(ink)
    c.setLineWidth(0.5)
    c.setFillColor(ink)
    c.rect(kx, ky, 50 * mm, 1.6 * mm, stroke=0, fill=1)
    for i in range(0, 51, 5):
        tick = 3.2 * mm if i % 10 == 0 else 2.0 * mm
        c.line(kx + i * mm, ky, kx + i * mm, ky - tick)
    c.restoreState()
    for i in range(0, 51, 10):
        _card_text(c, kx + i * mm, ky - 6.2 * mm, str(i), "Helvetica", 6, muted, align="center")
    _card_text(c, kx + 54 * mm, ky - 1.2 * mm, "Kontrollmass 50 mm", "Helvetica-Bold", 8.5, ink)
    _card_text(c, kx + 54 * mm, ky - 5.0 * mm,
               "Der Balken muss genau 50 mm lang sein – sonst Druckskalierung prüfen.",
               "Helvetica", 7.5, muted)

    c.showPage()
    c.save()
    return filepath


def generate_attendance_report(member, checkins, month: int, year: int) -> str:
    """
    Generate a monthly attendance report PDF for a member.
    Shows all check-ins for the given month with date, check-in time,
    check-out time, and duration. Suitable for insurance / doctor documentation.
    """
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.colors import HexColor, black, white, grey
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable
    )
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.enums import TA_LEFT, TA_RIGHT, TA_CENTER
    import calendar
    import locale

    # German month names
    MONTHS_DE = [
        "", "Januar", "Februar", "März", "April", "Mai", "Juni",
        "Juli", "August", "September", "Oktober", "November", "Dezember"
    ]
    DAYS_DE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]

    month_name = MONTHS_DE[month]

    filename = f"auswertung_{member.id}_{year}_{month:02d}.pdf"
    filepath = os.path.join(PDF_DIR, filename)

    doc = SimpleDocTemplate(
        filepath,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=15 * mm,
        bottomMargin=25 * mm,
    )

    styles = getSampleStyleSheet()
    primary = HexColor("#1a1a2e")
    accent = HexColor("#e94560")

    title_style = ParagraphStyle(
        "RTitle", parent=styles["Normal"],
        fontSize=18, fontName="Helvetica-Bold",
        textColor=primary, spaceAfter=2
    )
    subtitle_style = ParagraphStyle(
        "RSub", parent=styles["Normal"],
        fontSize=11, fontName="Helvetica",
        textColor=HexColor("#555555"), spaceAfter=4
    )
    heading_style = ParagraphStyle(
        "RHead", parent=styles["Normal"],
        fontSize=11, fontName="Helvetica-Bold",
        textColor=primary
    )
    normal_style = ParagraphStyle(
        "RBody", parent=styles["Normal"],
        fontSize=9, fontName="Helvetica"
    )
    small_style = ParagraphStyle(
        "RSmall", parent=styles["Normal"],
        fontSize=8, fontName="Helvetica", textColor=grey
    )
    right_style = ParagraphStyle(
        "RRight", parent=styles["Normal"],
        fontSize=9, fontName="Helvetica", alignment=TA_RIGHT
    )

    story = []

    # ── Header ─────────────────────────────────────────────────────
    header_data = [
        [
            Paragraph("<b>Bodyline Fitness Center</b>", heading_style),
            Paragraph("<b>Trainingsauswertung</b>", title_style),
        ],
        [
            Paragraph(
                "Güterstrasse 14<br/>3550 Langnau<br/>"
                "Tel. 034 402 19 33",
                small_style
            ),
            Paragraph(
                f"Zeitraum: <b>{month_name} {year}</b><br/>"
                f"Erstellt: {date.today().strftime('%d.%m.%Y')}",
                right_style
            ),
        ]
    ]
    header_table = Table(header_data, colWidths=[95 * mm, 80 * mm])
    header_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(header_table)
    story.append(Spacer(1, 5 * mm))
    story.append(HRFlowable(width="100%", thickness=2, color=primary))
    story.append(Spacer(1, 6 * mm))

    # ── Member data ────────────────────────────────────────────────
    addr_parts = []
    if member.anrede:
        addr_parts.append(member.anrede)
    name_line = " ".join(filter(None, [member.vorname, member.nachname]))
    addr_parts.append(f"<b>{name_line}</b>")
    if member.strasse:
        addr_parts.append(f"{member.strasse} {member.hausnr or ''}".strip())
    if member.plz or member.ort:
        addr_parts.append(f"{member.land or 'CH'}-{member.plz or ''} {member.ort or ''}")
    if member.kundennummer:
        addr_parts.append(f"Kundennummer: {member.kundennummer}")
    if member.geburtsdatum:
        addr_parts.append(f"Geburtsdatum: {member.geburtsdatum.strftime('%d.%m.%Y')}")

    story.append(Paragraph("<br/>".join(addr_parts), normal_style))
    story.append(Spacer(1, 8 * mm))

    # ── Checkins table ─────────────────────────────────────────────
    story.append(Paragraph(
        f"Trainingsbesuche im {month_name} {year}",
        heading_style
    ))
    story.append(Spacer(1, 3 * mm))

    headers = ["Nr.", "Tag", "Datum", "Check-in", "Check-out", "Dauer"]
    rows = [headers]

    total_minutes = 0.0
    count = 0
    for ci in checkins:
        count += 1
        ci_date = ci.checkin_time.date()
        weekday = DAYS_DE[ci_date.weekday()]
        date_str = ci_date.strftime("%d.%m.%Y")
        checkin_str = ci.checkin_time.strftime("%H:%M")

        if ci.checkout_time:
            checkout_str = ci.checkout_time.strftime("%H:%M")
            dur = ci.duration_minutes or 0
            total_minutes += dur
            hours = int(dur // 60)
            mins = int(dur % 60)
            dur_str = f"{hours:d}:{mins:02d} Std."
        else:
            checkout_str = "—"
            dur_str = "offen"

        rows.append([
            str(count),
            weekday,
            date_str,
            checkin_str,
            checkout_str,
            dur_str,
        ])

    if not checkins:
        rows.append(["", "", "Keine Trainingsbesuche in diesem Monat", "", "", ""])

    col_widths = [12 * mm, 12 * mm, 28 * mm, 24 * mm, 24 * mm, 24 * mm]
    table = Table(rows, colWidths=col_widths)
    table.setStyle(TableStyle([
        # Header
        ("BACKGROUND", (0, 0), (-1, 0), primary),
        ("TEXTCOLOR", (0, 0), (-1, 0), white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        # Body
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [HexColor("#f8f9fa"), white]),
        ("ALIGN", (0, 0), (0, -1), "CENTER"),   # Nr
        ("ALIGN", (1, 0), (1, -1), "CENTER"),   # Tag
        ("ALIGN", (3, 0), (3, -1), "CENTER"),   # Check-in
        ("ALIGN", (4, 0), (4, -1), "CENTER"),   # Check-out
        ("ALIGN", (5, 0), (5, -1), "RIGHT"),    # Dauer
        ("GRID", (0, 0), (-1, -1), 0.5, HexColor("#dee2e6")),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(table)
    story.append(Spacer(1, 6 * mm))

    # ── Summary ────────────────────────────────────────────────────
    total_hours = int(total_minutes // 60)
    total_mins = int(total_minutes % 60)
    summary_data = [
        ["Anzahl Besuche:", f"{count}"],
        ["Gesamte Trainingszeit:", f"{total_hours}:{total_mins:02d} Std."],
    ]
    if count > 0:
        avg = total_minutes / count
        avg_h = int(avg // 60)
        avg_m = int(avg % 60)
        summary_data.append(["Durchschnittliche Dauer:", f"{avg_h}:{avg_m:02d} Std."])

    sum_table = Table(summary_data, colWidths=[55 * mm, 40 * mm])
    sum_table.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("TEXTCOLOR", (1, 0), (1, -1), primary),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LINEABOVE", (0, 0), (-1, 0), 1.5, primary),
        ("LINEBELOW", (0, -1), (-1, -1), 1.5, primary),
    ]))
    story.append(sum_table)
    story.append(Spacer(1, 10 * mm))

    # ── Footer / disclaimer ────────────────────────────────────────
    story.append(HRFlowable(width="100%", thickness=1, color=HexColor("#dee2e6")))
    story.append(Spacer(1, 3 * mm))
    story.append(Paragraph(
        "Diese Trainingsauswertung wurde automatisch aus dem System des "
        "Bodyline Fitness Center erstellt und dient als Nachweis gegenüber "
        "Versicherungen und Ärzten.",
        small_style
    ))
    story.append(Spacer(1, 2 * mm))
    story.append(Paragraph(
        f"Bodyline Fitness Center · Güterstrasse 14 · 3550 Langnau · Tel. 034 402 19 33",
        small_style
    ))

    doc.build(story)
    return filepath
