import csv
import io
import json
from fastapi import APIRouter, Request, Form, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, StreamingResponse, FileResponse
from app.templates_config import get_templates
from sqlalchemy.orm import Session
from sqlalchemy import func as sqlfunc
from app.database import get_db
from app.models.pos import POSSale, CashRegisterClose
from app.models.article import Article
from app.models.member import Member
from app.auth import require_empfang, require_buero
from datetime import datetime, date, timedelta
from app.config import MWST_NORMAL

router = APIRouter(prefix="/pos", tags=["pos"])
templates = get_templates()


# ── Hilfsfunktionen ─────────────────────────────────────────────────────────

def _next_receipt_nr(db: Session) -> str:
    """Generiert fortlaufende Quittungsnummer: Q-YYYY-NNNNN"""
    year = date.today().year
    prefix = f"Q-{year}-"
    last = db.query(POSSale.receipt_nr).filter(
        POSSale.receipt_nr.like(f"{prefix}%")
    ).order_by(POSSale.receipt_nr.desc()).first()
    if last and last[0]:
        try:
            num = int(last[0].replace(prefix, "")) + 1
        except ValueError:
            num = 1
    else:
        num = 1
    return f"{prefix}{num:05d}"


def _calc_vat(brutto: float, vat_rate: float) -> dict:
    """Berechnet MwSt aus Brutto-Betrag (inkl. MwSt, Schweizer Methode)."""
    if vat_rate <= 0:
        return {"subtotal": brutto, "vat_amount": 0.0, "total": brutto}
    netto = round(brutto / (1 + vat_rate / 100), 2)
    mwst = round(brutto - netto, 2)
    return {"subtotal": netto, "vat_amount": mwst, "total": brutto}


def _booking_account_for_type(article_type: str) -> str:
    """Konto aus Schweizer KMU-Kontenplan."""
    return {"product": "3200", "service": "3400", "abo": "3400"}.get(article_type, "3400")


# ── Kassenverkäufe-Liste ─────────────────────────────────────────────────────

