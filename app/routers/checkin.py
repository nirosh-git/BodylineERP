from fastapi import APIRouter, Request, Form, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from app.templates_config import get_templates
from sqlalchemy.orm import Session, selectinload
from sqlalchemy import and_, or_
from app.database import get_db
from app.models.member import Member
from app.models.contract import MemberContract, ContractType
from app.models.checkin import CheckIn
from app.models.invoice import Invoice
import re

from app import config
from app.auth import get_current_user_optional, require_empfang, require_buero
from app.models.user import KioskGeraet
from app.services import kiosk
from app.config import COOKIE_SECURE
from datetime import datetime, date, time, timedelta
from typing import Optional
from app.services.checkin_vertrag import sortiert

router = APIRouter(prefix="/checkin", tags=["checkin"])
templates = get_templates()


OFFEN = ("sent", "overdue", "partial")


def faellige_rechnungen(db: Session, member_id: int, stichtag: date | None = None):
    """Offene Rechnungen, deren Fälligkeit vorbei ist (ohne Datum: sofort fällig;
    vom Büro gemahnte Rechnungen gelten immer als fällig)."""
    stichtag = stichtag or date.today()
    return db.query(Invoice).filter(
        Invoice.member_id == member_id,
        Invoice.status.in_(OFFEN),
        or_(Invoice.status == "overdue", Invoice.due_date.is_(None), Invoice.due_date < stichtag),
    ).all()


def faelliger_betrag(db: Session, member_id: int, stichtag: date | None = None) -> float:
    # auf Rappen runden: Float-Reste wie 7e-15 dürfen niemanden sperren
    return round(sum(inv.open_amount for inv in faellige_rechnungen(db, member_id, stichtag)), 2)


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

    # Offene Rechnungen sperren erst, wenn sie fällig sind: Raten mit
    # späterem Fälligkeitsdatum oder eine eben verschickte Rechnung mit
    # 30 Tagen Frist sind kein Grund, jemanden am Eingang abzuweisen.
    open_amount = faelliger_betrag(db, member.id, today)
    result["open_amount"] = open_amount

    if valid_contract:
        result["contract"] = valid_contract
        if open_amount > 0:
            result["status"] = "red"
            # Kein Betrag am Eingang – andere Kunden sehen den Bildschirm
            result["messages"].append("Offene Rechnung")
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
    Am Kiosk wird nur bei «grün» eingecheckt. Lässt der Empfang jemanden
    trotz «rot» hinein (manueller Check-in), wird der Vertrag – falls einer
    gilt – ebenso verknüpft und belastet; ohne gültigen Vertrag bleibt
    contract_id NULL.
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
    """Kiosk am Eingang – nur angemeldet oder auf einem freigeschalteten Gerät."""
    user = kiosk.mitarbeiter(request, db)
    geraet = kiosk.geraet_finden(request, db)
    if not user and not geraet:
        return templates.TemplateResponse("checkin/terminal_gesperrt.html", {
            "request": request,
            "angemeldet": get_current_user_optional(request, db) is not None,
        }, status_code=401)
    present_count = db.query(CheckIn).filter(CheckIn.checkout_time.is_(None)).count()
    return templates.TemplateResponse("checkin/terminal.html", {
        "request": request,
        "present_count": present_count,
        "current_user": user,
        "geraet": geraet,
    })


