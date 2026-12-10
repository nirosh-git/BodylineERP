from fastapi import APIRouter, Request, Form, Depends, HTTPException, UploadFile, File, Query
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, FileResponse
from app.templates_config import get_templates
from sqlalchemy.orm import Session
from sqlalchemy import or_, func as sqlfunc
from app.database import get_db
from app.models.member import Member, Category
from app.models.contract import MemberContract
from app.models.invoice import Invoice
from app.models.checkin import CheckIn
from app.auth import require_empfang, get_current_user_optional
import os
import base64
import uuid
from datetime import date, datetime
from typing import Optional

router = APIRouter(prefix="/members", tags=["members"])
templates = get_templates()

import sys

def _get_user_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

UPLOAD_DIR = os.path.join(
    os.environ.get("BODYLINE_UPLOADS_DIR", os.path.join(_get_user_dir(), "uploads")),
    "photos"
)
os.makedirs(UPLOAD_DIR, exist_ok=True)


def _next_kundennummer(db: Session) -> str:
    """Auto-generate next kundennummer (5-digit, starting at 10001)."""
    result = db.query(sqlfunc.max(Member.kundennummer)).scalar()
    if result and result.isdigit():
        return str(int(result) + 1)
    return "10001"


@router.get("/", response_class=HTMLResponse)
async def members_list(
    request: Request,
    search: str = Query(default=""),
    page: int = Query(default=1),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    query = db.query(Member)
    if search:
        like = f"%{search}%"
        query = query.filter(
            or_(
                Member.nachname.ilike(like),
                Member.vorname.ilike(like),
                Member.kundennummer.ilike(like),
                Member.email.ilike(like),
                Member.mobile.ilike(like),
                Member.telefon_privat.ilike(like),
                Member.ort.ilike(like),
                Member.strasse.ilike(like),
            )
        )
    total = query.count()
    per_page = 25
    members = query.order_by(Member.nachname).offset((page - 1) * per_page).limit(per_page).all()
    return templates.TemplateResponse("members/list.html", {
        "request": request,
        "members": members,
        "search": search,
        "page": page,
        "total": total,
        "per_page": per_page,
        "pages": (total + per_page - 1) // per_page,
        "current_user": current_user,
    })


@router.get("/new", response_class=HTMLResponse)
async def member_new(
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    categories = db.query(Category).order_by(Category.name).all()
    next_knr = _next_kundennummer(db)
    return templates.TemplateResponse("members/form.html", {
        "request": request,
        "member": None,
        "categories": categories,
        "current_user": current_user,
        "errors": [],
        "next_kundennummer": next_knr,
    })


@router.post("/new")
async def member_create(
    request: Request,
    nachname: str = Form(...),
    vorname: str = Form(""),
    firma: str = Form(""),
    anrede: str = Form(""),
    zusatz: str = Form(""),
    kundennummer: str = Form(""),
    strasse: str = Form(""),
    hausnr: str = Form(""),
    land: str = Form("CH"),
    plz: str = Form(""),
    ort: str = Form(""),
    telefon_privat: str = Form(""),
    telefon_geschaeft: str = Form(""),
    mobile: str = Form(""),
    email: str = Form(""),
    geburtsdatum: str = Form(""),
    notizen: str = Form(""),
    is_kunde: bool = Form(False),
    photo_data: str = Form(""),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    photo_path = None
    if photo_data and photo_data.startswith("data:image"):
        try:
            header, data = photo_data.split(",", 1)
            img_bytes = base64.b64decode(data)
            filename = f"{uuid.uuid4()}.jpg"
            filepath = os.path.join(UPLOAD_DIR, filename)
            with open(filepath, "wb") as f:
                f.write(img_bytes)
            photo_path = f"uploads/photos/{filename}"
        except Exception:
            pass

    geb = None
    if geburtsdatum:
        try:
            geb = date.fromisoformat(geburtsdatum)
        except ValueError:
            pass

    # Auto-generate kundennummer if not provided
    if not kundennummer or not kundennummer.strip():
        kundennummer = _next_kundennummer(db)
    else:
        kundennummer = kundennummer.strip()

    member = Member(
        nachname=nachname,
        vorname=vorname or None,
        firma=firma or None,
        anrede=anrede or None,
        zusatz=zusatz or None,
        kundennummer=kundennummer,
        strasse=strasse or None,
        hausnr=hausnr or None,
        land=land or "CH",
        plz=plz or None,
        ort=ort or None,
        telefon_privat=telefon_privat or None,
        telefon_geschaeft=telefon_geschaeft or None,
        mobile=mobile or None,
        email=email or None,
        geburtsdatum=geb,
        notizen=notizen or None,
        is_kunde=is_kunde,
        photo_path=photo_path,
    )
    db.add(member)
    db.commit()
    db.refresh(member)
    return RedirectResponse(url=f"/members/{member.id}", status_code=302)


@router.get("/{member_id}", response_class=HTMLResponse)
async def member_detail(
    request: Request,
    member_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    member = db.query(Member).filter(Member.id == member_id).first()
    if not member:
        raise HTTPException(status_code=404, detail="Mitglied nicht gefunden")

    contracts = db.query(MemberContract).filter(
        MemberContract.member_id == member_id
    ).order_by(MemberContract.start_date.desc()).all()

    invoices = db.query(Invoice).filter(
        Invoice.member_id == member_id
    ).order_by(Invoice.date.desc()).all()

    open_amount = sum(inv.open_amount for inv in invoices)

    return templates.TemplateResponse("members/detail.html", {
        "request": request,
        "member": member,
        "contracts": contracts,
        "invoices": invoices,
        "open_amount": open_amount,
        "current_user": current_user,
        "today": date.today(),
    })


@router.get("/{member_id}/edit", response_class=HTMLResponse)
async def member_edit(
    request: Request,
    member_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    member = db.query(Member).filter(Member.id == member_id).first()
    if not member:
        raise HTTPException(status_code=404, detail="Mitglied nicht gefunden")
    categories = db.query(Category).order_by(Category.name).all()
    return templates.TemplateResponse("members/form.html", {
        "request": request,
        "member": member,
        "categories": categories,
        "current_user": current_user,
        "errors": [],
        "next_kundennummer": member.kundennummer or _next_kundennummer(db),
    })


@router.post("/{member_id}/edit")
async def member_update(
    request: Request,
    member_id: int,
    nachname: str = Form(...),
    vorname: str = Form(""),
    firma: str = Form(""),
    anrede: str = Form(""),
    zusatz: str = Form(""),
    kundennummer: str = Form(""),
    strasse: str = Form(""),
    hausnr: str = Form(""),
    land: str = Form("CH"),
    plz: str = Form(""),
    ort: str = Form(""),
    telefon_privat: str = Form(""),
    telefon_geschaeft: str = Form(""),
    mobile: str = Form(""),
    email: str = Form(""),
    geburtsdatum: str = Form(""),
    notizen: str = Form(""),
    is_kunde: bool = Form(False),
    photo_data: str = Form(""),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    member = db.query(Member).filter(Member.id == member_id).first()
    if not member:
        raise HTTPException(status_code=404, detail="Mitglied nicht gefunden")

    if photo_data and photo_data.startswith("data:image"):
        try:
            header, data = photo_data.split(",", 1)
            img_bytes = base64.b64decode(data)
            filename = f"{uuid.uuid4()}.jpg"
            filepath = os.path.join(UPLOAD_DIR, filename)
            with open(filepath, "wb") as f:
                f.write(img_bytes)
            member.photo_path = f"uploads/photos/{filename}"
        except Exception:
            pass

    geb = None
    if geburtsdatum:
        try:
            geb = date.fromisoformat(geburtsdatum)
        except ValueError:
            pass

    member.nachname = nachname
    member.vorname = vorname or None
    member.firma = firma or None
    member.anrede = anrede or None
    member.zusatz = zusatz or None
    member.kundennummer = kundennummer.strip() if kundennummer.strip() else member.kundennummer
    member.strasse = strasse or None
    member.hausnr = hausnr or None
    member.land = land or "CH"
    member.plz = plz or None
    member.ort = ort or None
    member.telefon_privat = telefon_privat or None
    member.telefon_geschaeft = telefon_geschaeft or None
    member.mobile = mobile or None
    member.email = email or None
    member.geburtsdatum = geb
    member.notizen = notizen or None
    member.is_kunde = is_kunde
    member.updated_at = datetime.now()

    db.commit()
    return RedirectResponse(url=f"/members/{member_id}", status_code=302)


@router.post("/{member_id}/deactivate")
async def member_deactivate(
    member_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    member = db.query(Member).filter(Member.id == member_id).first()
    if not member:
        raise HTTPException(status_code=404, detail="Mitglied nicht gefunden")
    member.is_active = not member.is_active
    db.commit()
    return RedirectResponse(url=f"/members/{member_id}", status_code=302)


@router.get("/{member_id}/barcode")
async def member_barcode(
    member_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    member = db.query(Member).filter(Member.id == member_id).first()
    if not member:
        raise HTTPException(status_code=404, detail="Mitglied nicht gefunden")

    from app.services.barcode_service import generate_member_barcode
    barcode_path = generate_member_barcode(member_id)
    return FileResponse(barcode_path, media_type="image/png")


@router.get("/{member_id}/card-pdf")
async def member_card_pdf(
    member_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    member = db.query(Member).filter(Member.id == member_id).first()
    if not member:
        raise HTTPException(status_code=404, detail="Mitglied nicht gefunden")

    from app.services.pdf_service import generate_member_card
    pdf_path = generate_member_card(member)
    return FileResponse(pdf_path, media_type="application/pdf", filename=f"ausweis_{member_id}.pdf")


@router.get("/{member_id}/auswertung-pdf")
async def member_auswertung_pdf(
    member_id: int,
    month: int = Query(...),
    year: int = Query(...),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    """Generate monthly attendance report PDF for a member."""
    member = db.query(Member).filter(Member.id == member_id).first()
    if not member:
        raise HTTPException(status_code=404, detail="Mitglied nicht gefunden")

    # Validate month/year
    if not (1 <= month <= 12):
        raise HTTPException(status_code=400, detail="Ungültiger Monat")
    if not (2000 <= year <= 2099):
        raise HTTPException(status_code=400, detail="Ungültiges Jahr")

    import calendar
    _, last_day = calendar.monthrange(year, month)
    date_from = datetime(year, month, 1)
    date_to = datetime(year, month, last_day, 23, 59, 59)

    checkins = db.query(CheckIn).filter(
        CheckIn.member_id == member_id,
        CheckIn.checkin_time >= date_from,
        CheckIn.checkin_time <= date_to,
    ).order_by(CheckIn.checkin_time.asc()).all()

    from app.services.pdf_service import generate_attendance_report
    pdf_path = generate_attendance_report(member, checkins, month, year)

    MONTHS_DE = [
        "", "Januar", "Februar", "Maerz", "April", "Mai", "Juni",
        "Juli", "August", "September", "Oktober", "November", "Dezember"
    ]
    dl_name = f"Auswertung_{member.nachname}_{MONTHS_DE[month]}_{year}.pdf"
    return FileResponse(pdf_path, media_type="application/pdf", filename=dl_name)


@router.get("/api/search")
async def api_search_members(
    q: str = Query(default=""),
    db: Session = Depends(get_db)
):
    """API endpoint for live search (used in checkin terminal)"""
    if len(q) < 2:
        return []
    like = f"%{q}%"
    members = db.query(Member).filter(
        Member.is_active == True,
        or_(
            Member.nachname.ilike(like),
            Member.vorname.ilike(like),
            Member.kundennummer.ilike(like),
        )
    ).limit(10).all()
    return [
        {
            "id": m.id,
            "name": m.full_name,
            "kundennummer": m.kundennummer,
            "photo_path": m.photo_path,
        }
        for m in members
    ]
