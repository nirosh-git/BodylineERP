from fastapi import FastAPI, Request, Depends
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from app.templates_config import get_templates
from sqlalchemy.orm import Session
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, date
import os
import sys

from app.database import engine, Base, get_db
from app.models import *  # noqa: F401 - import all models for table creation
from app.auth import get_current_user_optional
from app.routers import auth, members, contracts, checkin, invoices, reports, system, finanzen, tarif595, buchhaltung, bank, vertragsdokumente, portal, portal_staff, portal_training, training_staff


def _get_base_dir():
    if getattr(sys, 'frozen', False):
        return sys._MEIPASS
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _get_user_dir():
    """Verzeichnis neben der EXE fuer Benutzerdaten."""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


BASE_DIR = _get_base_dir()
USER_DIR = _get_user_dir()


def _run_auto_checkout() -> int:
    from app.database import SessionLocal
    from app.routers.checkin import auto_checkout_job
    db = SessionLocal()
    try:
        return auto_checkout_job(db)
    finally:
        db.close()


async def auto_checkout_loop():
    """Hintergrund-Task: vergessene Check-outs abschliessen (sofort beim
    Start, danach jede Minute)."""
    while True:
        try:
            count = await asyncio.to_thread(_run_auto_checkout)
            if count:
                print(f"Auto-Checkout: {count} Check-in(s) abgeschlossen")
        except Exception as e:
            print(f"Auto-checkout error: {e}")
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Create all tables
    Base.metadata.create_all(bind=engine)

    # Schema-/Daten-Migrationen (fehlende Spalten, MwSt 2024)
    from app.database import SessionLocal as _Session
    from app.migrations import run_all as run_migrations
    _db = _Session()
    try:
        run_migrations(_db)
        try:
            from app.services.buchhaltung import ensure_setup
            ensure_setup(_db)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Buchhaltung-Setup fehlgeschlagen")
            _db.rollback()
        try:
            from app.services.training import katalog_sicherstellen
            katalog_sicherstellen(_db)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Übungskatalog konnte nicht angelegt werden")
            _db.rollback()
    finally:
        _db.close()

    # Create default admin user if not exists
    from app.database import SessionLocal
    from app.models.user import User
    from app.auth import hash_password

    db = SessionLocal()
    try:
        admin = db.query(User).filter(User.username == "admin").first()
        if not admin:
            admin = User(
                username="admin",
                password_hash=hash_password("admin123"),
                role=2,
                full_name="Administrator",
            )
            db.add(admin)

        empfang = db.query(User).filter(User.username == "empfang").first()
        if not empfang:
            empfang = User(
                username="empfang",
                password_hash=hash_password("empfang123"),
                role=1,
                full_name="Empfang",
            )
            db.add(empfang)

        db.commit()
    finally:
        db.close()

    # Start background auto-checkout task
    task = asyncio.create_task(auto_checkout_loop())

    # Optional: Kontoauszuege per EBICS automatisch abrufen (EBICS_AUTO=1)
    from app.config import EBICS_AUTO
    bank_task = None
    if EBICS_AUTO:
        from app.services.bankabgleich import auto_abruf_loop
        bank_task = asyncio.create_task(auto_abruf_loop())

    yield

    for t in (task, bank_task):
        if t is None:
            continue
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="Bodyline ERP",
    description="Fitness Center Management System",
    version="1.0.0",
    lifespan=lifespan,
)

# Mount static files (aus dem Bundle)
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "app", "static")), name="static")

# Mount uploads (aus dem User-Verzeichnis neben der EXE)
from app.config import UPLOADS_DIR as uploads_dir
app.mount("/uploads", StaticFiles(directory=uploads_dir), name="uploads")

# Templates
templates = get_templates()

# Register routers
app.include_router(auth.router)
app.include_router(members.router)
app.include_router(contracts.router)
app.include_router(checkin.router)
app.include_router(invoices.router)
app.include_router(reports.router)
app.include_router(system.router)
app.include_router(finanzen.router)
app.include_router(tarif595.router)
app.include_router(buchhaltung.router)
app.include_router(bank.router)
app.include_router(vertragsdokumente.router)
app.include_router(portal.router)
app.include_router(portal_staff.router)
app.include_router(portal_training.router)
app.include_router(training_staff.router)


