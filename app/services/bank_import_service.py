"""
Bank-Excel/CSV Import Service
==============================
Liest Bankauszüge (Excel oder CSV) und gleicht sie mit offenen Rechnungen ab.

Unterstützte Formate:
- Excel (.xlsx, .xls) – typische CH-Bankauszüge (PostFinance, UBS, ZKB, etc.)
- CSV (.csv) – Semikolon- oder Komma-getrennt

Erwartete Spalten (flexibel - sucht nach bekannten Namen):
- Datum / Buchungsdatum / Date / Valuta
- Betrag / Amount / Gutschrift / Credit
- Referenz / Referenznummer / Reference / Mitteilung
"""
import io
import re
from datetime import date, datetime
from typing import List, Dict, Tuple, Optional


# Bekannte Spalten-Namen (Case-insensitive)
DATE_COLS = ["datum", "buchungsdatum", "valutadatum", "valuta", "date", "booking date", "wertstellung"]
AMOUNT_COLS = ["betrag", "gutschrift", "credit", "amount", "haben", "eingang", "zahlungsbetrag"]
REF_COLS = ["referenz", "referenznummer", "reference", "mitteilung", "beschreibung",
            "buchungstext", "zahlungsgrund", "verwendungszweck", "text", "details"]
NAME_COLS = ["auftraggeber", "name", "absender", "debitor", "zahlungspflichtiger"]


def _find_col(headers: List[str], candidates: List[str]) -> Optional[int]:
    """Findet Spaltenindex anhand bekannter Namen."""
    for i, h in enumerate(headers):
        h_lower = h.strip().lower()
        for c in candidates:
            if c in h_lower:
                return i
    return None


