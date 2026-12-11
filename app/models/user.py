from sqlalchemy import Column, Integer, String, Boolean, DateTime
from datetime import datetime
from app.database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    # 0=unbeaufsichtigt, 1=empfang, 2=buero
    role = Column(Integer, default=1, nullable=False)
    full_name = Column(String(100), nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.now)
    last_login = Column(DateTime, nullable=True)
    # Standard-/schwaches Passwort oder vom Büro gesetzt → vor allem anderen ändern
    muss_passwort_aendern = Column(Boolean, default=False, nullable=False)


class LoginVersuch(Base):
    """Anmeldeversuche am ERP – für die Sperre nach zu vielen Fehlversuchen."""
    __tablename__ = "login_versuche"

    id = Column(Integer, primary_key=True)
    zeit = Column(DateTime, default=datetime.now, nullable=False, index=True)
    username = Column(String(50), nullable=False, index=True)
    ip = Column(String(64), nullable=True, index=True)
    erfolgreich = Column(Boolean, default=False, nullable=False)