@router.get("/", response_class=HTMLResponse)
async def pos_sales_list(
    request: Request,
    date_from: str = Query(default=""),
    date_to: str = Query(default=""),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    query = db.query(POSSale).filter(POSSale.is_cancelled == False)
    if date_from:
        try:
            query = query.filter(POSSale.sale_date >= datetime.fromisoformat(date_from))
        except ValueError:
            pass
    if date_to:
        try:
            query = query.filter(POSSale.sale_date < datetime.fromisoformat(date_to) + timedelta(days=1))
        except ValueError:
            pass

    sales = query.order_by(POSSale.sale_date.desc()).limit(100).all()

    totals = {"bar": 0.0, "karte": 0.0, "twint": 0.0}
    total_mwst = 0.0
    for s in sales:
        if s.payment_method in totals:
            totals[s.payment_method] += s.total_price
        total_mwst += (s.vat_amount or 0.0)

    return templates.TemplateResponse("pos/sales_list.html", {
        "request": request,
        "sales": sales,
        "totals": totals,
        "grand_total": sum(totals.values()),
        "total_mwst": total_mwst,
        "date_from": date_from,
        "date_to": date_to,
        "current_user": current_user,
    })


# ── POS Terminal ─────────────────────────────────────────────────────────────

@router.get("/terminal", response_class=HTMLResponse)
async def pos_terminal(
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    articles = db.query(Article).filter(Article.is_active == True).order_by(Article.name).all()
    return templates.TemplateResponse("pos/terminal.html", {
        "request": request,
        "articles": articles,
        "current_user": current_user,
    })


# ── Verkauf abschliessen ─────────────────────────────────────────────────────

@router.post("/sale")
async def pos_process_sale(
    request: Request,
    items_json: str = Form(...),
    payment_method: str = Form(...),
    member_id: str = Form(""),
    notes: str = Form(""),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    try:
        items = json.loads(items_json)
    except json.JSONDecodeError:
        return JSONResponse({"success": False, "error": "Ungültige Artikel-Daten"}, status_code=400)

    if not items:
        return JSONResponse({"success": False, "error": "Keine Artikel"}, status_code=400)
    if payment_method not in ("bar", "karte", "twint"):
        return JSONResponse({"success": False, "error": "Ungültige Zahlungsmethode"}, status_code=400)

    mid = None
    if member_id and member_id.strip():
        try:
            mid = int(member_id)
        except ValueError:
            pass

    user_id = current_user.id if current_user else None
    receipt_nr = _next_receipt_nr(db)
    created_sales = []
    grand_total = 0.0

    for item in items:
        article_id = item.get("article_id")
        article_name = item.get("article_name", "Unbekannt")
        quantity = float(item.get("quantity", 1))
        unit_price = float(item.get("unit_price", 0))
        total_price = round(quantity * unit_price, 2)

        vat_rate = MWST_NORMAL
        booking_account = "3400"
        if article_id:
            art = db.query(Article).filter(Article.id == article_id).first()
            if art:
                vat_rate = (art.vat_rate if art.vat_rate is not None else MWST_NORMAL)
                booking_account = art.booking_account or _booking_account_for_type(art.article_type)

        vat_calc = _calc_vat(total_price, vat_rate)

        sale = POSSale(
            receipt_nr=receipt_nr,
            member_id=mid,
            article_id=article_id if article_id else None,
            article_name=article_name,
            quantity=quantity,
            unit_price=unit_price,
            vat_rate=vat_rate,
            vat_amount=vat_calc["vat_amount"],
            subtotal=vat_calc["subtotal"],
            total_price=total_price,
            payment_method=payment_method,
            booking_account=booking_account,
            sale_date=datetime.now(),
            created_by_id=user_id,
            notes=notes or None,
        )
        db.add(sale)
        created_sales.append(sale)
        grand_total += total_price

    db.commit()
    return JSONResponse({
        "success": True,
        "receipt_nr": receipt_nr,
        "count": len(created_sales),
        "total": round(grand_total, 2),
    })


# ── Quittung als PDF ─────────────────────────────────────────────────────────

@router.get("/receipt/{receipt_nr}")
async def pos_receipt_pdf(
    receipt_nr: str,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    sales = db.query(POSSale).filter(POSSale.receipt_nr == receipt_nr).all()
    if not sales:
        raise HTTPException(status_code=404, detail="Quittung nicht gefunden")
    from app.services.pdf_service import generate_receipt_pdf
    pdf_path = generate_receipt_pdf(sales, receipt_nr)
    return FileResponse(pdf_path, media_type="application/pdf", filename=f"Quittung_{receipt_nr}.pdf")


# ── Storno ───────────────────────────────────────────────────────────────────

@router.post("/storno/{receipt_nr}")
async def pos_storno(
    receipt_nr: str,
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    sales = db.query(POSSale).filter(POSSale.receipt_nr == receipt_nr).all()
    if not sales:
        raise HTTPException(status_code=404, detail="Quittung nicht gefunden")
    now = datetime.now()
    for s in sales:
        s.is_cancelled = True
        s.cancelled_at = now
        s.cancelled_by_id = current_user.id
    db.commit()
    return RedirectResponse(url="/pos/", status_code=302)


# ── Tagesabschluss ───────────────────────────────────────────────────────────

@router.get("/tagesabschluss", response_class=HTMLResponse)
async def pos_tagesabschluss_form(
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

    day_start = datetime(target_date.year, target_date.month, target_date.day)
    day_end = day_start + timedelta(days=1)

    sales = db.query(POSSale).filter(
        POSSale.sale_date >= day_start,
        POSSale.sale_date < day_end,
        POSSale.is_cancelled == False,
    ).all()

    storno_count = db.query(POSSale).filter(
        POSSale.sale_date >= day_start,
        POSSale.sale_date < day_end,
        POSSale.is_cancelled == True,
    ).count()

    totals = {"bar": 0.0, "karte": 0.0, "twint": 0.0}
    total_mwst = 0.0
    total_netto = 0.0
    mwst_normal = 0.0
    mwst_reduziert = 0.0
    netto_normal = 0.0
    netto_reduziert = 0.0

    for s in sales:
        pm = s.payment_method or "bar"
        if pm in totals:
            totals[pm] += s.total_price
        total_mwst += (s.vat_amount or 0.0)
        total_netto += (s.subtotal or s.total_price)
        vr = (s.vat_rate if s.vat_rate is not None else MWST_NORMAL)
        if vr >= 5.0:
            mwst_normal += (s.vat_amount or 0.0)
            netto_normal += (s.subtotal or 0.0)
        elif vr > 0:
            mwst_reduziert += (s.vat_amount or 0.0)
            netto_reduziert += (s.subtotal or 0.0)

    existing_close = db.query(CashRegisterClose).filter(
        CashRegisterClose.close_date == target_date
    ).first()

    return templates.TemplateResponse("pos/tagesabschluss.html", {
        "request": request,
        "target_date": target_date,
        "sales": sales,
        "totals": totals,
        "grand_total": sum(totals.values()),
        "total_mwst": total_mwst,
        "total_netto": total_netto,
        "mwst_normal": mwst_normal,
        "mwst_reduziert": mwst_reduziert,
        "netto_normal": netto_normal,
        "netto_reduziert": netto_reduziert,
        "transaction_count": len(sales),
        "storno_count": storno_count,
        "existing_close": existing_close,
        "current_user": current_user,
    })


@router.post("/tagesabschluss")
async def pos_tagesabschluss_save(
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

    day_start = datetime(target_date.year, target_date.month, target_date.day)
    day_end = day_start + timedelta(days=1)
    sales = db.query(POSSale).filter(
        POSSale.sale_date >= day_start, POSSale.sale_date < day_end,
        POSSale.is_cancelled == False,
    ).all()
    storno_count = db.query(POSSale).filter(
        POSSale.sale_date >= day_start, POSSale.sale_date < day_end,
        POSSale.is_cancelled == True,
    ).count()

    tot_bar = sum(s.total_price for s in sales if s.payment_method == "bar")
    tot_karte = sum(s.total_price for s in sales if s.payment_method == "karte")
    tot_twint = sum(s.total_price for s in sales if s.payment_method == "twint")
    tot_mwst = sum((s.vat_amount or 0.0) for s in sales)
    tot_netto = sum((s.subtotal or s.total_price) for s in sales)
    mwst_n = sum((s.vat_amount or 0.0) for s in sales if (s.vat_rate if s.vat_rate is not None else MWST_NORMAL) >= 5.0)
    mwst_r = sum((s.vat_amount or 0.0) for s in sales if 0 < (s.vat_rate if s.vat_rate is not None else MWST_NORMAL) < 5.0)
    netto_n = sum((s.subtotal or 0.0) for s in sales if (s.vat_rate if s.vat_rate is not None else MWST_NORMAL) >= 5.0)
    netto_r = sum((s.subtotal or 0.0) for s in sales if 0 < (s.vat_rate if s.vat_rate is not None else MWST_NORMAL) < 5.0)

    cash_amt = None
    cash_diff = None
    if cash_counted and cash_counted.strip():
        try:
            cash_amt = float(cash_counted.replace(",", "."))
            cash_diff = round(cash_amt - tot_bar, 2)
        except ValueError:
            pass

    close = CashRegisterClose(
        close_date=target_date,
        total_bar=round(tot_bar, 2), total_karte=round(tot_karte, 2),
        total_twint=round(tot_twint, 2), total_brutto=round(tot_bar + tot_karte + tot_twint, 2),
        total_netto=round(tot_netto, 2), total_mwst=round(tot_mwst, 2),
        cash_counted=cash_amt, cash_difference=cash_diff,
        transaction_count=len(sales), storno_count=storno_count,
        mwst_normal=round(mwst_n, 2), mwst_reduziert=round(mwst_r, 2),
        netto_normal=round(netto_n, 2), netto_reduziert=round(netto_r, 2),
        closed_by_id=current_user.id, notes=notes or None,
    )
    db.add(close)
    db.commit()
    return RedirectResponse(url=f"/pos/tagesabschluss?close_date={target_date.isoformat()}", status_code=302)


# ── Steuerübersicht (nur Admin/Büro) ─────────────────────────────────────────

@router.get("/finanzen", response_class=HTMLResponse)
async def pos_finanzen(
    request: Request,
    year: int = Query(default=0),
    quarter: int = Query(default=0),
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    """MwSt-Übersicht / Steuerrelevante Auswertung – nur Admin/Büro."""
    if year == 0:
        year = date.today().year

    if quarter in (1, 2, 3, 4):
        m_from = (quarter - 1) * 3 + 1
        m_to = quarter * 3
        date_from = datetime(year, m_from, 1)
        date_to = datetime(year, m_to + 1, 1) if m_to < 12 else datetime(year + 1, 1, 1)
        period_label = f"Q{quarter} {year}"
    else:
        date_from = datetime(year, 1, 1)
        date_to = datetime(year + 1, 1, 1)
        period_label = f"Gesamtjahr {year}"

    sales = db.query(POSSale).filter(
        POSSale.sale_date >= date_from, POSSale.sale_date < date_to,
        POSSale.is_cancelled == False,
    ).all()

    mwst_satz_7_7 = {"netto": 0.0, "mwst": 0.0, "brutto": 0.0}
    mwst_satz_2_5 = {"netto": 0.0, "mwst": 0.0, "brutto": 0.0}
    mwst_satz_0 = {"netto": 0.0, "mwst": 0.0, "brutto": 0.0}
    totals_pm = {"bar": 0.0, "karte": 0.0, "twint": 0.0}
    account_totals = {}

    for s in sales:
        vr = (s.vat_rate if s.vat_rate is not None else MWST_NORMAL)
        netto = s.subtotal or s.total_price
        mwst = s.vat_amount or 0.0
        brutto = s.total_price

        if vr >= 5.0:
            mwst_satz_7_7["netto"] += netto
            mwst_satz_7_7["mwst"] += mwst
            mwst_satz_7_7["brutto"] += brutto
        elif vr > 0:
            mwst_satz_2_5["netto"] += netto
            mwst_satz_2_5["mwst"] += mwst
            mwst_satz_2_5["brutto"] += brutto
        else:
            mwst_satz_0["netto"] += brutto
            mwst_satz_0["brutto"] += brutto

        pm = s.payment_method or "bar"
        if pm in totals_pm:
            totals_pm[pm] += brutto

        acct = s.booking_account or "3400"
        if acct not in account_totals:
            account_totals[acct] = {"label": "", "netto": 0.0, "mwst": 0.0, "brutto": 0.0}
        account_totals[acct]["netto"] += netto
        account_totals[acct]["mwst"] += mwst
        account_totals[acct]["brutto"] += brutto

    KONTO_LABELS = {
        "3200": "Handelswarenerlöse",
        "3400": "Dienstleistungserlöse",
        "3600": "Übrige Erlöse",
    }
    for acct in account_totals:
        account_totals[acct]["label"] = KONTO_LABELS.get(acct, f"Konto {acct}")

    from app.models.invoice import Invoice
    invoices = db.query(Invoice).filter(
        Invoice.date >= date_from.date(), Invoice.date < date_to.date(),
    ).all()
    inv_total = sum(i.total for i in invoices)
    inv_mwst = sum(i.vat_amount for i in invoices)
    inv_open = sum(i.open_amount for i in invoices)

    return templates.TemplateResponse("pos/finanzen.html", {
        "request": request, "year": year, "quarter": quarter,
        "period_label": period_label,
        "mwst_7_7": mwst_satz_7_7, "mwst_2_5": mwst_satz_2_5, "mwst_0": mwst_satz_0,
        "totals_pm": totals_pm, "grand_total": sum(totals_pm.values()),
        "total_mwst": mwst_satz_7_7["mwst"] + mwst_satz_2_5["mwst"],
        "total_netto": mwst_satz_7_7["netto"] + mwst_satz_2_5["netto"] + mwst_satz_0["netto"],
        "account_totals": account_totals, "transaction_count": len(sales),
        "inv_total": inv_total, "inv_mwst": inv_mwst, "inv_open": inv_open,
        "current_user": current_user,
    })


# ── CSV Export ───────────────────────────────────────────────────────────────

@router.get("/sales/export")
async def pos_export_csv(
    date_from: str = Query(default=""),
    date_to: str = Query(default=""),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    query = db.query(POSSale).filter(POSSale.is_cancelled == False)
    if date_from:
        try:
            query = query.filter(POSSale.sale_date >= datetime.fromisoformat(date_from))
        except ValueError:
            pass
    if date_to:
        try:
            query = query.filter(POSSale.sale_date < datetime.fromisoformat(date_to) + timedelta(days=1))
        except ValueError:
            pass
    sales = query.order_by(POSSale.sale_date.asc()).all()

    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerow(["Quittung", "Datum", "Mitglied", "Artikel", "Menge",
                      "Einzelpreis", "Netto", "MwSt%", "MwSt CHF", "Brutto",
                      "Zahlungsmethode", "Konto", "Notizen"])
    for s in sales:
        writer.writerow([
            s.receipt_nr or "", s.sale_date.strftime("%d.%m.%Y %H:%M") if s.sale_date else "",
            s.member.full_name if s.member else "", s.article_name, s.quantity,
            f"{s.unit_price:.2f}", f"{(s.subtotal or s.total_price):.2f}",
            f"{(s.vat_rate if s.vat_rate is not None else MWST_NORMAL):.1f}", f"{(s.vat_amount or 0.0):.2f}",
            f"{s.total_price:.2f}", s.payment_method, s.booking_account or "3400", s.notes or "",
        ])
    output.seek(0)
    filename = f"kasse_{date_from or 'alle'}_bis_{date_to or 'alle'}.csv"
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ── Mitglieder-Suche ────────────────────────────────────────────────────────

@router.get("/api/members/search")
async def pos_member_search(q: str = Query(default=""), db: Session = Depends(get_db)):
    if len(q) < 2:
        return []
    from sqlalchemy import or_
    like = f"%{q}%"
    members = db.query(Member).filter(
        Member.is_active == True,
        or_(Member.nachname.ilike(like), Member.vorname.ilike(like), Member.kundennummer.ilike(like)),
    ).limit(10).all()
    return [{"id": m.id, "name": m.full_name, "kundennummer": m.kundennummer or ""} for m in members]
