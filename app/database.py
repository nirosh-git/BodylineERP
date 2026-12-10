"""
Bodyline ERP – Multi-Database Engine
=====================================
5 kategorisierte SQLite-Datenbanken, verbunden via ATTACH DATABASE:

  stammdaten.db  -> Members, Users, Categories       (Schema: main)
  vertraege.db   -> ContractTypes, MemberContracts    (Schema: vertraege)
  finanzen.db    -> Invoices, Payments, POS           (Schema: finanzen)
  checkin.db     -> CheckIns                          (Schema: checkin)
  artikel.db     -> Articles                          (Schema: artikel)

Desktop-kompatibel: Nutzt BODYLINE_DATA_DIR Environment-Variable
für portable Datenpfade (PyInstaller-EXE).
"""
from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker
import os
import sys


def _get_base_dir():
    """Ermittelt das Basisverzeichnis (PyInstaller-kompatibel)."""
    if getattr(sys, 'frozen', False):
        return sys._MEIPASS
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _get_data_dir():
    """Ermittelt das Daten-Verzeichnis."""
    env_dir = os.environ.get("BODYLINE_DATA_DIR")
    if env_dir:
        return env_dir
    base = _get_base_dir()
    return os.path.join(base, "data")


BASE_DIR = _get_base_dir()
DATA_DIR = _get_data_dir()
os.makedirs(DATA_DIR, exist_ok=True)

# Pfade der 5 Datenbanken
DB_PATHS = {
    "main":       os.path.join(DATA_DIR, "stammdaten.db"),
    "vertraege":  os.path.join(DATA_DIR, "vertraege.db"),
    "finanzen":   os.path.join(DATA_DIR, "finanzen.db"),
    "checkin":    os.path.join(DATA_DIR, "checkin.db"),
    "artikel":    os.path.join(DATA_DIR, "artikel.db"),
}

# Haupt-Engine: stammdaten.db ist 'main'
DATABASE_URL = f"sqlite:///{DB_PATHS['main']}"

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
    pool_pre_ping=True,
)


@event.listens_for(engine, "connect")
def _attach_databases(dbapi_connection, connection_record):
    """Alle Neben-Datenbanken beim Verbindungsaufbau ATTACH'en."""
    cursor = dbapi_connection.cursor()
    for schema_name in ("vertraege", "finanzen", "checkin", "artikel"):
        path = DB_PATHS[schema_name]
        if os.path.exists(path):
            cursor.execute(f"ATTACH DATABASE '{path}' AS {schema_name}")
    # WAL-Modus fuer alle Datenbanken (bessere Lese-Performance)
    cursor.execute("PRAGMA journal_mode=WAL")
    for schema in ("vertraege", "finanzen", "checkin", "artikel"):
        try:
            cursor.execute(f"PRAGMA {schema}.journal_mode=WAL")
        except Exception:
            pass
    # Foreign Keys aktivieren
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    """FastAPI Dependency: liefert eine DB-Session mit allen ATTACHed Datenbanken."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def create_all_tables():
    """Erstellt alle Tabellen in den jeweiligen Datenbanken."""
    Base.metadata.create_all(bind=engine)
