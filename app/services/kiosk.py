"""Zugang zum Check-in-Kiosk.

Der Kiosk (Scanner am Eingang) und seine Schnittstellen liefern Namen, Fotos
und Zutrittsstatus und buchen Eintritte ab. Sie sind deshalb nur erreichbar:
  - mit einer gültigen ERP-Anmeldung (jede Rolle, auch «Terminal»), oder
  - von einem Gerät, das ein Mitarbeiter als Kiosk freigeschaltet hat.

Das freigeschaltete Gerät erhält ein zufälliges Cookie (400 Tage gültig);
in der Datenbank liegt nur ein Hash davon. Das Büro kann Geräte sperren.
"""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app import config
from app.auth import get_current_user_optional
from app.database import get_db
from app.models.user import KioskGeraet, User

COOKIE = "bl_kiosk"
COOKIE_TAGE = 400


def _hash(roh: str) -> str:
    return hmac.new(config.SECRET_KEY.encode(), f"kiosk:{roh}".encode(), hashlib.sha256).hexdigest()


def geraet_finden(request: Request, db: Session) -> KioskGeraet | None:
    roh = request.cookies.get(COOKIE)
    if not roh or len(roh) > 100:
        return None
    g = db.query(KioskGeraet).filter(KioskGeraet.token_hash == _hash(roh),
                                     KioskGeraet.aktiv == True).first()  # noqa: E712
    if g:
        jetzt = datetime.now()
        if not g.zuletzt_am or jetzt - g.zuletzt_am > timedelta(hours=1):
            g.zuletzt_am = jetzt
            db.commit()
    return g


def mitarbeiter(request: Request, db: Session) -> User | None:
    """Angemeldeter ERP-Benutzer, der kein Passwort mehr ändern muss."""
    user = get_current_user_optional(request, db)
    if user and not user.muss_passwort_aendern:
        return user
    return None


def kiosk_zugang(request: Request, db: Session) -> bool:
    return mitarbeiter(request, db) is not None or geraet_finden(request, db) is not None


def require_kiosk(request: Request, db: Session = Depends(get_db)) -> None:
    if not kiosk_zugang(request, db):
        raise HTTPException(status_code=401, detail="Dieses Gerät ist nicht als Kiosk freigeschaltet.")


def geraet_anlegen(db: Session, name: str, von: str) -> str:
    roh = secrets.token_urlsafe(32)
    db.add(KioskGeraet(name=(name.strip() or "Kiosk")[:80], token_hash=_hash(roh), erstellt_von=von[:50]))
    db.commit()
    return roh


def cookie_setzen(response, roh: str) -> None:
    response.set_cookie(COOKIE, roh, max_age=COOKIE_TAGE * 86400, httponly=True,
                        samesite="lax", secure=config.COOKIE_SECURE, path="/")
