from fastapi import APIRouter, Request, Form, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from app.templates_config import get_templates
from sqlalchemy.orm import Session, selectinload
from sqlalchemy import and_
from app.database import get_db
from app.models.member import Member
from app.models.contract import MemberContract, ContractType
from app.models.checkin import CheckIn
from app.models.invoice import Invoice
from app.auth import get_current_user_optional, require_empfang
from datetime import datetime, date, time, timedelta
from typing import Optional
from app.services.checkin_vertrag import sortiert

router = APIRouter(prefix="/checkin", tags=["checkin"])
templates = get_templates()


def check_member_access(member: Member, db: Session) -> dict:
    """
    Returns access check result with status (green/red), messages, and details.
    """
    today = date.today()
    now = datetime.now()
    current_time = now.strftime("%H:%M")

    result = {
        "status": "red",
        "member": member,
        "messages": [],
        "warnings": [],
        "contract": None,
        "open_amount": 0.0,
        "is_birthday": False,
        "is_timestop": False,
    }

    # Check birthday
    if member.geburtsdatum and member.geburtsdatum.month == today.month and member.geburtsdatum.day == today.day:
        result["warnings"].append("Herzlichen Glückwunsch zum Geburtstag!")
        result["is_birthday"] = True

    # Get active contracts – in fester Reihenfolge (Zeit-Abo vor Punktekarte,
    # dann der zuerst endende Vertrag; Regel: app/services/checkin_vertrag.py).
    # Der erste gültige Vertrag gewährt den Zutritt, wird beim Check-in als
    # CheckIn.contract_id gespeichert und ist bei Punktekarten auch derjenige,
    # dem der Eintritt abgezogen wird.
    active_contracts = sortiert(db.query(MemberContract).filter(
        MemberContract.member_id == member.id,
        MemberContract.is_active == True,
    ).all())

    valid_contract = None
    for contract in active_contracts:
        if not contract.is_valid:
            continue

        # Check time-stop
        if contract.is_currently_paused:
            result["is_timestop"] = True
            result["messages"].append(f"Vertrag pausiert bis {contract.paused_to}")
            continue

        ctype = contract.contract_type

        # Punktekarte logic
        if ctype and ctype.is_punktekarte:
            pv = contract.punkte_verbleibend
            if pv is None:
                pv = contract.punkte_gesamt
            if pv <= 0:
                result["messages"].append("Punktekarte abgelaufen")
                continue
            # Valid punktekarte — will deduct point on checkin
            valid_contract = contract
            result["messages"].append(f"{pv} Eintritte verbleibend")
            break

        # Check time window
        if ctype:
            try:
                tf_h, tf_m = map(int, ctype.time_from.split(":"))
                tt_h, tt_m = map(int, ctype.time_to.split(":"))
                time_from = time(tf_h, tf_m)
                time_to = time(tt_h, tt_m)
                now_time = now.time().replace(second=0, microsecond=0)
                if not (time_from <= now_time <= time_to):
                    result["messages"].append(
                        f"Zutritt nur von {ctype.time_from} bis {ctype.time_to} Uhr erlaubt"
                    )
                    continue
            except Exception:
                pass

        valid_contract = contract
        break

    # Check open invoices
    open_invoices = db.query(Invoice).filter(
        Invoice.member_id == member.id,
        Invoice.status.in_(["sent", "overdue", "partial"]),
    ).all()
    open_amount = sum(inv.open_amount for inv in open_invoices)
    result["open_amount"] = open_amount

    if valid_contract:
        result["contract"] = valid_contract
        if open_amount > 0:
            result["status"] = "red"
            result["messages"].append(f"Offener Betrag: CHF {open_amount:.2f}")
        else:
            result["status"] = "green"
            if not any("verbleibend" in m for m in result["messages"]):
                result["messages"].append("Bitte eintreten")
    else:
        if not active_contracts:
            result["messages"].append("Kein aktiver Vertrag")
        result["status"] = "red"
        if not result["messages"]:
            result["messages"].append("Bitte wenden Sie sich an einen Mitarbeiter")

    if result["status"] == "red" and not any("Mitarbeiter" in m for m in result["messages"]):
        result["messages"].append("Bitte wenden Sie sich an einen Mitarbeiter")

    return result


def _record_checkin(db: Session, member: Member, access: dict, method: str) -> CheckIn:
    """Check-in erfassen und mit dem Vertrag verknüpfen, der den Zutritt gewährt.

    contract_id = access["contract"] (Auswahl in check_member_access). Bei einer
    Punktekarte wird genau diesem Vertrag ein Eintritt abgezogen – Verknüpfung
    und Abzug betreffen immer denselben Vertrag (Barcode und Namenssuche).
    Zutritt verweigert (kein gültiger Vertrag) → contract_id bleibt NULL.
    Hinweis: ein Check-in wird auch bei Status «rot» erfasst (bestehendes
    Verhalten); bei offenem Betrag ist der Vertrag trotzdem gesetzt, also wird
    auch dann verknüpft und abgezogen.
    """
    contract = access["contract"]
    if contract and contract.contract_type and contract.contract_type.is_punktekarte:
        pv = contract.punkte_verbleibend
        if pv is None:
            pv = contract.punkte_gesamt
        contract.punkte_verbleibend = max(0, pv - 1)
        access["messages"] = [m for m in access["messages"] if "verbleibend" not in m]
        access["messages"].insert(0, f"{contract.punkte_verbleibend} Eintritte verbleibend")
    checkin = CheckIn(member_id=member.id, method=method,
                      contract_id=contract.id if contract else None)
    db.add(checkin)
    db.commit()
    return checkin


