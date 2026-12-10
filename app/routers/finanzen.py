"""Tagesabschluss und MwSt-Abrechnung auf Basis der Zahlungseingänge."""
from datetime import date

from fastapi import APIRouter, Request, Form, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.auth import require_buero
from app.database import get_db
from app.models.invoice import Invoice
from app.models.pos import CashRegisterClose
from app.services.finanzen_service import entries_for_period, summarize, day_range
from app.templates_config import get_templates

router = APIRouter(prefix="/finanzen", tags=["finanzen"])
templates = get_templates()


def _parse_amount(value: str):
    if not value or not value.strip():
        return None
    try:
        return float(value.replace("'", "").replace(",", ".").strip())
    except ValueError:
        return None


# ── Tagesabschluss ───────────────────────────────────────────────────────────

@router.get("/tagesabschluss", response_class=HTMLResponse)
async def tagesabschluss_form(
    request: Request,
    close_date: str = Query(default=""),
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    target_date = date.today()
    if close_date:
        try:
            target_date = date.fromisoformat(close_date)
        except ValueError:
            pass

    entries = entries_for_period(db, *day_range(target_date))
    summary = summarize(entries)
    existing_close = db.query(CashRegisterClose).filter(
        CashRegisterClose.close_date == target_date
    ).first()

    return templates.TemplateResponse("finanzen/tagesabschluss.html", {
        "request": request,
        "target_date": target_date,
        "entries": entries,
        "s": summary,
        "existing_close": existing_close,
        "current_user": current_user,
    })


@router.post("/tagesabschluss")
async def tagesabschluss_save(
    close_date: str = Form(...),
    cash_counted: str = Form(""),
    notes: str = Form(""),
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    try:
        target_date = date.fromisoformat(close_date)
    except ValueError:
        raise HTTPException(status_code=400, detail="Ungültiges Datum")

    existing = db.query(CashRegisterClose).filter(
        CashRegisterClose.close_date == target_date
    ).first()
    if existing:
        raise HTTPException(status_code=400, detail="Tagesabschluss existiert bereits")

    s = summarize(entries_for_period(db, *day_range(target_date)))
    t = s["totals"]

    cash_amt = _parse_amount(cash_counted)
    cash_diff = round(cash_amt - t["bar"], 2) if cash_amt is not None else None

    close = CashRegisterClose(
        close_date=target_date,
        total_bar=t["bar"],
        total_karte=t["karte"],
        total_twint=t["twint"],
        # Total aller Eingänge des Tages (inkl. Bank/QR)
        total_brutto=s["grand_total"],
        total_netto=s["total_netto"],
        total_mwst=s["total_mwst"],
        cash_counted=cash_amt,
        cash_difference=cash_diff,
        transaction_count=s["count"],
        storno_count=0,
        mwst_normal=s["vat"]["normal"]["mwst"],
        mwst_reduziert=s["vat"]["reduziert"]["mwst"],
        netto_normal=s["vat"]["normal"]["netto"],
        netto_reduziert=s["vat"]["reduziert"]["netto"],
        closed_by_id=current_user.id,
        notes=notes or None,
    )
    db.add(close)
    db.commit()
    return RedirectResponse(
        url=f"/finanzen/tagesabschluss?close_date={target_date.isoformat()}", status_code=302
    )


# ── MwSt-Abrechnung (vereinnahmte Entgelte) ─────────────────────────────────

@router.get("/", response_class=HTMLResponse)
async def mwst_report(
    request: Request,
    year: int = Query(default=0),
    quarter: int = Query(default=0),
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    if year == 0:
        year = date.today().year

    if quarter in (1, 2, 3, 4):
        m_from = (quarter - 1) * 3 + 1
        date_from = date(year, m_from, 1)
        date_to = date(year, m_from + 3, 1) if quarter < 4 else date(year + 1, 1, 1)
        period_label = f"Q{quarter} {year}"
    else:
        quarter = 0
        date_from = date(year, 1, 1)
        date_to = date(year + 1, 1, 1)
        period_label = f"Gesamtjahr {year}"

    s = summarize(entries_for_period(db, date_from, date_to))

    # Rechnungen nach Rechnungsdatum (vereinbarte Entgelte, zur Info)
    invoices = db.query(Invoice).filter(
        Invoice.date >= date_from, Invoice.date < date_to,
    ).all()

    return templates.TemplateResponse("finanzen/mwst.html", {
        "request": request,
        "year": year,
        "quarter": quarter,
        "period_label": period_label,
        "s": s,
        "inv_total": sum(i.total or 0.0 for i in invoices),
        "inv_mwst": sum(i.vat_amount or 0.0 for i in invoices),
        "inv_open": sum(i.open_amount for i in invoices),
        "current_user": current_user,
    })
