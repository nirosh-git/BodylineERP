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
PDF_DIR = os.path.join(BASE_DIR, "app", "static", "pdfs")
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
        total = qty * price * (1 + vat / 100)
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


def generate_member_card(member) -> str:
    """Generate a credit-card format PDF (85.6mm x 54mm) with front and back side."""
    from reportlab.lib.units import mm
    from reportlab.lib.colors import HexColor, white, black
    from reportlab.pdfgen import canvas as pdfcanvas
    from reportlab.lib.utils import ImageReader

    CARD_W = 85.6 * mm   # ~243 pt
    CARD_H = 54 * mm     # ~153 pt
    PAGE_W = CARD_W
    PAGE_H = CARD_H * 2 + 10 * mm  # front + gap + back

    filename = f"ausweis_{member.id}.pdf"
    filepath = os.path.join(PDF_DIR, filename)

    c = pdfcanvas.Canvas(filepath, pagesize=(PAGE_W, PAGE_H))

    primary = HexColor("#1a1a2e")
    accent = HexColor("#e94560")
    light_bg = HexColor("#f0f0f0")

    # ---- FRONT SIDE (top, y = CARD_H + gap to PAGE_H) ----
    front_y = CARD_H + 10 * mm  # bottom of front card area

    # Background
    c.setFillColor(primary)
    c.rect(0, front_y, CARD_W, CARD_H, fill=1, stroke=0)

    # Accent stripe at top
    c.setFillColor(accent)
    c.rect(0, front_y + CARD_H - 8 * mm, CARD_W, 8 * mm, fill=1, stroke=0)

    # "BODYLINE" text in stripe
    c.setFillColor(white)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(4 * mm, front_y + CARD_H - 6 * mm, "BODYLINE")

    c.setFont("Helvetica", 6)
    c.drawRightString(CARD_W - 4 * mm, front_y + CARD_H - 6 * mm, "Fitness Center")

    # Photo (round crop via PIL)
    photo_x = 5 * mm
    photo_y = front_y + 8 * mm
    photo_size = 30 * mm

    if member.photo_path:
        photo_full = os.path.join(_get_user_dir(), member.photo_path)
        if os.path.exists(photo_full):
            try:
                from PIL import Image as PILImage
                img = PILImage.open(photo_full).convert("RGBA")
                img = img.resize((120, 120), PILImage.LANCZOS)

                # Circular mask
                mask = PILImage.new("L", img.size, 0)
                from PIL import ImageDraw
                draw = ImageDraw.Draw(mask)
                draw.ellipse((0, 0, 120, 120), fill=255)
                img.putalpha(mask)

                buf = io.BytesIO()
                img.save(buf, format="PNG")
                buf.seek(0)
                reader = ImageReader(buf)
                c.drawImage(reader, photo_x, photo_y, width=photo_size, height=photo_size, mask="auto")
            except Exception:
                # fallback: grey circle placeholder
                c.setFillColor(HexColor("#444466"))
                c.circle(photo_x + photo_size / 2, photo_y + photo_size / 2, photo_size / 2, fill=1, stroke=0)
        else:
            c.setFillColor(HexColor("#444466"))
            c.circle(photo_x + photo_size / 2, photo_y + photo_size / 2, photo_size / 2, fill=1, stroke=0)
    else:
        c.setFillColor(HexColor("#444466"))
        c.circle(photo_x + photo_size / 2, photo_y + photo_size / 2, photo_size / 2, fill=1, stroke=0)

    # Member name and number (right of photo)
    info_x = photo_x + photo_size + 5 * mm
    name_line = " ".join(filter(None, [member.vorname, member.nachname]))

    c.setFillColor(white)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(info_x, front_y + CARD_H - 20 * mm, name_line)

    c.setFont("Helvetica", 8)
    c.setFillColor(HexColor("#aaaacc"))
    c.drawString(info_x, front_y + CARD_H - 26 * mm, "MITGLIED")

    c.setFillColor(accent)
    c.setFont("Helvetica-Bold", 9)
    kundennummer = member.kundennummer or str(member.id)
    c.drawString(info_x, front_y + CARD_H - 33 * mm, f"Nr. {kundennummer}")

    if member.firma:
        c.setFillColor(HexColor("#aaaacc"))
        c.setFont("Helvetica", 7)
        c.drawString(info_x, front_y + CARD_H - 39 * mm, member.firma[:30])

    # ---- BACK SIDE (bottom, y = 0 to CARD_H) ----
    back_y = 0

    # Background
    c.setFillColor(light_bg)
    c.rect(0, back_y, CARD_W, CARD_H, fill=1, stroke=0)

    # QR Code
    try:
        import qrcode
        qr = qrcode.QRCode(version=1, box_size=4, border=2)
        qr.add_data(kundennummer)
        qr.make(fit=True)
        qr_img = qr.make_image(fill_color="black", back_color="white")
        qr_buf = io.BytesIO()
        qr_img.save(qr_buf, format="PNG")
        qr_buf.seek(0)
        qr_size = 28 * mm
        qr_x = (CARD_W - qr_size) / 2
        qr_y = back_y + CARD_H - qr_size - 8 * mm
        c.drawImage(ImageReader(qr_buf), qr_x, qr_y, width=qr_size, height=qr_size)
    except Exception:
        pass

    # "Scannen zum Check-in"
    c.setFillColor(black)
    c.setFont("Helvetica-Bold", 7)
    c.drawCentredString(CARD_W / 2, back_y + 18 * mm, "Scannen zum Check-in")

    # Address
    c.setFont("Helvetica", 6)
    c.setFillColor(HexColor("#555555"))
    c.drawCentredString(CARD_W / 2, back_y + 12 * mm, "Güterstrasse 14, 3550 Langnau")
    c.drawCentredString(CARD_W / 2, back_y + 8 * mm, "Tel. 034 402 19 33")

    # Bodyline logo text on back
    c.setFillColor(primary)
    c.setFont("Helvetica-Bold", 8)
    c.drawCentredString(CARD_W / 2, back_y + 3 * mm, "BODYLINE Fitness Center")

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


