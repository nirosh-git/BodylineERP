from fastapi import APIRouter, Request, Form, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse, RedirectResponse
from app.templates_config import get_templates
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.contract import ContractType, MemberContract
from app.models.member import Member
from app.models.invoice import Invoice
from app.auth import require_empfang, require_buero
from datetime import date, timedelta
from typing import Optional
import json
from app.config import MWST_NORMAL

router = APIRouter(prefix="/contracts", tags=["contracts"])
templates = get_templates()


# ---- Contract Types (Vertragsarten) ----

@router.get("/types", response_class=HTMLResponse)
async def contract_types_list(
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    types = db.query(ContractType).order_by(ContractType.name).all()
    return templates.TemplateResponse("contracts/types_list.html", {
        "request": request,
        "types": types,
        "current_user": current_user,
    })


@router.get("/types/new", response_class=HTMLResponse)
async def contract_type_new(
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    return templates.TemplateResponse("contracts/type_form.html", {
        "request": request,
        "ctype": None,
        "current_user": current_user,
        "errors": [],
    })


@router.post("/types/new")
async def contract_type_create(
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    price: float = Form(0.0),
    duration_months: int = Form(12),
    time_from: str = Form("00:00"),
    time_to: str = Form("23:59"),
    is_abo: bool = Form(False),
    is_punktekarte: bool = Form(False),
    punkte_total: int = Form(10),
    vat_rate: float = Form(MWST_NORMAL),
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    ctype = ContractType(
        name=name,
        description=description or None,
        price=price,
        duration_months=duration_months,
        time_from=time_from,
        time_to=time_to,
        is_abo=is_abo,
        is_punktekarte=is_punktekarte,
        punkte_total=punkte_total,
        vat_rate=vat_rate,
    )
    db.add(ctype)
    db.commit()
    return RedirectResponse(url="/contracts/types", status_code=302)


@router.get("/types/{type_id}/edit", response_class=HTMLResponse)
async def contract_type_edit(
    request: Request,
    type_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    ctype = db.query(ContractType).filter(ContractType.id == type_id).first()
    if not ctype:
        raise HTTPException(status_code=404, detail="Vertragsart nicht gefunden")
    return templates.TemplateResponse("contracts/type_form.html", {
        "request": request,
        "ctype": ctype,
        "current_user": current_user,
        "errors": [],
    })


@router.post("/types/{type_id}/edit")
async def contract_type_update(
    request: Request,
    type_id: int,
    name: str = Form(...),
    description: str = Form(""),
    price: float = Form(0.0),
    duration_months: int = Form(12),
    time_from: str = Form("00:00"),
    time_to: str = Form("23:59"),
    is_abo: bool = Form(False),
    is_punktekarte: bool = Form(False),
    punkte_total: int = Form(10),
    vat_rate: float = Form(MWST_NORMAL),
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    ctype = db.query(ContractType).filter(ContractType.id == type_id).first()
    if not ctype:
        raise HTTPException(status_code=404, detail="Vertragsart nicht gefunden")
    ctype.name = name
    ctype.description = description or None
    ctype.price = price
    ctype.duration_months = duration_months
    ctype.time_from = time_from
    ctype.time_to = time_to
    ctype.is_abo = is_abo
    ctype.is_punktekarte = is_punktekarte
    ctype.punkte_total = punkte_total
    ctype.vat_rate = vat_rate
    db.commit()
    return RedirectResponse(url="/contracts/types", status_code=302)


# ---- Member Contracts (Mitgliederverträge) ----

@router.get("/", response_class=HTMLResponse)
async def contracts_list(
    request: Request,
    search: str = Query(default=""),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    query = db.query(MemberContract).join(Member, Member.id == MemberContract.member_id)
    if search:
        like = f"%{search}%"
        query = query.filter(
            (Member.nachname.ilike(like)) | (Member.vorname.ilike(like))
        )
    contracts = query.order_by(MemberContract.start_date.desc()).limit(100).all()
    return templates.TemplateResponse("contracts/list.html", {
        "request": request,
        "contracts": contracts,
        "search": search,
        "current_user": current_user,
        "today": date.today(),
    })


@router.get("/new", response_class=HTMLResponse)
async def contract_new(
    request: Request,
    member_id: int = Query(default=0),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    members = db.query(Member).filter(Member.is_active == True).order_by(Member.nachname).all()
    types = db.query(ContractType).filter(ContractType.is_active == True).order_by(ContractType.name).all()
    selected_member = None
    if member_id:
        selected_member = db.query(Member).filter(Member.id == member_id).first()
    return templates.TemplateResponse("contracts/form.html", {
        "request": request,
        "contract": None,
        "members": members,
        "types": types,
        "selected_member": selected_member,
        "current_user": current_user,
    })


def _add_months(d, months):
    """Addiert Monate zu einem Datum."""
    import calendar
    month = d.month - 1 + months
    year = d.year + month // 12
    month = month % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _get_next_invoice_nr(db: Session) -> str:
    """Naechste fortlaufende Rechnungsnummer im Format YYYY-NNNN."""
    from datetime import datetime
    year = datetime.now().year
    all_invoices = db.query(Invoice).filter(
        Invoice.invoice_nr.like(f"{year}-%")
    ).all()
    max_num = 0
    for inv in all_invoices:
        try:
            num = int(inv.invoice_nr.split("-")[1])
            if num > max_num:
                max_num = num
        except Exception:
            pass
    return f"{year}-{max_num + 1:04d}"


def _create_invoices_for_contract(db: Session, contract: MemberContract, ctype: ContractType,
                                  installment_count: int = 1):
    """Erstellt Rechnung(en) fuer einen Vertrag. Bei Ratenzahlung mehrere Rechnungen."""
    from datetime import datetime
    member = db.query(Member).filter(Member.id == contract.member_id).first()
    total_price = ctype.price or 0.0
    vat_rate = (ctype.vat_rate if ctype.vat_rate is not None else MWST_NORMAL)

    if installment_count <= 1:
        installment_count = 1
    rate_amount = round(total_price / installment_count, 2)

    # Basis-Rechnungsnummer holen und dann hochzaehlen
    base_nr = _get_next_invoice_nr(db)
    year = datetime.now().year
    try:
        base_num = int(base_nr.split("-")[1])
    except Exception:
        base_num = 1

    invoices_created = []
    for i in range(installment_count):
        # Bei Raten: gestaffelte Faelligkeitsdaten (monatlich)
        if installment_count > 1:
            due = _add_months(contract.start_date, i)
            amount = rate_amount
            # Letzte Rate: Restbetrag (Rundungsdifferenz)
            if i == installment_count - 1:
                already = rate_amount * (installment_count - 1)
                amount = round(total_price - already, 2)
            description = f"{ctype.name} - Rate {i + 1}/{installment_count}"
        else:
            due = contract.start_date + timedelta(days=30)
            amount = total_price
            description = ctype.name

        # Netto/MwSt berechnen (Brutto-inkl. Methode CH)
        netto = round(amount / (1 + vat_rate / 100), 2)
        mwst = round(amount - netto, 2)

        inv_nr = f"{year}-{base_num + i:04d}"

        # Referenz fuer die QR-Rechnung (QRR bei QR-IBAN, sonst RF-Referenz).
        # Ohne konfigurierte IBAN: bisherige interne Referenz.
        from app.services.qr_rechnung import zahlungsreferenz
        payment_ref = zahlungsreferenz(inv_nr)
        if not payment_ref:
            ref_base = inv_nr.replace("-", "")
            if member and member.kundennummer:
                payment_ref = f"{member.kundennummer}{ref_base}"
            else:
                payment_ref = ref_base

        invoice = Invoice(
            member_id=contract.member_id,
            invoice_nr=inv_nr,
            date=date.today(),
            due_date=due,
            items=[{
                "description": description,
                "quantity": 1,
                "unit_price": amount,
                "vat_rate": vat_rate,
            }],
            subtotal=netto,
            vat_amount=mwst,
            total=amount,
            paid_amount=0.0,
            status="sent",
            payment_reference=payment_ref,
            notes=f"Vertrag #{contract.id}"
                  + (f" - Rate {i + 1}/{installment_count}" if installment_count > 1 else ""),
        )
        db.add(invoice)
        invoices_created.append(invoice)

    db.flush()
    return invoices_created


@router.post("/new")
async def contract_create(
    request: Request,
    member_id: int = Form(...),
    contract_type_id: int = Form(...),
    start_date: str = Form(...),
    end_date: str = Form(""),
    paused_from: str = Form(""),
    paused_to: str = Form(""),
    notes: str = Form(""),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    ctype = db.query(ContractType).filter(ContractType.id == contract_type_id).first()
    member = db.query(Member).filter(Member.id == member_id).first()

    start = date.fromisoformat(start_date)
    end = None
    if end_date:
        end = date.fromisoformat(end_date)
    elif ctype and ctype.duration_months:
        end = _add_months(start, ctype.duration_months)

    pf = date.fromisoformat(paused_from) if paused_from else None
    pt = date.fromisoformat(paused_to) if paused_to else None

    contract = MemberContract(
        member_id=member_id,
        contract_type_id=contract_type_id,
        start_date=start,
        end_date=end,
        paused_from=pf,
        paused_to=pt,
        notes=notes or None,
    )
    db.add(contract)
    db.commit()
    db.refresh(contract)

    # → Weiter zur Zahlungsseite
    return templates.TemplateResponse("contracts/payment.html", {
        "request": request,
        "contract": contract,
        "member": member,
        "ctype": ctype,
        "current_user": current_user,
    })


@router.post("/{contract_id}/payment")
async def contract_payment(
    request: Request,
    contract_id: int,
    payment_method: str = Form(...),
    installment_count: int = Form(1),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    """Zahlungsmethode festlegen und ggf. Rechnungen generieren."""
    contract = db.query(MemberContract).filter(MemberContract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Vertrag nicht gefunden")

    ctype = db.query(ContractType).filter(ContractType.id == contract.contract_type_id).first()
    member = db.query(Member).filter(Member.id == contract.member_id).first()

    contract.payment_method = payment_method
    contract.installment_count = installment_count if payment_method == "ratenzahlung" else 1

    invoices_created = []

    if payment_method in ("rechnung", "ratenzahlung"):
        # Automatisch Rechnung(en) erstellen
        count = installment_count if payment_method == "ratenzahlung" else 1
        invoices_created = _create_invoices_for_contract(db, contract, ctype, count)

    db.commit()

    if payment_method == "bar":
        # Bar bezahlt → Direkt als erledigt
        return templates.TemplateResponse("contracts/payment_done.html", {
            "request": request,
            "contract": contract,
            "member": member,
            "ctype": ctype,
            "payment_method": "Bar",
            "invoices": [],
            "current_user": current_user,
        })
    elif payment_method == "karte":
        return templates.TemplateResponse("contracts/payment_done.html", {
            "request": request,
            "contract": contract,
            "member": member,
            "ctype": ctype,
            "payment_method": "Karte",
            "invoices": [],
            "current_user": current_user,
        })
    else:
        # Rechnung / Ratenzahlung → zeige erstellte Rechnungen
        return templates.TemplateResponse("contracts/payment_done.html", {
            "request": request,
            "contract": contract,
            "member": member,
            "ctype": ctype,
            "payment_method": "Rechnung" if payment_method == "rechnung" else f"Ratenzahlung ({installment_count}x)",
            "invoices": invoices_created,
            "current_user": current_user,
        })


@router.get("/{contract_id}", response_class=HTMLResponse)
async def contract_detail(
    request: Request,
    contract_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    contract = db.query(MemberContract).filter(MemberContract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Vertrag nicht gefunden")
    return templates.TemplateResponse("contracts/detail.html", {
        "request": request,
        "contract": contract,
        "current_user": current_user,
        "today": date.today(),
    })


@router.get("/{contract_id}/edit", response_class=HTMLResponse)
async def contract_edit(
    request: Request,
    contract_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    contract = db.query(MemberContract).filter(MemberContract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Vertrag nicht gefunden")
    members = db.query(Member).filter(Member.is_active == True).order_by(Member.nachname).all()
    types = db.query(ContractType).filter(ContractType.is_active == True).order_by(ContractType.name).all()
    return templates.TemplateResponse("contracts/form.html", {
        "request": request,
        "contract": contract,
        "members": members,
        "types": types,
        "selected_member": contract.member,
        "current_user": current_user,
    })


@router.post("/{contract_id}/edit")
async def contract_update(
    request: Request,
    contract_id: int,
    member_id: int = Form(...),
    contract_type_id: int = Form(...),
    start_date: str = Form(...),
    end_date: str = Form(""),
    paused_from: str = Form(""),
    paused_to: str = Form(""),
    notes: str = Form(""),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    contract = db.query(MemberContract).filter(MemberContract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Vertrag nicht gefunden")

    contract.member_id = member_id
    contract.contract_type_id = contract_type_id
    contract.start_date = date.fromisoformat(start_date)
    contract.end_date = date.fromisoformat(end_date) if end_date else None
    contract.paused_from = date.fromisoformat(paused_from) if paused_from else None
    contract.paused_to = date.fromisoformat(paused_to) if paused_to else None
    contract.notes = notes or None
    db.commit()
    return RedirectResponse(url=f"/members/{contract.member_id}", status_code=302)


@router.post("/{contract_id}/terminate")
async def contract_terminate(
    contract_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    contract = db.query(MemberContract).filter(MemberContract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Vertrag nicht gefunden")
    contract.is_active = False
    contract.end_date = date.today()
    db.commit()
    return RedirectResponse(url=f"/members/{contract.member_id}", status_code=302)