@app.get("/", response_class=HTMLResponse)
async def root(request: Request, db: Session = Depends(get_db)):
    user = get_current_user_optional(request, db)
    if user and user.role >= 1:
        return RedirectResponse(url="/dashboard", status_code=302)
    return RedirectResponse(url="/checkin/terminal", status_code=302)


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request, db: Session = Depends(get_db)):
    user = get_current_user_optional(request, db)
    if not user:
        return RedirectResponse(url="/auth/login", status_code=302)

    from app.models.member import Member
    from app.models.contract import MemberContract
    from app.models.checkin import CheckIn
    from app.models.invoice import Invoice
    from sqlalchemy import func
    from datetime import date, timedelta

    today = date.today()

    total_members = db.query(Member).filter(Member.is_active == True).count()
    present_now = db.query(CheckIn).filter(CheckIn.checkout_time.is_(None)).count()
    checkins_today = db.query(CheckIn).filter(
        func.date(CheckIn.checkin_time) == today.isoformat()
    ).count()

    expiring_contracts = db.query(MemberContract).filter(
        MemberContract.is_active == True,
        MemberContract.end_date >= today,
        MemberContract.end_date <= today + timedelta(days=30),
    ).all()

    open_invoices_count = db.query(Invoice).filter(
        Invoice.status.in_(["sent", "overdue", "partial"])
    ).count()

    open_invoices_amount = db.query(
        func.sum(Invoice.total - Invoice.paid_amount)
    ).filter(
        Invoice.status.in_(["sent", "overdue", "partial"])
    ).scalar() or 0.0

    recent_checkins = db.query(CheckIn).order_by(
        CheckIn.checkin_time.desc()
    ).limit(10).all()

    # ── Zusätzliche Live-Daten für "Heute" ──
    from datetime import datetime as _dt
    from app.models.invoice import Payment

    present_list = db.query(CheckIn).filter(
        CheckIn.checkout_time.is_(None)
    ).order_by(CheckIn.checkin_time.desc()).all()

    # Check-ins pro Stunde heute (06–22 Uhr) für das Balkendiagramm
    todays = db.query(CheckIn.checkin_time).filter(
        func.date(CheckIn.checkin_time) == today.isoformat()
    ).all()
    hours = list(range(6, 23))
    per_hour = {h: 0 for h in hours}
    for (ts,) in todays:
        if ts and ts.hour in per_hour:
            per_hour[ts.hour] += 1
    hourly = [{"h": h, "n": per_hour[h]} for h in hours]
    hourly_max = max([x["n"] for x in hourly] + [1])

    payments_today = db.query(Payment).filter(Payment.date == today).all()
    revenue_today = sum((pm.amount or 0.0) for pm in payments_today)

    birthdays = [
        m for m in db.query(Member).filter(Member.is_active == True, Member.geburtsdatum.isnot(None)).all()
        if m.geburtsdatum.month == today.month and m.geburtsdatum.day == today.day
    ]

    month_start = today.replace(day=1)
    new_members_month = db.query(Member).filter(
        Member.is_active == True, func.date(Member.created_at) >= month_start.isoformat()
    ).count()

    hour_now = _dt.now().hour
    greeting = "Guten Morgen" if hour_now < 11 else ("Guten Tag" if hour_now < 17 else "Guten Abend")

    return templates.TemplateResponse("dashboard.html", {
        "present_list": present_list,
        "hourly": hourly,
        "hourly_max": hourly_max,
        "hour_now": hour_now,
        "revenue_today": revenue_today,
        "payments_today": len(payments_today),
        "birthdays": birthdays,
        "new_members_month": new_members_month,
        "greeting": greeting,
        "now": _dt.now(),
        "request": request,
        "current_user": user,
        "total_members": total_members,
        "present_now": present_now,
        "checkins_today": checkins_today,
        "expiring_contracts": expiring_contracts,
        "open_invoices_count": open_invoices_count,
        "open_invoices_amount": open_invoices_amount,
        "recent_checkins": recent_checkins,
        "today": today,
    })
