from datetime import datetime, timedelta
import hashlib
import math

from fastapi import Request, HTTPException, Depends
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.user import User, LoginVersuch
import bcrypt
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from app.config import SECRET_KEY

SESSION_COOKIE = "bodyline_session"
SESSION_MAX_AGE = 3600 * 8  # 8 hours

serializer = URLSafeTimedSerializer(SECRET_KEY)

# ── Passwort-Regeln ─────────────────────────────────────────────────────────
PASSWORT_MIN = 10
STANDARD_PASSWOERTER = ("admin123", "empfang123")
_SCHWACH = set(STANDARD_PASSWOERTER) | {
    "passwort", "password", "passwort1", "password1", "passwort123", "password123",
    "123456", "1234567", "12345678", "123456789", "1234567890", "0123456789",
    "qwertz", "qwerty", "qwertzuiop", "qwertyuiop", "asdfghjkl", "abc123", "abcdefgh",
    "admin", "administrator", "empfang", "bodyline", "bodyline1", "bodyline123",
    "fitness", "fitness123", "fitnesscenter", "langnau", "willkommen", "hallo123",
}

# ── Sperre nach Fehlversuchen ───────────────────────────────────────────────
SPERR_FENSTER = timedelta(minutes=15)
MAX_FEHL_BENUTZER_IP = 5   # gleicher Benutzername vom gleichen Gerät
MAX_FEHL_IP = 20           # ein Gerät probiert viele Benutzernamen
MAX_FEHL_BENUTZER = 50     # verteilter Angriff auf einen Benutzernamen

# Vergleichs-Hash, damit unbekannte Benutzernamen gleich lange brauchen
_DUMMY_HASH = bcrypt.hashpw(b"bodyline-dummy", bcrypt.gensalt()).decode()