def generate_receipt_pdf(sales: list, receipt_nr: str) -> str:
    """
    Generiert eine Quittungs-PDF für POS-Verkauf.
    Schweizer MwSt-konform mit Aufschlüsselung nach Satz.
    """
    from reportlab.lib.units import mm
    from reportlab.lib.colors import HexColor, black, white, grey
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable
    )
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.enums import TA_RIGHT, TA_CENTER

    filename = f"quittung_{receipt_nr}.pdf"
    filepath = os.path.join(PDF_DIR, filename)

    page_w = 148 * mm
    page_h = 210 * mm

    doc = SimpleDocTemplate(
        filepath, pagesize=(page_w, page_h),
        leftMargin=12 * mm, rightMargin=12 * mm,
        topMargin=10 * mm, bottomMargin=15 * mm,
    )

    styles = getSampleStyleSheet()
    primary = HexColor("#1a1a2e")

    title_style = ParagraphStyle(
        "QTitle", parent=styles["Normal"],
        fontSize=14, fontName="Helvetica-Bold", textColor=primary, alignment=TA_CENTER
    )
    normal_style = ParagraphStyle(
        "QBody", parent=styles["Normal"], fontSize=9, fontName="Helvetica"
    )
    small_style = ParagraphStyle(
        "QSmall", parent=styles["Normal"],
        fontSize=7, fontName="Helvetica", textColor=grey, alignment=TA_CENTER
    )
    right_style = ParagraphStyle(
        "QRight", parent=styles["Normal"], fontSize=9, fontName="Helvetica", alignment=TA_RIGHT
    )

    story = []

    # Header
    story.append(Paragraph("<b>Bodyline Fitness Center</b>", title_style))
    story.append(Paragraph("Güterstrasse 14 · 3550 Langnau · Tel. 034 402 19 33", small_style))
    story.append(Spacer(1, 3 * mm))
    story.append(HRFlowable(width="100%", thickness=1.5, color=primary))
    story.append(Spacer(1, 3 * mm))

    sale_date = sales[0].sale_date if sales else datetime.now()
    payment_method = sales[0].payment_method if sales else "bar"
    PM_LABELS = {"bar": "Bar", "karte": "Karte", "twint": "Twint"}

    info_data = [
        ["Quittung:", f"<b>{receipt_nr}</b>"],
        ["Datum:", sale_date.strftime("%d.%m.%Y %H:%M")],
        ["Zahlung:", PM_LABELS.get(payment_method, payment_method)],
    ]
    member = sales[0].member if sales and sales[0].member else None
    if member:
        info_data.append(["Kunde:", member.full_name])

    info_table_data = [
        [Paragraph(r[0], normal_style), Paragraph(r[1], right_style)]
        for r in info_data
    ]
    info_table = Table(info_table_data, colWidths=[35 * mm, 85 * mm])
    info_table.setStyle(TableStyle([
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
    ]))
    story.append(info_table)
    story.append(Spacer(1, 4 * mm))

    # Artikeltabelle
    headers = ["Artikel", "Menge", "Preis", "Total"]
    rows = [headers]
    grand_total = 0.0
    total_mwst = 0.0
    total_netto = 0.0
    mwst_breakdown = {}

    for s in sales:
        line_total = s.total_price
        grand_total += line_total
        total_mwst += (s.vat_amount or 0.0)
        total_netto += (s.subtotal or line_total)

        vr = (s.vat_rate if s.vat_rate is not None else MWST_NORMAL)
        if vr not in mwst_breakdown:
            mwst_breakdown[vr] = {"netto": 0.0, "mwst": 0.0}
        mwst_breakdown[vr]["netto"] += (s.subtotal or 0.0)
        mwst_breakdown[vr]["mwst"] += (s.vat_amount or 0.0)

        qty_str = f"{int(s.quantity)}" if s.quantity == int(s.quantity) else f"{s.quantity:.1f}"
        rows.append([s.article_name[:35], qty_str, f"{s.unit_price:.2f}", f"{line_total:.2f}"])

    col_widths = [55 * mm, 15 * mm, 22 * mm, 22 * mm]
    table = Table(rows, colWidths=col_widths)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), primary),
        ("TEXTCOLOR", (0, 0), (-1, 0), white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [HexColor("#f8f9fa"), white]),
        ("GRID", (0, 0), (-1, -1), 0.5, HexColor("#dee2e6")),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    story.append(table)
    story.append(Spacer(1, 3 * mm))

    # Summen mit MwSt-Aufschlüsselung
    sum_data = [["Netto:", f"CHF {total_netto:.2f}"]]
    for vr, vals in sorted(mwst_breakdown.items()):
        sum_data.append([f"MwSt {vr:.1f}%:", f"CHF {vals['mwst']:.2f}"])
    sum_data.append(["", ""])
    sum_data.append(["TOTAL:", f"CHF {grand_total:.2f}"])

    sum_table = Table(sum_data, colWidths=[80 * mm, 34 * mm])
    sum_table.setStyle(TableStyle([
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, -1), (-1, -1), 11),
        ("LINEABOVE", (0, -1), (-1, -1), 1.5, primary),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
    ]))
    story.append(sum_table)
    story.append(Spacer(1, 6 * mm))

    story.append(HRFlowable(width="100%", thickness=0.5, color=HexColor("#dee2e6")))
    story.append(Spacer(1, 2 * mm))
    story.append(Paragraph("Preise inkl. MwSt · CHE-XXX.XXX.XXX MWST", small_style))
    story.append(Paragraph("Vielen Dank für Ihren Einkauf!", small_style))

    doc.build(story)
    return filepath
