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


def _benutzer_sicherstellen() -> None:
    """Erste Benutzer anlegen und Standard-Passwörter entschärfen.

    - Neue Installation: «admin» (Büro) und «empfang». Passwort aus
      BODYLINE_ADMIN_PASSWORT / BODYLINE_EMPFANG_PASSWORT; sonst lokal
      admin123/empfang123, im Netzwerk ein Zufallspasswort (einmal im Log).
    - Bestehende Benutzer mit Standard-Passwort müssen es beim nächsten Login
      ändern. Ist die Umgebungsvariable gesetzt, wird es beim Start ersetzt.
    """
    import logging
    import secrets as _secrets
    from app import config
    from app.auth import hash_password, ist_standard_passwort
    from app.database import SessionLocal
    from app.models.user import User

    log = logging.getLogger("bodyline.auth")
    db = SessionLocal()
    try:
        for name, rolle, voll, std, env_pw, env_name in (
                ("admin", 2, "Administrator", "admin123", config.ADMIN_PASSWORT, "BODYLINE_ADMIN_PASSWORT"),
                ("empfang", 1, "Empfang", "empfang123", config.EMPFANG_PASSWORT, "BODYLINE_EMPFANG_PASSWORT")):
            user = db.query(User).filter(User.username == name).first()
            if not user:
                if env_pw:
                    pw, muss = env_pw, False
                elif config.NUR_LOKAL:
                    pw, muss = std, True
                else:
                    pw, muss = _secrets.token_urlsafe(12), True
                    print(f"Erstes Passwort fuer Benutzer '{name}': {pw}  (beim ersten Login aendern)", flush=True)
                db.add(User(username=name, password_hash=hash_password(pw), role=rolle,
                            full_name=voll, muss_passwort_aendern=muss))
                continue
            if user.is_active and (env_pw or not user.muss_passwort_aendern) and ist_standard_passwort(user):
                if env_pw:
                    user.password_hash = hash_password(env_pw)
                    user.muss_passwort_aendern = False
                    log.warning("Standard-Passwort von '%s' durch %s ersetzt.", user.username, env_name)
                else:
                    user.muss_passwort_aendern = True
                    log.warning("Benutzer '%s' hat noch das Standard-Passwort - muss beim naechsten Login "
                                "geaendert werden.", user.username)
        # Andere Benutzer (selbst angelegt) mit Standard-Passwort ebenfalls markieren
        for user in db.query(User).filter(User.is_active == True,  # noqa: E712
                                          User.username.notin_(("admin", "empfang")),
                                          User.muss_passwort_aendern == False).all():  # noqa: E712
            if ist_standard_passwort(user):
                user.muss_passwort_aendern = True
        db.commit()
    finally:
        db.close()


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

    # Standard-Benutzer anlegen bzw. Standard-Passwörter absichern
    _benutzer_sicherstellen()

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


from fastapi import Depends as _Depends  # noqa: E402
from app.security import CsrfFehler, SicherheitsMiddleware, csrf_fehler_antwort, csrf_pruefen  # noqa: E402

app = FastAPI(
    title="Bodyline ERP",
    description="Fitness Center Management System",
    version="1.0.0",
    lifespan=lifespan,
    # Jede POST/PUT/PATCH/DELETE-Anfrage braucht ein gültiges CSRF-Token
    dependencies=[_Depends(csrf_pruefen)],
)
app.add_middleware(SicherheitsMiddleware)
app.add_exception_handler(CsrfFehler, csrf_fehler_antwort)

# Mount static files (aus dem Bundle)
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "app", "static")), name="static")

# Mitgliederfotos: nicht mehr öffentlich, sondern nur für Mitarbeiter und
# freigeschaltete Kiosk-Geräte (Kunden sehen ihr eigenes Foto über /portal/foto).
from fastapi import HTTPException as _HTTPException  # noqa: E402
from fastapi.responses import FileResponse as _FileResponse  # noqa: E402
from app.services import kiosk as _kiosk  # noqa: E402
from app.services.fotos import foto_datei  # noqa: E402


@app.get("/uploads/photos/{name}")
def mitglied_foto(name: str, request: Request, db: Session = Depends(get_db)):
    if not _kiosk.kiosk_zugang(request, db):
        raise _HTTPException(status_code=401, detail="Bitte anmelden.")
    pfad = foto_datei(name)
    if not pfad:
        raise _HTTPException(status_code=404, detail="Foto nicht gefunden")
    return _FileResponse(pfad, headers={"Cache-Control": "private, max-age=600"})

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
    if user.muss_passwort_aendern:
        return RedirectResponse(url="/system/password", status_code=302)
    if user.role < 1:
        # Terminal-Konto: nur der Kiosk, keine Umsätze und Personendaten
        return RedirectResponse(url="/checkin/terminal", status_code=302)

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

    # Nur fällige Rechnungen zählen (wie am Kiosk): Raten mit späterem
    # Fälligkeitsdatum sind noch nicht «offen» im Sinne von «muss handeln».
    from sqlalchemy import or_
    faellig = (
        Invoice.status.in_(["sent", "overdue", "partial"]),
        or_(Invoice.status == "overdue", Invoice.due_date.is_(None), Invoice.due_date < today),
    )
    open_invoices_count = db.query(Invoice).filter(*faellig).count()

    open_invoices_amount = round(db.query(
        func.sum(Invoice.total - Invoice.paid_amount)
    ).filter(*faellig).scalar() or 0.0, 2)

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