def _contract_json(access: dict) -> dict:
    """Vertragsangaben für die Kiosk-Antwort (Name, Rest-Eintritte)."""
    c = access["contract"]
    ct = c.contract_type if c else None
    return {
        "contract_id": c.id if c else None,
        "contract_name": ct.name if ct else "",
        "punkte_verbleibend": (c.punkte_verbleibend if c.punkte_verbleibend is not None else c.punkte_gesamt)
        if ct and ct.is_punktekarte else None,
    }


@router.get("/terminal", response_class=HTMLResponse)
async def checkin_terminal(request: Request, db: Session = Depends(get_db)):
    """Public check-in terminal - no login required"""
    present_count = db.query(CheckIn).filter(CheckIn.checkout_time.is_(None)).count()
    return templates.TemplateResponse("checkin/terminal.html", {
        "request": request,
        "present_count": present_count,
        "current_user": get_current_user_optional(request, db),
    })


@router.post("/scan")
async def checkin_scan(
    request: Request,
    barcode: str = Form(...),
    db: Session = Depends(get_db)
):
    """Process barcode scan or manual ID entry"""
    barcode = barcode.strip()
    if not barcode:
        return JSONResponse({"status": "error", "message": "Kein Barcode eingegeben"})

    # QR-Ausweis aus dem Kundenportal (BL1.<id>.<version>.<signatur>)
    from app.services.portal_auth import qr_lesen, QR_PREFIX
    member = None
    qr = qr_lesen(barcode)
    if qr:
        member = db.query(Member).filter(Member.id == qr[0], Member.is_active == True).first()
        if member and (member.qr_version or 1) != qr[1]:
            return JSONResponse({
                "status": "red",
                "message": "Dieser QR-Ausweis wurde ersetzt. Bitte den aktuellen Ausweis in der App zeigen.",
                "member_name": member.full_name, "photo_url": "", "details": [],
            })
    elif barcode.upper().startswith(QR_PREFIX + "."):
        return JSONResponse({"status": "red", "message": "QR-Code ungültig",
                             "member_name": "", "photo_url": "", "details": []})

    # Try to find member by kundennummer first
    if not member:
        member = db.query(Member).filter(
            Member.kundennummer == barcode, Member.is_active == True
        ).first()

    # Try by member id as fallback
    if not member:
        try:
            mid = int(barcode)
            member = db.query(Member).filter(Member.id == mid, Member.is_active == True).first()
        except ValueError:
            pass

    if not member:
        return JSONResponse({
            "status": "red",
            "message": "Mitglied nicht gefunden",
            "member_name": "",
            "photo_url": "",
            "details": [],
        })

    access = check_member_access(member, db)

    # Record check-in or check-out
    existing = db.query(CheckIn).filter(
        CheckIn.member_id == member.id,
        CheckIn.checkout_time.is_(None)
    ).first()

    action = "checkin"
    if existing:
        # Checkout
        existing.checkout_time = datetime.now()
        delta = existing.checkout_time - existing.checkin_time
        existing.duration_minutes = delta.total_seconds() / 60
        db.commit()
        action = "checkout"
    else:
        _record_checkin(db, member, access, "barcode")

    photo_url = ""
    if member.photo_path:
        photo_url = f"/{member.photo_path}"

    return JSONResponse({
        "status": access["status"],
        "action": action,
        "member_id": member.id,
        "member_name": member.full_name,
        "photo_url": photo_url,
        "messages": access["messages"],
        "warnings": access["warnings"],
        "open_amount": access["open_amount"],
        "is_birthday": access["is_birthday"],
        "is_timestop": access["is_timestop"],
        **_contract_json(access),
    })


@router.post("/scan-by-name")
async def checkin_by_name(
    request: Request,
    member_id: int = Form(...),
    db: Session = Depends(get_db)
):
    """Manual check-in by selecting member from search"""
    member = db.query(Member).filter(Member.id == member_id, Member.is_active == True).first()
    if not member:
        return JSONResponse({"status": "error", "message": "Mitglied nicht gefunden"})

    access = check_member_access(member, db)

    existing = db.query(CheckIn).filter(
        CheckIn.member_id == member.id,
        CheckIn.checkout_time.is_(None)
    ).first()

    action = "checkin"
    if existing:
        existing.checkout_time = datetime.now()
        delta = existing.checkout_time - existing.checkin_time
        existing.duration_minutes = delta.total_seconds() / 60
        db.commit()
        action = "checkout"
    else:
        _record_checkin(db, member, access, "name_search")

    photo_url = f"/{member.photo_path}" if member.photo_path else ""

    return JSONResponse({
        "status": access["status"],
        "action": action,
        "member_id": member.id,
        "member_name": member.full_name,
        "photo_url": photo_url,
        "messages": access["messages"],
        "warnings": access["warnings"],
        "open_amount": access["open_amount"],
        "is_birthday": access["is_birthday"],
        "is_timestop": access["is_timestop"],
        **_contract_json(access),
    })


