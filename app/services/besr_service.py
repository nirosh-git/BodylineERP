"""
BESR (Bankeneinzahlungsschein mit Referenznummer) payment file parser.
Swiss bank payment reference file import.
"""
from typing import List, Dict, Tuple
from datetime import date


def parse_besr_file(content: str) -> List[Dict]:
    """
    Parse a BESR/MT940 payment file.
    Returns list of payment dicts with keys:
      reference_nr, amount, value_date, booking_date
    """
    payments = []
    lines = content.strip().split("\n")

    for line in lines:
        line = line.strip()
        if not line:
            continue

        # BESR Type 3 record (most common)
        # Format: type(2) + ref(27) + amount(10) + valuedate(6) + bookdate(4) + ...
        if len(line) >= 100 and line[:2] in ("01", "04"):
            try:
                record_type = line[:2]
                ref_nr = line[2:29].strip().lstrip("0")
                amount_str = line[29:39].strip()
                amount_cents = int(amount_str) if amount_str.isdigit() else 0
                amount = amount_cents / 100.0
                date_str = line[39:45].strip()

                value_date = None
                if len(date_str) == 6:
                    try:
                        year = 2000 + int(date_str[:2])
                        month = int(date_str[2:4])
                        day = int(date_str[4:6])
                        value_date = date(year, month, day)
                    except ValueError:
                        pass

                if ref_nr and amount > 0:
                    payments.append({
                        "reference_nr": ref_nr,
                        "amount": amount,
                        "value_date": value_date,
                        "raw_line": line,
                        "record_type": record_type,
                    })
            except Exception:
                pass

        # MT940 format (alternative)
        elif line.startswith(":61:"):
            try:
                # :61: YYMMDD[MMDD]<D/C><Amount>N<transaction code><ref>
                rest = line[4:]
                date_part = rest[:6]
                year = 2000 + int(date_part[:2])
                month = int(date_part[2:4])
                day = int(date_part[4:6])
                value_date = date(year, month, day)

                # Find amount
                i = 6
                if i < len(rest) and not rest[i].isdigit():
                    i += 1  # optional second date
                    i += 4
                dc = rest[i] if i < len(rest) else "C"
                i += 1
                amount_start = i
                j = i
                while j < len(rest) and (rest[j].isdigit() or rest[j] in ".,"):
                    j += 1
                amount_str = rest[amount_start:j].replace(",", ".")
                amount = float(amount_str) if amount_str else 0.0

                payments.append({
                    "reference_nr": "",
                    "amount": amount,
                    "value_date": value_date,
                    "raw_line": line,
                    "record_type": "MT940",
                })
            except Exception:
                pass

        # Simple CSV-like format: reference;amount;date
        elif ";" in line:
            parts = line.split(";")
            if len(parts) >= 2:
                try:
                    ref = parts[0].strip()
                    amount = float(parts[1].strip().replace("'", "").replace(",", "."))
                    value_date = None
                    if len(parts) >= 3:
                        try:
                            value_date = date.fromisoformat(parts[2].strip())
                        except ValueError:
                            pass
                    if amount > 0:
                        payments.append({
                            "reference_nr": ref,
                            "amount": amount,
                            "value_date": value_date,
                            "raw_line": line,
                            "record_type": "CSV",
                        })
                except Exception:
                    pass

    return payments


def match_payments(payments: List[Dict], db) -> Tuple[List[Dict], List[Dict]]:
    """
    Match parsed payments to invoices by reference number or amount.
    Returns (matched, unmatched) lists.
    """
    from app.models.invoice import Invoice, Payment
    from datetime import date as date_cls

    matched = []
    unmatched = []

    for payment in payments:
        ref = payment.get("reference_nr", "")
        amount = payment.get("amount", 0.0)
        value_date = payment.get("value_date") or date_cls.today()

        invoice = None

        # Try to match by payment reference
        if ref:
            invoice = db.query(Invoice).filter(
                Invoice.payment_reference == ref
            ).first()

        # Try to match by invoice number in reference
        if not invoice and ref:
            # BESR refs often contain invoice numbers
            invoice = db.query(Invoice).filter(
                Invoice.invoice_nr.contains(ref[-8:])
            ).first()

        # Try to match by exact open amount
        if not invoice and amount > 0:
            candidates = db.query(Invoice).filter(
                Invoice.status.in_(["sent", "overdue"]),
                Invoice.total - Invoice.paid_amount == amount,
            ).all()
            if len(candidates) == 1:
                invoice = candidates[0]

        if invoice:
            # Record the payment
            pay = Payment(
                invoice_id=invoice.id,
                amount=amount,
                date=value_date,
                reference_nr=ref or None,
                notes="BESR Import",
                payment_method="qr",
            )
            db.add(pay)
            invoice.paid_amount = (invoice.paid_amount or 0) + amount
            if invoice.paid_amount >= invoice.total:
                invoice.status = "paid"
            elif invoice.paid_amount > 0:
                invoice.status = "partial"

            matched.append({
                "payment": payment,
                "invoice": invoice,
                "member": invoice.member,
            })
        else:
            unmatched.append(payment)

    db.commit()
    return matched, unmatched