def _parse_date(val) -> Optional[date]:
    """Parst diverse Datumsformate."""
    if isinstance(val, (date, datetime)):
        return val if isinstance(val, date) else val.date()
    if not val:
        return None
    s = str(val).strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y%m%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _parse_amount(val) -> Optional[float]:
    """Parst Betrag aus verschiedenen Formaten."""
    if isinstance(val, (int, float)):
        return float(val)
    if not val:
        return None
    s = str(val).strip().replace("'", "").replace(" ", "")
    # Schweizer Format: 1'234.56 oder 1.234,56
    if "," in s and "." in s:
        if s.rindex(",") > s.rindex("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def parse_bank_file(content: bytes, filename: str) -> List[Dict]:
    """
    Liest eine Bank-Datei (Excel oder CSV) und gibt eine Liste von
    Transaktionen zurück.
    """
    filename_lower = filename.lower()

    if filename_lower.endswith((".xlsx", ".xls")):
        return _parse_excel(content)
    elif filename_lower.endswith(".csv"):
        return _parse_csv(content)
    else:
        # Versuche als Excel, dann als CSV
        try:
            return _parse_excel(content)
        except Exception:
            return _parse_csv(content)


def _parse_excel(content: bytes) -> List[Dict]:
    """Liest Excel-Bankauszug."""
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    wb.close()

    if not rows:
        return []

    # Header-Zeile finden (erste Zeile mit 3+ nicht-leere Zellen)
    header_idx = 0
    for i, row in enumerate(rows[:10]):
        non_empty = sum(1 for c in row if c is not None and str(c).strip())
        if non_empty >= 3:
            header_idx = i
            break

    headers = [str(c or "").strip() for c in rows[header_idx]]
    data_rows = rows[header_idx + 1:]

    return _process_rows(headers, data_rows)


def _parse_csv(content: bytes) -> List[Dict]:
    """Liest CSV-Bankauszug (UTF-8 oder Latin-1, Semikolon oder Komma)."""
    # Encoding erkennen
    for encoding in ("utf-8", "latin-1", "cp1252"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = content.decode("latin-1", errors="replace")

    lines = text.strip().split("\n")
    if not lines:
        return []

    # Trennzeichen erkennen
    first_line = lines[0]
    if first_line.count(";") > first_line.count(","):
        sep = ";"
    elif first_line.count("\t") > first_line.count(","):
        sep = "\t"
    else:
        sep = ","

    # Header-Zeile finden
    header_idx = 0
    for i, line in enumerate(lines[:10]):
        parts = line.split(sep)
        non_empty = sum(1 for p in parts if p.strip())
        if non_empty >= 3:
            header_idx = i
            break

    headers = [p.strip().strip('"') for p in lines[header_idx].split(sep)]
    data_rows = []
    for line in lines[header_idx + 1:]:
        if not line.strip():
            continue
        cells = [c.strip().strip('"') for c in line.split(sep)]
        data_rows.append(cells)

    return _process_rows(headers, data_rows)


def _process_rows(headers: List[str], data_rows: List) -> List[Dict]:
    """Verarbeitet geparste Zeilen zu Transaktions-Dicts."""
    date_idx = _find_col(headers, DATE_COLS)
    amount_idx = _find_col(headers, AMOUNT_COLS)
    ref_idx = _find_col(headers, REF_COLS)
    name_idx = _find_col(headers, NAME_COLS)

    # Wenn kein Betragsspalte gefunden, alle numerischen Spalten prüfen
    if amount_idx is None:
        for i, h in enumerate(headers):
            if i != date_idx:
                # Prüfe ob die Spalte numerische Werte hat
                for row in data_rows[:5]:
                    if i < len(row):
                        amt = _parse_amount(row[i])
                        if amt is not None and amt > 0:
                            amount_idx = i
                            break
                if amount_idx is not None:
                    break

    transactions = []
    for row in data_rows:
        if not row or all(c is None or str(c).strip() == "" for c in row):
            continue

        tx_date = _parse_date(row[date_idx]) if date_idx is not None and date_idx < len(row) else None
        amount = _parse_amount(row[amount_idx]) if amount_idx is not None and amount_idx < len(row) else None
        reference = str(row[ref_idx]).strip() if ref_idx is not None and ref_idx < len(row) and row[ref_idx] else ""
        name = str(row[name_idx]).strip() if name_idx is not None and name_idx < len(row) and row[name_idx] else ""

        # Nur Gutschriften (positive Beträge) importieren
        if amount is not None and amount > 0:
            transactions.append({
                "date": tx_date or date.today(),
                "amount": amount,
                "reference": reference,
                "name": name,
                "raw": " | ".join(str(c or "") for c in row),
            })

    return transactions


def rechnungsstatus_nachfuehren(invoice, status_ohne_zahlung: Optional[str] = None) -> None:
    """Status nach einer Zahlung (gleiche Regel wie die manuelle Zahlung in
    app/routers/invoices.py): voll bezahlt → paid, teilweise → partial.
    Ist nichts mehr bezahlt (z.B. nach "Rückgängig"), gilt status_ohne_zahlung."""
    invoice.paid_amount = round(invoice.paid_amount or 0, 2)
    if invoice.paid_amount >= round(invoice.total or 0, 2) and invoice.paid_amount > 0:
        invoice.status = "paid"
    elif invoice.paid_amount > 0:
        invoice.status = "partial"
    elif status_ohne_zahlung:
        invoice.status = status_ohne_zahlung


def zahlung_buchen(db, invoice, amount: float, pay_date: date, reference: Optional[str] = None,
                   notes: Optional[str] = None, method: str = "bank"):
    """Zahlung auf eine Rechnung erfassen und den Rechnungsstatus nachführen.
    Gemeinsam für den Bank-Import (CSV/Excel) und den Bankabgleich (camt/EBICS).
    Die Buchhaltung bucht die Zahlung beim nächsten Abgleich (Bank/QR → 1020 an 1100)."""
    from app.models.invoice import Payment
    payment = Payment(
        invoice_id=invoice.id,
        amount=round(amount, 2),
        date=pay_date,
        reference_nr=reference or None,
        notes=notes or None,
        payment_method=method,
    )
    db.add(payment)
    invoice.paid_amount = (invoice.paid_amount or 0) + round(amount, 2)
    rechnungsstatus_nachfuehren(invoice)
    return payment


def match_bank_payments(transactions: List[Dict], db) -> Tuple[List[Dict], List[Dict]]:
    """
    Gleicht Bank-Transaktionen mit offenen Rechnungen ab.

    Matching-Strategie:
    1. Referenznummer enthält Rechnungsnummer
    2. Referenznummer enthält payment_reference
    3. Exakter Betrag-Match bei offenen Rechnungen
    4. Name-Match mit Mitgliedername + Betrag
    """
    from app.models.invoice import Invoice, Payment
    from app.models.member import Member

    matched = []
    unmatched = []

    # Offene Rechnungen laden
    open_invoices = db.query(Invoice).filter(
        Invoice.status.in_(["sent", "overdue", "partial"])
    ).all()

    for tx in transactions:
        ref = tx.get("reference", "")
        amount = tx.get("amount", 0.0)
        tx_date = tx.get("date", date.today())
        tx_name = tx.get("name", "")
        invoice = None

        # 1. Rechnungsnummer in Referenz suchen
        for inv in open_invoices:
            inv_nr_clean = inv.invoice_nr.replace("-", "")
            if inv_nr_clean in ref.replace("-", "").replace(" ", ""):
                invoice = inv
                break
            if inv.invoice_nr in ref:
                invoice = inv
                break

        # 2. Payment Reference Match
        if not invoice:
            for inv in open_invoices:
                if inv.payment_reference and inv.payment_reference in ref.replace(" ", ""):
                    invoice = inv
                    break

        # 3. Exakter Betrag-Match (nur wenn genau 1 offene Rechnung diesen Betrag hat)
        if not invoice:
            amount_matches = [inv for inv in open_invoices if abs(inv.open_amount - amount) < 0.01]
            if len(amount_matches) == 1:
                invoice = amount_matches[0]

        # 4. Name + Betrag Match
        if not invoice and tx_name:
            for inv in open_invoices:
                if inv.member:
                    member_name = inv.member.full_name.lower()
                    if (tx_name.lower() in member_name or member_name in tx_name.lower()):
                        if abs(inv.open_amount - amount) < 0.01:
                            invoice = inv
                            break

        if invoice:
            # Zahlung buchen
            pay_amount = min(amount, invoice.open_amount)
            # QR-/ESR-Referenz der Rechnung im Bankbeleg → Zahlung per QR-Rechnung
            via_qr_ref = bool(invoice.payment_reference
                              and invoice.payment_reference in ref.replace(" ", ""))
            zahlung_buchen(db, invoice, pay_amount, tx_date,
                           reference=ref[:100] if ref else None,
                           notes=f"Bank-Import: {tx_name}" if tx_name else "Bank-Import",
                           method="qr" if via_qr_ref else "bank")

            matched.append({
                "transaction": tx,
                "invoice": invoice,
                "member": invoice.member,
                "pay_amount": pay_amount,
            })

            # Aus offenen Rechnungen entfernen wenn voll bezahlt
            if invoice.status == "paid":
                open_invoices.remove(invoice)
        else:
            unmatched.append(tx)

    db.commit()
    return matched, unmatched
