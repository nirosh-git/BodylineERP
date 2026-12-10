"""Bankanbindung: EBICS-Verbindung, Bankbewegungen (camt) und Protokoll.

Alle Tabellen liegen in finanzen.db (Schema "finanzen"). Die EBICS-Schlüssel
liegen NICHT hier, sondern verschlüsselt im Sidecar-Volume
(ebics-sidecar/keyrings/<connection_id>.json). Das Passwort dazu kommt nur aus
der Umgebung (EBICS_KEYRING_PASSWORD) und wird nie gespeichert.
"""
from datetime import datetime

from sqlalchemy import Boolean, Column, Date, DateTime, Float, Integer, String, Text

from app.database import Base

FINANZEN_SCHEMA = "finanzen"

# Fortschritt der Einrichtung (EbicsVerbindung.stufe); status = stufe oder "fehler"
EBICS_STATUS = {
    "neu": ("Neu", "is-muted"),
    "ini_gesendet": ("INI gesendet", "is-info"),
    "hia_gesendet": ("HIA gesendet", "is-info"),
    "aktiv": ("Aktiv", "is-success"),
    "fehler": ("Fehler", "is-danger"),
}

# Status einer Bankbewegung
BEWEGUNG_STATUS = {
    "offen": ("Offen", "is-warning"),
    "zugeordnet": ("Zugeordnet", "is-success"),
    "ignoriert": ("Ignoriert", "is-muted"),
    "ausgabe": ("Ausgabe", "is-info"),
}


class EbicsVerbindung(Base):
    """EBICS-Zugang zu einem Bankkonto (Bodyline: in der Regel genau einer)."""
    __tablename__ = "bank_ebics_verbindungen"
    __table_args__ = {"schema": FINANZEN_SCHEMA}

    id = Column(Integer, primary_key=True, index=True)
    bezeichnung = Column(String(120), default="Geschäftskonto")
    bank_name = Column(String(120), nullable=True)
    iban = Column(String(40), nullable=True)
    host_id = Column(String(60), nullable=True)
    host_url = Column(String(300), nullable=True)
    partner_id = Column(String(60), nullable=True)
    user_id = Column(String(60), nullable=True)
    version = Column(String(20), default="VERSION_30")
    is_certified = Column(Boolean, default=True)
    # Dateiname des Keyrings im Sidecar (zufällig, ohne Personendaten)
    connection_id = Column(String(60), unique=True, nullable=False)
    stufe = Column(String(20), default="neu")      # neu | ini_gesendet | hia_gesendet | aktiv
    status = Column(String(20), default="neu")     # wie stufe, oder "fehler"
    fehler_text = Column(Text, nullable=True)
    letzter_abruf = Column(DateTime, nullable=True)
    letzte_version = Column(String(4), nullable=True)   # camt.053-Version des letzten Abrufs (08/04)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    @property
    def status_label(self):
        return EBICS_STATUS.get(self.status or "neu", (self.status, "is-muted"))

    @property
    def parameter_vollstaendig(self) -> bool:
        return all((self.host_id, self.host_url, self.partner_id, self.user_id))


class BankBewegung(Base):
    """Eine Buchung auf dem Bankkonto (aus camt.053/054, Upload oder CSV)."""
    __tablename__ = "bank_bewegungen"
    __table_args__ = {"schema": FINANZEN_SCHEMA}

    id = Column(Integer, primary_key=True, index=True)
    dedup_key = Column(String(64), unique=True, nullable=False, index=True)
    konto_iban = Column(String(40), nullable=True)
    buchungsdatum = Column(Date, nullable=False, index=True)
    valutadatum = Column(Date, nullable=True)
    betrag = Column(Float, nullable=False)          # immer positiv, Richtung siehe richtung
    waehrung = Column(String(3), default="CHF")
    richtung = Column(String(4), default="CRDT")    # CRDT = Eingang, DBIT = Ausgang
    referenz = Column(String(60), nullable=True)    # QR-Referenz / SCOR (RF...)
    referenz_typ = Column(String(10), nullable=True)  # QRR | SCOR | ""
    gegenpartei = Column(String(200), nullable=True)
    gegenpartei_iban = Column(String(40), nullable=True)
    text = Column(Text, nullable=True)
    acct_svcr_ref = Column(String(120), nullable=True)
    end_to_end_id = Column(String(120), nullable=True)
    quelle = Column(String(10), default="datei")    # ebics | datei | csv
    quelle_datei = Column(String(200), nullable=True)
    camt_typ = Column(String(20), nullable=True)    # z.B. camt.053.001.08
    camt_id = Column(String(120), nullable=True)    # MsgId / Stmt-Id des Dokuments
    status = Column(String(12), default="offen", index=True)  # offen | zugeordnet | ignoriert | ausgabe
    zuordnung_art = Column(String(10), nullable=True)  # auto | manuell
    invoice_id = Column(Integer, nullable=True, index=True)   # → finanzen.invoices.id
    payment_id = Column(Integer, nullable=True)               # → finanzen.payments.id (von uns erstellt)
    rechnung_status_vorher = Column(String(20), nullable=True)  # für "Rückgängig"
    auto_gesperrt = Column(Boolean, default=False)  # nach "Rückgängig": nicht wieder automatisch zuordnen
    notiz = Column(Text, nullable=True)
    zugeordnet_am = Column(DateTime, nullable=True)
    zugeordnet_von = Column(String(60), nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    @property
    def ist_eingang(self) -> bool:
        return self.richtung != "DBIT"

    @property
    def betrag_signiert(self) -> float:
        return self.betrag if self.ist_eingang else -self.betrag

    @property
    def status_label(self):
        return BEWEGUNG_STATUS.get(self.status or "offen", (self.status, "is-muted"))


class BankProtokoll(Base):
    """Was wann mit der Bank bzw. dem Abgleich passiert ist (ohne Geheimnisse)."""
    __tablename__ = "bank_protokoll"
    __table_args__ = {"schema": FINANZEN_SCHEMA}

    id = Column(Integer, primary_key=True, index=True)
    zeit = Column(DateTime, default=datetime.now, index=True)
    verbindung_id = Column(Integer, nullable=True)
    aktion = Column(String(30), nullable=False)    # health, ini, hia, brief, hpb, haa, abruf, upload, auto, zuordnen ...
    ok = Column(Boolean, default=True)
    meldung = Column(Text, nullable=True)
    anzahl = Column(Integer, nullable=True)
    benutzer = Column(String(60), nullable=True)
