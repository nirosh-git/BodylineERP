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


class KioskGeraet(Base):
    """Als Check-in-Kiosk freigeschaltetes Gerät (z.B. Tablet am Eingang).

    Das Gerät erhält ein langlebiges Cookie; gespeichert wird nur dessen Hash.
    Das Büro kann ein Gerät jederzeit sperren.
    """
    __tablename__ = "kiosk_geraete"

    id = Column(Integer, primary_key=True)
    name = Column(String(80), nullable=False)
    token_hash = Column(String(64), nullable=False, unique=True, index=True)
    erstellt_am = Column(DateTime, default=datetime.now, nullable=False)
    erstellt_von = Column(String(50), nullable=True)
    zuletzt_am = Column(DateTime, nullable=True)
    aktiv = Column(Boolean, default=True, nullable=False)
