from datetime import datetime

from fastapi import APIRouter, Request, Form, Depends
from fastapi.responses import HTMLResponse, RedirectResponse
from app.templates_config import get_templates
from sqlalchemy.orm import Session
from app.database import get_db
from app.auth import (
    SESSION_COOKIE, SESSION_MAX_AGE, PASSWORT_SEITE, STANDARD_PASSWOERTER,
    anmelden_pruefen, client_ip, create_session_token, get_current_user_optional,
    login_gesperrt_minuten, login_versuch_merken, passwort_mangel,
)

from app import config
from app.config import COOKIE_SECURE

router = APIRouter(prefix="/auth", tags=["auth"])
templates = get_templates()


def session_cookie_setzen(response, user) -> None:
    response.set_cookie(
        key=SESSION_COOKIE,
        value=create_session_token(user),
        httponly=True,
        max_age=SESSION_MAX_AGE,
        samesite="lax",
        secure=COOKIE_SECURE,
    )


def _fehler(request: Request, text: str, status: int = 401, username: str = ""):
    return templates.TemplateResponse(
        "login.html", {"request": request, "error": text, "username": username}, status_code=status)


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user_optional(request, db)
    if user:
        return RedirectResponse(url="/dashboard" if user.role >= 1 else "/checkin/terminal", status_code=302)
    return templates.TemplateResponse("login.html", {"request": request, "error": None})


@router.post("/login")
def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db)
):
    username = username.strip()
    ip = client_ip(request)
    minuten = login_gesperrt_minuten(db, username, ip)
    if minuten:
        return _fehler(request, f"Zu viele Fehlversuche. Bitte in {minuten} Minute{'n' if minuten > 1 else ''} "
                                "noch einmal versuchen.", 429, username)

    user = anmelden_pruefen(db, username, password)
    if user and password in STANDARD_PASSWOERTER and not config.NUR_LOKAL:
        # Im Netzwerk/in der Cloud kennt jeder die Standard-Passwörter
        login_versuch_merken(db, username, ip, False)
        return _fehler(request, "Dieses Konto hat noch das Standard-Passwort. Das ist nur bei lokalem Betrieb "
                                "erlaubt. Bitte BODYLINE_ADMIN_PASSWORT in der .env setzen und neu starten.",
                       403, username)
    if not user:
        login_versuch_merken(db, username, ip, False)
        return _fehler(request, "Benutzername oder Passwort stimmt nicht.", 401, username)

    login_versuch_merken(db, username, ip, True)
    if passwort_mangel(password, user.username):
        user.muss_passwort_aendern = True
    user.last_login = datetime.now()
    db.commit()

    if user.muss_passwort_aendern:
        ziel = PASSWORT_SEITE
    else:
        ziel = "/dashboard" if user.role >= 1 else "/checkin/terminal"
    response = RedirectResponse(url=ziel, status_code=302)
    session_cookie_setzen(response, user)
    return response


@router.get("/logout")
async def logout():
    response = RedirectResponse(url="/", status_code=302)
    response.delete_cookie(SESSION_COOKIE, httponly=True, samesite="lax", secure=COOKIE_SECURE)
    return response
