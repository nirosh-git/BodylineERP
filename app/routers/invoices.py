from fastapi import APIRouter, Request, Form, Depends, HTTPException, Query, UploadFile, File
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse, JSONResponse
from app.templates_config import get_templates
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.invoice import Invoice, Payment, Reminder, PAYMENT_METHODS
from app.models.member import Member
from app.models.contract import MemberContract, ContractType
from app.auth import require_empfang, require_buero
from datetime import date, datetime, timedelta
from typing import Optional
import json
from app.config import MWST_NORMAL

router = APIRouter(prefix="/invoices", tags=["invoices"])
templates = get_templates()


def get_next_invoice_nr(db: Session) -> str:
    year = datetime.now().year
    last = db.query(Invoice).filter(
        Invoice.invoice_nr.like(f"{year}-%")
    ).order_by(Invoice.invoice_nr.desc()).first()
    if last:
        try:
            num = int(last.invoice_nr.split("-")[1]) + 1
        except Exception:
            num = 1
    else:
        num = 1
    return f"{year}-{num:04d}"


@router.get("/", response_class=HTMLResponse)
async def invoices_list(
    request: Request,
    search: str = Query(default=""),
    status: str = Query(default=""),
    page: int = Query(default=1),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    query = db.query(Invoice).join(Member, Member.id == Invoice.member_id)
    if search:
        like = f"%{search}%"
        query = query.filter(
            (Invoice.invoice_nr.ilike(like)) |
            (Member.nachname.ilike(like)) |
            (Member.vorname.ilike(like))
        )
    if status:
        query = query.filter(Invoice.status == status)

    total = query.count()
    per_page = 25
    invoices = query.order_by(Invoice.date.desc()).offset((page - 1) * per_page).limit(per_page).all()

    return templates.TemplateResponse("invoices/list.html", {
        "request": request,
        "invoices": invoices,
        "search": search,
        "status_filter": status,
        "page": page,
        "total": total,
        "per_page": per_page,
        "pages": (total + per_page - 1) // per_page,
        "current_user": current_user,
        "today": date.today(),
    })


@router.get("/new", response_class=HTMLResponse)
async def invoice_new(
    request: Request,
    member_id: int = Query(default=0),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    members = db.query(Member).filter(Member.is_active == True).order_by(Member.nachname).all()
    contract_types = db.query(ContractType).filter(
        ContractType.is_active == True
    ).order_by(ContractType.name).all()
    selected_member = None
    if member_id:
        selected_member = db.query(Member).filter(Member.id == member_id).first()

    return templates.TemplateResponse("invoices/form.html", {
        "request": request,
        "invoice": None,
        "members": members,
        "contract_types": contract_types,
        "selected_member": selected_member,
        "next_invoice_nr": get_next_invoice_nr(db),
        "today": date.today(),
        "current_user": current_user,
    })


@router.post("/new")
async def invoice_create(
    request: Request,
    member_id: int = Form(...),
    invoice_nr: str = Form(...),
    inv_date: str = Form(...),
    due_date: str = Form(""),
    notes: str = Form(""),
    items_json: str = Form("[]"),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    try:
        items = json.loads(items_json)
    except Exception:
        items = []

    subtotal = sum(item.get("quantity", 1) * item.get("unit_price", 0) for item in items)
    vat_amount = sum(
        item.get("quantity", 1) * item.get("unit_price", 0) * item.get("vat_rate", MWST_NORMAL) / 100
        for item in items
    )
    subtotal = round(subtotal, 2)
    vat_amount = round(vat_amount, 2)
    total = round(subtotal + vat_amount, 2)

    invoice = Invoice(
        member_id=member_id,
        invoice_nr=invoice_nr,
        date=date.fromisoformat(inv_date),
        due_date=date.fromisoformat(due_date) if due_date else date.fromisoformat(inv_date) + timedelta(days=30),
        items=items,
        subtotal=subtotal,
        vat_amount=vat_amount,
        total=total,
        notes=notes or None,
        status="draft",
    )
    db.add(invoice)
    db.commit()
    db.refresh(invoice)
    return RedirectResponse(url=f"/invoices/{invoice.id}", status_code=302)


# ────────────────────────────────────────────────
#  Import-Routen (MÜSSEN VOR /{invoice_id} stehen!)
# ────────────────────────────────────────────────

@router.post("/besr-import")
async def besr_import(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    content = await file.read()
    from app.services.besr_service import parse_besr_file, match_payments
    payments_data = parse_besr_file(content.decode("latin-1", errors="replace"))
    matched, unmatched = match_payments(payments_data, db)

    return templates.TemplateResponse("invoices/besr_result.html", {
        "request": request,
        "matched": matched,
        "unmatched": unmatched,
        "current_user": current_user,
    })


@router.get("/bank-import", response_class=HTMLResponse)
async def bank_import_page(
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    """Seite zum Hochladen des Bankauszugs (Excel/CSV)."""
    open_invoices = db.query(Invoice).filter(
        Invoice.status.in_(["sent", "overdue", "partial"])
    ).order_by(Invoice.due_date).all()

    return templates.TemplateResponse("invoices/bank_import.html", {
        "request": request,
        "open_invoices": open_invoices,
        "current_user": current_user,
    })


@router.post("/bank-import")
async def bank_import_process(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    """Verarbeitet eine Bank-Excel/CSV-Datei und gleicht mit offenen Rechnungen ab."""
    from app.services.bank_import_service import parse_bank_file, match_bank_payments

    content = await file.read()
    filename = file.filename or "unknown"

    try:
        transactions = parse_bank_file(content, filename)
    except Exception as e:
        return templates.TemplateResponse("invoices/bank_import.html", {
            "request": request,
            "open_invoices": db.query(Invoice).filter(
                Invoice.status.in_(["sent", "overdue", "partial"])
            ).all(),
            "current_user": current_user,
            "error": f"Fehler beim Lesen der Datei: {str(e)}",
        })

    matched, unmatched = match_bank_payments(transactions, db)

    return templates.TemplateResponse("invoices/bank_import_result.html", {
        "request": request,
        "matched": matched,
        "unmatched": unmatched,
        "filename": filename,
        "total_transactions": len(transactions),
        "current_user": current_user,
    })


# ────────────────────────────────────────────────
#  Einzelne Rechnungen (/{invoice_id} Routen)
# ────────────────────────────────────────────────

@router.get("/{invoice_id}", response_class=HTMLResponse)
async def invoice_detail(
    request: Request,
    invoice_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(status_code=404, detail="Rechnung nicht gefunden")

    return templates.TemplateResponse("invoices/detail.html", {
        "request": request,
        "invoice": invoice,
        "current_user": current_user,
        "today": date.today(),
    })


@router.post("/{invoice_id}/send")
async def invoice_send(
    invoice_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(status_code=404, detail="Rechnung nicht gefunden")
    invoice.status = "sent"
    db.commit()
    return RedirectResponse(url=f"/invoices/{invoice_id}", status_code=302)


@router.post("/{invoice_id}/payment")
async def add_payment(
    invoice_id: int,
    amount: float = Form(...),
    pay_date: str = Form(...),
    reference_nr: str = Form(""),
    notes: str = Form(""),
    payment_method: str = Form("bank"),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(status_code=404, detail="Rechnung nicht gefunden")
    if payment_method not in PAYMENT_METHODS:
        raise HTTPException(status_code=400, detail="Ungültige Zahlungsart")

    payment = Payment(
        invoice_id=invoice_id,
        amount=amount,
        date=date.fromisoformat(pay_date),
        reference_nr=reference_nr or None,
        notes=notes or None,
        payment_method=payment_method,
    )
    db.add(payment)

    invoice.paid_amount = (invoice.paid_amount or 0) + amount
    if invoice.paid_amount >= invoice.total:
        invoice.status = "paid"
    elif invoice.paid_amount > 0:
        invoice.status = "partial"

    db.commit()
    return RedirectResponse(url=f"/invoices/{invoice_id}", status_code=302)


@router.post("/{invoice_id}/reminder")
async def add_reminder(
    invoice_id: int,
    level: int = Form(...),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(status_code=404, detail="Rechnung nicht gefunden")

    reminder = Reminder(
        invoice_id=invoice_id,
        level=level,
        sent_date=date.today(),
    )
    db.add(reminder)
    invoice.status = "overdue"
    db.commit()
    return RedirectResponse(url=f"/invoices/{invoice_id}", status_code=302)


@router.get("/{invoice_id}/pdf")
async def invoice_pdf(
    invoice_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(status_code=404, detail="Rechnung nicht gefunden")

    from app.services.pdf_service import generate_invoice_pdf
    from app.services.qr_rechnung import stelle_referenz_sicher
    stelle_referenz_sicher(invoice, db)
    pdf_path = generate_invoice_pdf(invoice)
    return FileResponse(
        pdf_path,
        media_type="application/pdf",
        filename=f"rechnung_{invoice.invoice_nr}.pdf"
    )