def hash_password(password: str) -> str:
    """Passwort mit bcrypt hashen."""
    pwd_bytes = password.encode("utf-8")
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(pwd_bytes, salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Passwort gegen bcrypt-Hash prüfen."""
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"),
            hashed_password.encode("utf-8")
        )
    except Exception:
        return False


def ist_standard_passwort(user: User) -> bool:
    return any(verify_password(p, user.password_hash) for p in STANDARD_PASSWOERTER)


def passwort_mangel(passwort: str, username: str = "") -> str | None:
    """Fehlertext, wenn das Passwort zu schwach ist – sonst None."""
    pw = passwort or ""
    if len(pw) < PASSWORT_MIN:
        return f"Das Passwort braucht mindestens {PASSWORT_MIN} Zeichen."
    klein = pw.lower()
    if klein in _SCHWACH or klein.rstrip("0123456789!.?") in _SCHWACH:
        return "Dieses Passwort ist zu bekannt. Bitte ein eigenes wählen."
    if len(set(pw)) < 4:
        return "Das Passwort ist zu einfach (zu wenige verschiedene Zeichen)."
    if username and len(username) >= 3 and username.lower() in klein:
        return "Das Passwort darf den Benutzernamen nicht enthalten."
    return None


# ── Sitzung ─────────────────────────────────────────────────────────────────
def _pw_kennung(password_hash: str) -> str:
    """Kurzer Fingerabdruck des Passwort-Hashes: ändert sich das Passwort,
    werden alle bestehenden Sitzungen dieses Benutzers ungültig."""
    return hashlib.sha256(f"{SECRET_KEY}:{password_hash}".encode()).hexdigest()[:16]


def create_session_token(user: User) -> str:
    return serializer.dumps({"user_id": user.id, "pv": _pw_kennung(user.password_hash)})


def decode_session_token(token: str) -> dict | None:
    try:
        data = serializer.loads(token, max_age=SESSION_MAX_AGE)
        return data
    except (BadSignature, SignatureExpired):
        return None


def get_current_user_optional(request: Request, db: Session = Depends(get_db)) -> User | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    data = decode_session_token(token)
    if not data or "pv" not in data:
        return None
    user = db.query(User).filter(User.id == data["user_id"], User.is_active == True).first()  # noqa: E712
    if not user or data["pv"] != _pw_kennung(user.password_hash):
        return None
    return user


PASSWORT_SEITE = "/system/password"


def passwort_pflicht_umleiten(request: Request, user: User | None) -> None:
    """Benutzer mit Standard-/schwachem Passwort kommen nur auf die Seite zum Ändern."""
    if user and user.muss_passwort_aendern and request.url.path not in (PASSWORT_SEITE, "/auth/logout"):
        raise HTTPException(status_code=303, headers={"Location": PASSWORT_SEITE})


def require_login(request: Request, db: Session = Depends(get_db)) -> User:
    user = get_current_user_optional(request, db)
    if not user:
        raise HTTPException(status_code=303, headers={"Location": "/auth/login"})
    passwort_pflicht_umleiten(request, user)
    return user


def require_empfang(request: Request, db: Session = Depends(get_db)) -> User:
    user = require_login(request, db)
    if user.role < 1:
        raise HTTPException(status_code=403, detail="Zugriff verweigert: Empfang-Rolle erforderlich")
    return user


def require_buero(request: Request, db: Session = Depends(get_db)) -> User:
    user = require_login(request, db)
    if user.role < 2:
        raise HTTPException(status_code=403, detail="Zugriff verweigert: Büro-Rolle erforderlich")
    return user


# ── Fehlversuche ────────────────────────────────────────────────────────────
def client_ip(request: Request) -> str:
    return (request.client.host if request.client else "")[:64]


def _fehlversuche(db: Session, seit: datetime, **filter_) -> list[datetime]:
    q = db.query(LoginVersuch.zeit).filter(LoginVersuch.erfolgreich == False,  # noqa: E712
                                           LoginVersuch.zeit >= seit)
    for feld, wert in filter_.items():
        q = q.filter(getattr(LoginVersuch, feld) == wert)
    return [z for (z,) in q.order_by(LoginVersuch.zeit.desc()).all()]


def login_gesperrt_minuten(db: Session, username: str, ip: str) -> int:
    """0 = Anmeldung erlaubt, sonst Minuten bis zum nächsten Versuch."""
    jetzt = datetime.now()
    seit = jetzt - SPERR_FENSTER
    name = (username or "").strip().lower()[:50]
    # Nach einer erfolgreichen Anmeldung zählen frühere Fehler dieses Geräts nicht mehr
    letzter_ok = (db.query(LoginVersuch.zeit)
                  .filter(LoginVersuch.erfolgreich == True, LoginVersuch.username == name,  # noqa: E712
                          LoginVersuch.ip == ip)
                  .order_by(LoginVersuch.zeit.desc()).first())
    seit_bi = max(seit, letzter_ok[0]) if letzter_ok else seit
    frei_ab = None
    for zeiten, limit in ((_fehlversuche(db, seit_bi, username=name, ip=ip), MAX_FEHL_BENUTZER_IP),
                          (_fehlversuche(db, seit, ip=ip), MAX_FEHL_IP),
                          (_fehlversuche(db, seit, username=name), MAX_FEHL_BENUTZER)):
        if len(zeiten) >= limit:
            ab = zeiten[limit - 1] + SPERR_FENSTER
            frei_ab = ab if frei_ab is None else max(frei_ab, ab)
    if frei_ab is None or frei_ab <= jetzt:
        return 0
    return max(1, math.ceil((frei_ab - jetzt).total_seconds() / 60))


def login_versuch_merken(db: Session, username: str, ip: str, erfolgreich: bool) -> None:
    db.add(LoginVersuch(username=(username or "").strip().lower()[:50], ip=ip, erfolgreich=erfolgreich))
    # Alte Einträge aufräumen (30 Tage reichen für Rückfragen)
    db.query(LoginVersuch).filter(LoginVersuch.zeit < datetime.now() - timedelta(days=30)).delete()
    db.commit()


def anmelden_pruefen(db: Session, username: str, password: str) -> User | None:
    """Benutzer prüfen, ohne zu verraten, ob es den Benutzernamen gibt."""
    user = db.query(User).filter(User.username == username, User.is_active == True).first()  # noqa: E712
    if not user:
        verify_password(password, _DUMMY_HASH)
        return None
    return user if verify_password(password, user.password_hash) else None
