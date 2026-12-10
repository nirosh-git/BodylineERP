from fastapi import Request, HTTPException, Depends
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.user import User
import bcrypt
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
import os

SECRET_KEY = os.environ.get("SECRET_KEY", "bodyline-secret-key-2024-swiss-fitness")
SESSION_COOKIE = "bodyline_session"
SESSION_MAX_AGE = 3600 * 8  # 8 hours

serializer = URLSafeTimedSerializer(SECRET_KEY)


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


def create_session_token(user_id: int, role: int) -> str:
    return serializer.dumps({"user_id": user_id, "role": role})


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
    if not data:
        return None
    user = db.query(User).filter(User.id == data["user_id"], User.is_active == True).first()
    return user


def require_login(request: Request, db: Session = Depends(get_db)) -> User:
    user = get_current_user_optional(request, db)
    if not user:
        raise HTTPException(status_code=303, headers={"Location": "/auth/login"})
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
