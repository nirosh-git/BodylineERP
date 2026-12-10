"""
Finanz-Auswertungen auf Basis der Zahlungseingänge (vereinnahmte Entgelte).

Grundlage fuer Tagesabschluss und MwSt-Abrechnung sind die Zahlungen
(finanzen.payments) – egal ob bar, mit Karte, per Twint am Empfang oder per
Bank/QR-Rechnung eingegangen. Die MwSt einer Zahlung wird aus den Positionen
der bezahlten Rechnung abgeleitet, anteilig zum bezahlten Betrag.

Kassenverkaeufe aus der frueheren Kasse (finanzen.pos_sales) werden nur noch
gelesen, damit Abschluesse und MwSt-Perioden vor der Umstellung vollstaendig
bleiben. Neue Kassenverkaeufe entstehen keine mehr.
"""
from collections import OrderedDict
from datetime import date, datetime, timedelta
from typing import Dict, List

from sqlalchemy import text
from sqlalchemy.orm import Session, joinedload

from app.config import MWST_NORMAL
from app.models.invoice import Invoice, Payment, PAYMENT_METHODS

# Reihenfolge der Zahlungsarten in den Auswertungen. "qr" wird zu "bank"
# zusammengefasst (beides Eingang auf dem Bankkonto).
METHOD_KEYS = ("bar", "karte", "twint", "bank")
KASSE_KEYS = ("bar", "karte", "twint")

KONTO_LABELS = {
    "3200": "Handelswarenerlöse",
    "3400": "Dienstleistungserlöse",
    "3600": "Übrige Erlöse",
}
KONTO_ABO = "3400"


def method_group(method: str) -> str:
    m = (method or "bank").lower()
    if m == "qr":
        return "bank"
    return m if m in METHOD_KEYS else "bank"


def rate_bucket(rate: float) -> str:
    """normal (>= 5 %), reduziert (> 0 %), befreit (0 %)."""
    rate = MWST_NORMAL if rate is None else float(rate)
    if rate >= 5.0:
        return "normal"
    if rate > 0:
        return "reduziert"
    return "befreit"


def split_brutto(brutto: float, rate: float):
    """Brutto (inkl. MwSt) -> (netto, mwst), Schweizer Methode."""
    if not rate or rate <= 0:
        return brutto, 0.0
    netto = brutto / (1 + rate / 100)
    return netto, brutto - netto


def invoice_vat_parts(invoice: Invoice) -> List[tuple]:
    """Brutto-Anteile einer Rechnung je MwSt-Satz: [(satz, brutto), ...].

    Die Anteile werden auf das Rechnungstotal skaliert, damit die Summe exakt
    dem Total entspricht (Rundungsdifferenzen der Positionen).
    """
    total = float(invoice.total or 0.0)
    parts: Dict[float, float] = OrderedDict()
    for it in invoice.items or []:
        rate = float(it.get("vat_rate", MWST_NORMAL) if it.get("vat_rate") is not None else MWST_NORMAL)
        parts[rate] = parts.get(rate, 0.0) + invoice.line_gross(it)
    gross_sum = sum(parts.values())
    if not parts or gross_sum <= 0:
        # Keine Positionen: Satz aus Netto/MwSt der Rechnung ableiten
        sub = float(invoice.subtotal or 0.0)
        vat = float(invoice.vat_amount or 0.0)
        rate = round(vat / sub * 100, 1) if sub > 0 and vat > 0 else 0.0
        return [(rate, total)]
    factor = total / gross_sum if gross_sum else 1.0
    return [(rate, brutto * factor) for rate, brutto in parts.items()]


def _empty_vat():
    return {k: {"netto": 0.0, "mwst": 0.0, "brutto": 0.0} for k in ("normal", "reduziert", "befreit")}


def _payment_entries(db: Session, d_from: date, d_to: date) -> List[dict]:
    """Zahlungen mit Datum d_from <= date < d_to als Buchungszeilen."""
    pays = (
        db.query(Payment)
        .options(joinedload(Payment.invoice))
        .filter(Payment.date >= d_from, Payment.date < d_to)
        .order_by(Payment.date, Payment.id)
        .all()
    )
    entries = []
    for p in pays:
        inv = p.invoice
        amount = float(p.amount or 0.0)
        vat = []
        if inv is not None and inv.total:
            share = amount / float(inv.total)
            for rate, brutto in invoice_vat_parts(inv):
                vat.append((rate, brutto * share))
        else:
            vat.append((0.0, amount))
        member = inv.member if inv is not None else None
        entries.append({
            "kind": "zahlung",
            "date": p.date,
            "time": p.created_at,
            "ref": inv.invoice_nr if inv is not None else "–",
            "link": f"/invoices/{inv.id}" if inv is not None else None,
            "member": member,
            "text": member.full_name if member else "–",
            "method": method_group(p.payment_method),
            "method_raw": p.method,
            "method_label": p.method_label,
            "amount": amount,
            "vat": vat,
            "account": KONTO_ABO,
        })
    return entries