@router.get("/present-count")
async def present_count(db: Session = Depends(get_db)):
    """Return JSON with count of currently present members."""
    count = db.query(CheckIn).filter(CheckIn.checkout_time.is_(None)).count()
    return JSONResponse({"count": count})


@router.get("/present-list-api")
async def present_list_api(db: Session = Depends(get_db)):
    """Return JSON list of currently present members."""
    present = db.query(CheckIn).filter(
        CheckIn.checkout_time.is_(None)
    ).order_by(CheckIn.checkin_time.desc()).all()

    now = datetime.now()
    result = []
    for ci in present:
        member = ci.member
        if not member:
            continue
        delta = now - ci.checkin_time
        hours = int(delta.total_seconds() // 3600)
        minutes = int((delta.total_seconds() % 3600) // 60)
        duration_str = f"{hours}:{minutes:02d} Std."
        result.append({
            "member_id": member.id,
            "name": member.full_name,
            "photo_url": f"/{member.photo_path}" if member.photo_path else "",
            "checkin_time": ci.checkin_time.isoformat(),
            "duration": duration_str,
        })
    return JSONResponse(result)


@router.get("/present", response_class=HTMLResponse)
async def present_members(
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    """Who is currently present"""
    present = db.query(CheckIn).filter(
        CheckIn.checkout_time.is_(None)
    ).options(selectinload(CheckIn.contract).selectinload(MemberContract.contract_type)) \
        .order_by(CheckIn.checkin_time.desc()).all()

    return templates.TemplateResponse("checkin/present.html", {
        "request": request,
        "present": present,
        "current_user": current_user,
        "now": datetime.now(),
    })


@router.post("/manual-checkout/{checkin_id}")
async def manual_checkout(
    checkin_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    checkin = db.query(CheckIn).filter(CheckIn.id == checkin_id).first()
    if not checkin:
        raise HTTPException(status_code=404, detail="Check-in nicht gefunden")
    checkin.checkout_time = datetime.now()
    delta = checkin.checkout_time - checkin.checkin_time
    checkin.duration_minutes = delta.total_seconds() / 60
    db.commit()
    return RedirectResponse(url="/checkin/present", status_code=302)


@router.get("/history", response_class=HTMLResponse)
async def checkin_history(
    request: Request,
    member_id: int = Query(default=0),
    contract_id: int = Query(default=0),
    date_from: str = Query(default=""),
    date_to: str = Query(default=""),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    query = db.query(CheckIn)
    if member_id:
        query = query.filter(CheckIn.member_id == member_id)
    if contract_id:
        query = query.filter(CheckIn.contract_id == contract_id)
    if date_from:
        query = query.filter(CheckIn.checkin_time >= datetime.fromisoformat(date_from))
    if date_to:
        dt = datetime.fromisoformat(date_to) + timedelta(days=1)
        query = query.filter(CheckIn.checkin_time < dt)
    checkins = query.options(selectinload(CheckIn.contract).selectinload(MemberContract.contract_type)) \
        .order_by(CheckIn.checkin_time.desc()).limit(500).all()

    return templates.TemplateResponse("checkin/history.html", {
        "request": request,
        "checkins": checkins,
        "current_user": current_user,
        "member_id": member_id,
        "contract_id": contract_id,
        "date_from": date_from,
        "date_to": date_to,
    })


def auto_checkout_job(db: Session) -> int:
    """Pflichtenheft 2.5.2: vergessene Check-outs pauschal abschliessen.

    Ein offener Check-in gilt als vergessen, wenn er älter als
    AUTO_CHECKOUT_NACH_MIN ist oder von einem früheren Tag stammt. Der
    Check-out wird dann auf genau Check-in + AUTO_CHECKOUT_DAUER_MIN gesetzt
    (nicht auf "jetzt"), damit die Aufenthaltsdauer stimmt.
    """
    from sqlalchemy import or_
    from app.config import AUTO_CHECKOUT_DAUER_MIN, AUTO_CHECKOUT_NACH_MIN

    now = datetime.now()
    cutoff = now - timedelta(minutes=AUTO_CHECKOUT_NACH_MIN)
    start_of_today = datetime.combine(now.date(), time.min)
    stale = db.query(CheckIn).filter(
        CheckIn.checkout_time.is_(None),
        or_(CheckIn.checkin_time < cutoff, CheckIn.checkin_time < start_of_today),
    ).all()
    for checkin in stale:
        checkin.checkout_time = checkin.checkin_time + timedelta(minutes=AUTO_CHECKOUT_DAUER_MIN)
        checkin.duration_minutes = float(AUTO_CHECKOUT_DAUER_MIN)
        checkin.notes = f"Auto-Checkout ({AUTO_CHECKOUT_DAUER_MIN} Min pauschal)"
    if stale:
        db.commit()
    return len(stale)
