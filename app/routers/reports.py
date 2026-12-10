from fastapi import APIRouter, Request, Depends, Query
from fastapi.responses import HTMLResponse, StreamingResponse
from app.templates_config import get_templates
from sqlalchemy.orm import Session
from sqlalchemy import func, and_
from app.database import get_db
from app.models.member import Member
from app.models.contract import MemberContract, ContractType
from app.models.checkin import CheckIn
from app.models.invoice import Invoice, Payment
from app.auth import require_empfang, require_buero
from datetime import date, datetime, timedelta
import io

router = APIRouter(prefix="/reports", tags=["reports"])
templates = get_templates()


@router.get("/statistics", response_class=HTMLResponse)
async def statistics(
    request: Request,
    year: int = Query(default=0),
    month: int = Query(default=0),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    if not year:
        year = datetime.now().year
    if not month:
        month = datetime.now().month

    # Member statistics
    total_members = db.query(Member).filter(Member.is_active == True).count()
    new_this_month = db.query(Member).filter(
        func.strftime("%Y-%m", Member.created_at) == f"{year:04d}-{month:02d}"
    ).count()

    # Checkin statistics for month
    month_start = date(year, month, 1)
    if month == 12:
        month_end = date(year + 1, 1, 1)
    else:
        month_end = date(year, month + 1, 1)

    checkins_month = db.query(CheckIn).filter(
        CheckIn.checkin_time >= datetime(year, month, 1),
        CheckIn.checkin_time < datetime(month_end.year, month_end.month, month_end.day),
    ).count()

    # Average daily visits
    days_in_month = (month_end - month_start).days
    avg_daily = round(checkins_month / days_in_month, 1) if days_in_month > 0 else 0

    # Revenue this month
    revenue_month = db.query(func.sum(Payment.amount)).filter(
        Payment.date >= month_start,
        Payment.date < month_end,
    ).scalar() or 0.0

    # Expiring contracts next 30 days
    expiring = db.query(MemberContract).filter(
        MemberContract.is_active == True,
        MemberContract.end_date >= date.today(),
        MemberContract.end_date <= date.today() + timedelta(days=30),
    ).all()

    # Open invoices
    open_invoices = db.query(Invoice).filter(
        Invoice.status.in_(["sent", "overdue", "partial"])
    ).count()

    open_amount_total = db.query(func.sum(Invoice.total - Invoice.paid_amount)).filter(
        Invoice.status.in_(["sent", "overdue", "partial"])
    ).scalar() or 0.0

    # Daily checkin chart data (last 30 days)
    chart_data = []
    for i in range(29, -1, -1):
        d = date.today() - timedelta(days=i)
        count = db.query(CheckIn).filter(
            func.date(CheckIn.checkin_time) == d.isoformat()
        ).count()
        chart_data.append({"date": d.isoformat(), "count": count})

    return templates.TemplateResponse("reports/statistics.html", {
        "request": request,
        "total_members": total_members,
        "new_this_month": new_this_month,
        "checkins_month": checkins_month,
        "avg_daily": avg_daily,
        "revenue_month": revenue_month,
        "expiring": expiring,
        "open_invoices": open_invoices,
        "open_amount_total": open_amount_total,
        "today": date.today(),
        "chart_data": chart_data,
        "year": year,
        "month": month,
        "current_user": current_user,
    })


@router.get("/debtors", response_class=HTMLResponse)
async def debtors(
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    open_invoices = db.query(Invoice).filter(
        Invoice.status.in_(["sent", "overdue", "partial"])
    ).order_by(Invoice.due_date).all()

    # Group by member
    debtor_map = {}
    for inv in open_invoices:
        mid = inv.member_id
        if mid not in debtor_map:
            debtor_map[mid] = {"member": inv.member, "invoices": [], "total_open": 0.0}
        debtor_map[mid]["invoices"].append(inv)
        debtor_map[mid]["total_open"] += inv.open_amount

    debtors_list = sorted(debtor_map.values(), key=lambda x: x["total_open"], reverse=True)

    return templates.TemplateResponse("reports/debtors.html", {
        "request": request,
        "debtors": debtors_list,
        "total_open": sum(d["total_open"] for d in debtors_list),
        "current_user": current_user,
        "today": date.today(),
    })


@router.get("/performance", response_class=HTMLResponse)
async def performance(
    request: Request,
    year: int = Query(default=0),
    month: int = Query(default=0),
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    if not year:
        year = datetime.now().year
    if not month:
        month = datetime.now().month

    month_start = date(year, month, 1)
    if month == 12:
        month_end = date(year + 1, 1, 1)
    else:
        month_end = date(year, month + 1, 1)

    # Active contracts with billing data
    contracts = db.query(MemberContract).filter(
        MemberContract.is_active == True,
        MemberContract.start_date <= month_end,
    ).all()

    performance_data = []
    for contract in contracts:
        ct = contract.contract_type
        if not ct:
            continue

        # Days in period
        start = max(contract.start_date, month_start)
        end_d = min(contract.end_date or month_end, month_end)
        days = (end_d - start).days if end_d > start else 0

        # Payments in period
        invoices = db.query(Invoice).filter(
            Invoice.member_id == contract.member_id,
            Invoice.date >= month_start,
            Invoice.date < month_end,
        ).all()
        paid = sum(inv.paid_amount for inv in invoices)
        open_amt = sum(inv.open_amount for inv in invoices)

        performance_data.append({
            "member": contract.member,
            "contract": contract,
            "contract_type": ct,
            "days": days,
            "value": ct.price,
            "paid": paid,
            "open": open_amt,
        })

    return templates.TemplateResponse("reports/performance.html", {
        "request": request,
        "performance_data": performance_data,
        "year": year,
        "month": month,
        "current_user": current_user,
        "total_value": sum(p["value"] for p in performance_data),
        "total_paid": sum(p["paid"] for p in performance_data),
        "total_open": sum(p["open"] for p in performance_data),
    })


@router.get("/presence-list")
async def presence_list(
    request: Request,
    date_from: str = Query(...),
    date_to: str = Query(...),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    """Presence list for Krankenkassen (insurance)"""
    df = datetime.fromisoformat(date_from)
    dt = datetime.fromisoformat(date_to) + timedelta(days=1)

    checkins = db.query(CheckIn).filter(
        CheckIn.checkin_time >= df,
        CheckIn.checkin_time < dt,
        CheckIn.checkout_time.isnot(None),
    ).order_by(CheckIn.checkin_time).all()

    return templates.TemplateResponse("reports/presence_list.html", {
        "request": request,
        "checkins": checkins,
        "date_from": date_from,
        "date_to": date_to,
        "current_user": current_user,
    })


@router.get("/export-excel")
async def export_excel(
    report_type: str = Query(default="members"),
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active

    if report_type == "members":
        ws.title = "Mitglieder"
        headers = ["EDV-Nr", "Kundennummer", "Nachname", "Vorname", "Firma", "PLZ", "Ort",
                   "Email", "Mobile", "Telefon", "Aktiv"]
        ws.append(headers)
        members = db.query(Member).order_by(Member.nachname).all()
        for m in members:
            ws.append([
                m.id, m.kundennummer or "", m.nachname, m.vorname or "",
                m.firma or "", m.plz or "", m.ort or "",
                m.email or "", m.mobile or "", m.telefon_privat or "",
                "Ja" if m.is_active else "Nein"
            ])
    elif report_type == "invoices":
        ws.title = "Rechnungen"
        headers = ["Rechnungs-Nr", "Datum", "Fällig", "Mitglied", "Total CHF",
                   "Bezahlt CHF", "Offen CHF", "Status"]
        ws.append(headers)
        invoices = db.query(Invoice).order_by(Invoice.date.desc()).all()
        for inv in invoices:
            ws.append([
                inv.invoice_nr,
                inv.date.isoformat(),
                inv.due_date.isoformat() if inv.due_date else "",
                inv.member.full_name if inv.member else "",
                inv.total,
                inv.paid_amount,
                inv.open_amount,
                inv.status,
            ])
    elif report_type == "debtors":
        ws.title = "Debitorenkontrolle"
        headers = ["Mitglied", "EDV-Nr", "Rechnungs-Nr", "Datum", "Fällig", "Total", "Offen", "Status"]
        ws.append(headers)
        open_invoices = db.query(Invoice).filter(
            Invoice.status.in_(["sent", "overdue", "partial"])
        ).order_by(Invoice.due_date).all()
        for inv in open_invoices:
            ws.append([
                inv.member.full_name if inv.member else "",
                inv.member_id,
                inv.invoice_nr,
                inv.date.isoformat(),
                inv.due_date.isoformat() if inv.due_date else "",
                inv.total,
                inv.open_amount,
                inv.status,
            ])

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=bodyline_{report_type}.xlsx"}
    )