def _legacy_pos_entries(db: Session, d_from: date, d_to: date) -> List[dict]:
    """Kassenverkaeufe aus der frueheren Kasse (nur lesen, ohne Stornos)."""
    try:
        rows = db.execute(text(
            "SELECT receipt_nr, article_name, total_price, vat_rate, payment_method, "
            "booking_account, sale_date FROM finanzen.pos_sales "
            "WHERE (is_cancelled = 0 OR is_cancelled IS NULL) "
            "AND sale_date >= :d_from AND sale_date < :d_to ORDER BY sale_date"
        ), {"d_from": d_from.isoformat(), "d_to": d_to.isoformat()}).fetchall()
    except Exception:
        return []
    entries = []
    for r in rows:
        sale_dt = r.sale_date
        if isinstance(sale_dt, str):
            try:
                sale_dt = datetime.fromisoformat(sale_dt)
            except ValueError:
                sale_dt = None
        amount = float(r.total_price or 0.0)
        rate = MWST_NORMAL if r.vat_rate is None else float(r.vat_rate)
        method = method_group(r.payment_method or "bar")
        entries.append({
            "kind": "kasse_alt",
            "date": sale_dt.date() if sale_dt else d_from,
            "time": sale_dt,
            "ref": r.receipt_nr or "–",
            "link": None,
            "member": None,
            "text": f"Kassenverkauf: {r.article_name}",
            "method": method,
            "method_raw": method,
            "method_label": PAYMENT_METHODS.get(method, method),
            "amount": amount,
            "vat": [(rate, amount)],
            "account": r.booking_account or "3400",
        })
    return entries


def entries_for_period(db: Session, d_from: date, d_to: date) -> List[dict]:
    """Alle vereinnahmten Betraege im Zeitraum [d_from, d_to)."""
    entries = _payment_entries(db, d_from, d_to) + _legacy_pos_entries(db, d_from, d_to)
    entries.sort(key=lambda e: (e["date"], e["time"] or datetime.min))
    return entries


def summarize(entries: List[dict]) -> dict:
    """Summen je Zahlungsart, MwSt-Satz und Konto."""
    totals = {k: 0.0 for k in METHOD_KEYS}
    vat = _empty_vat()
    accounts: Dict[str, dict] = {}
    for e in entries:
        totals[e["method"]] = totals.get(e["method"], 0.0) + e["amount"]
        acct = accounts.setdefault(e["account"], {
            "label": KONTO_LABELS.get(e["account"], f"Konto {e['account']}"),
            "netto": 0.0, "mwst": 0.0, "brutto": 0.0,
        })
        for rate, brutto in e["vat"]:
            netto, mwst = split_brutto(brutto, rate)
            b = vat[rate_bucket(rate)]
            b["netto"] += netto
            b["mwst"] += mwst
            b["brutto"] += brutto
            acct["netto"] += netto
            acct["mwst"] += mwst
            acct["brutto"] += brutto

    def r2(x):
        return round(x + 0.0, 2)

    for b in vat.values():
        for k in b:
            b[k] = r2(b[k])
    for a in accounts.values():
        for k in ("netto", "mwst", "brutto"):
            a[k] = r2(a[k])
    totals = {k: r2(v) for k, v in totals.items()}
    total_mwst = r2(vat["normal"]["mwst"] + vat["reduziert"]["mwst"])
    total_brutto = r2(sum(totals.values()))
    return {
        "totals": totals,
        "kasse_total": r2(sum(totals[k] for k in KASSE_KEYS)),
        "grand_total": total_brutto,
        "vat": vat,
        "total_mwst": total_mwst,
        "total_netto": r2(total_brutto - total_mwst),
        "accounts": accounts,
        "count": len(entries),
        "legacy_count": sum(1 for e in entries if e["kind"] == "kasse_alt"),
    }


def day_range(d: date):
    return d, d + timedelta(days=1)