@router.post("/geraet/freischalten")
def geraet_freischalten(request: Request, name: str = Form("Kiosk"), db: Session = Depends(get_db)):
    """Dieses Gerät dauerhaft als Kiosk freischalten und die Mitarbeiter-
    Anmeldung darauf beenden – am Eingang soll niemand ins ERP gelangen."""
    user = kiosk.mitarbeiter(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Bitte zuerst anmelden.")
    roh = kiosk.geraet_anlegen(db, name, user.username)
    response = RedirectResponse(url="/checkin/terminal", status_code=303)
    kiosk.cookie_setzen(response, roh)
    from app.auth import SESSION_COOKIE
    response.delete_cookie(SESSION_COOKIE, httponly=True, samesite="lax", secure=COOKIE_SECURE)
    return response


@router.post("/geraet/{geraet_id}/sperren")
def geraet_sperren(geraet_id: int, db: Session = Depends(get_db), current_user=Depends(require_buero)):
    g = db.get(KioskGeraet, geraet_id)
    if not g:
        raise HTTPException(status_code=404, detail="Gerät nicht gefunden")
    g.aktiv = False
    db.commit()
    return RedirectResponse(url="/system/#kiosk", status_code=303)


_KARTEN_BARCODE = re.compile(r"^BL(\d{6})$", re.IGNORECASE)


def _mitglied_zum_code(db: Session, code: str):
    """Mitglied zu einem gescannten Code: Kundennummer (Ausweis-QR), Barcode
    «BL000123» (gedruckter Barcode) – aber keine nackte interne ID, sonst
    könnte man am Kiosk einfach 1, 2, 3 … durchprobieren."""
    member = db.query(Member).filter(Member.kundennummer == code, Member.is_active == True).first()
    if member:
        return member
    m = _KARTEN_BARCODE.match(code)
    if m:
        return db.query(Member).filter(Member.id == int(m.group(1)), Member.is_active == True).first()
    return None


def _auschecken(db: Session, checkin: CheckIn) -> None:
    checkin.checkout_time = datetime.now()
    delta = checkin.checkout_time - checkin.checkin_time
    checkin.duration_minutes = delta.total_seconds() / 60
    db.commit()


@router.post("/scan", dependencies=[Depends(kiosk.require_kiosk)])
async def checkin_scan(
    request: Request,
    barcode: str = Form(...),
    db: Session = Depends(get_db)
):
    """Ausweis, QR-Code aus der App oder Kundennummer am Kiosk."""
    barcode = barcode.strip()[:200]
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

    if not member:
        member = _mitglied_zum_code(db, barcode)

    if not member:
        return JSONResponse({
            "status": "red",
            "message": "Mitglied nicht gefunden",
            "member_name": "",
            "photo_url": "",
            "details": [],
        })

    existing = db.query(CheckIn).filter(
        CheckIn.member_id == member.id,
        CheckIn.checkout_time.is_(None)
    ).first()
    photo_url = f"/{member.photo_path}" if member.photo_path else ""
    basis = {"member_id": member.id, "member_name": member.full_name, "photo_url": photo_url,
             "warnings": [], "is_birthday": False, "is_timestop": False,
             "contract_id": None, "contract_name": "", "punkte_verbleibend": None}

    if existing:
        if (datetime.now() - existing.checkin_time).total_seconds() < config.KIOSK_DOPPELSCAN_SEK:
            # Doppelt gelesen oder nochmals gescannt: nicht gleich wieder auschecken
            return JSONResponse({**basis, "status": "green", "action": "bereits",
                                 "messages": ["Sie sind bereits eingecheckt"]})
        _auschecken(db, existing)
        return JSONResponse({**basis, "status": "green", "action": "checkout", "messages": []})

    access = check_member_access(member, db)
    action = "abgewiesen"
    if access["status"] == "green":
        # Nur bei grün: Eintritt erfassen und Punkt abziehen. Bei rot meldet
        # sich die Person am Empfang; dieser kann sie dort manuell einchecken.
        _record_checkin(db, member, access, "barcode")
        action = "checkin"

    return JSONResponse({
        **basis,
        "status": access["status"],
        "action": action,
        "messages": access["messages"],
        "warnings": access["warnings"],
        "offene_rechnung": access["open_amount"] > 0,
        "is_birthday": access["is_birthday"],
        "is_timestop": access["is_timestop"],
        **_contract_json(access),
    })


@router.post("/manuell/{member_id}")
def checkin_manuell(member_id: int, db: Session = Depends(get_db), current_user=Depends(require_empfang)):
    """Empfang: Mitglied ein- oder auschecken (z.B. Ausweis vergessen, oder
    trotz offener Rechnung bewusst einlassen)."""
    member = db.query(Member).filter(Member.id == member_id).first()
    if not member:
        raise HTTPException(status_code=404, detail="Mitglied nicht gefunden")
    existing = db.query(CheckIn).filter(
        CheckIn.member_id == member.id, CheckIn.checkout_time.is_(None)).first()
    if existing:
        _auschecken(db, existing)
        return RedirectResponse(url=f"/members/{member.id}?checkin=aus", status_code=303)
    access = check_member_access(member, db)
    ci = _record_checkin(db, member, access, "empfang")
    ci.notes = f"Manuell durch {current_user.username}" + ("" if access["status"] == "green" else " (trotz rot)")
    db.commit()
    return RedirectResponse(url=f"/members/{member.id}?checkin=ein", status_code=303)


@router.get("/present-count", dependencies=[Depends(kiosk.require_kiosk)])
async def present_count(db: Session = Depends(get_db)):
    """Return JSON with count of currently present members."""
    count = db.query(CheckIn).filter(CheckIn.checkout_time.is_(None)).count()
    return JSONResponse({"count": count})


def _kurzname(member: Member) -> str:
    """«Anna M.» – am Eingang lesen alle mit, der volle Name gehört nicht dorthin."""
    vor = (member.vorname or "").strip()
    nach = (member.nachname or "").strip()
    if vor and nach:
        return f"{vor} {nach[0]}."
    return vor or (nach[:1] + "." if nach else "")


@router.get("/present-list-api", dependencies=[Depends(kiosk.require_kiosk)])
async def present_list_api(db: Session = Depends(get_db)):
    """Wer gerade im Studio ist – für die Leiste am Kiosk (nur Kurzname, kein Foto)."""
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
        result.append({
            "name": _kurzname(member),
            "duration": f"{hours}:{minutes:02d} Std.",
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
