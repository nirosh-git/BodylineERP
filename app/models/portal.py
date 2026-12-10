"""Kundenportal: Anmelde-Tokens, Gerätesitzungen, Änderungsprotokoll.

Tokens und Sitzungen werden nur als SHA-256-Hash gespeichert, nie im Klartext.
Alle Tabellen liegen in stammdaten (main), Bezug zum Mitglied als Ganzzahl-ID.
"""
from datetime import datetime

from sqlalchemy import Column, Date, DateTime, Float, Integer, String, Text

from app.database import Base


class PortalToken(Base):
    """Einmal-Zugang zum Portal.

    zweck:
      login     – vom Kunden angefordert (E-Mail mit Link + 6-stelligem Code)
      einladung – vom Empfang gesendet («fehlende Daten ergänzen»)
      empfang   – QR-Code am Empfang, Kunde scannt mit dem Handy
    """
    __tablename__ = "portal_tokens"

    id = Column(Integer, primary_key=True)
    member_id = Column(Integer, nullable=False, index=True)
    zweck = Column(String(20), nullable=False, default="login")
    token_hash = Column(String(64), nullable=False, unique=True, index=True)
    code_hash = Column(String(64), nullable=True, index=True)
    email = Column(String(150), nullable=True)
    ziel = Column(String(100), nullable=True)          # Seite nach dem Login
    erstellt_am = Column(DateTime, default=datetime.now, nullable=False)
    gueltig_bis = Column(DateTime, nullable=False)
    verwendet_am = Column(DateTime, nullable=True)
    versuche = Column(Integer, default=0)              # falsche Codes
    erstellt_von = Column(String(50), nullable=True)   # Benutzer am Empfang
    versand = Column(String(20), nullable=True)        # email | angezeigt | fehler
    ip = Column(String(64), nullable=True)


class PortalSitzung(Base):
    """Ein angemeldetes Gerät (Cookie). Widerrufbar durch Kunde und Empfang."""
    __tablename__ = "portal_sitzungen"

    id = Column(Integer, primary_key=True)
    member_id = Column(Integer, nullable=False, index=True)
    token_hash = Column(String(64), nullable=False, unique=True, index=True)
    geraet = Column(String(120), nullable=True)
    erstellt_am = Column(DateTime, default=datetime.now, nullable=False)
    zuletzt_am = Column(DateTime, default=datetime.now)
    gueltig_bis = Column(DateTime, nullable=False)
    beendet_am = Column(DateTime, nullable=True)


class PortalAenderung(Base):
    """Was ein Kunde im Portal an seinen Daten geändert hat (für den Empfang)."""
    __tablename__ = "portal_aenderungen"

    id = Column(Integer, primary_key=True)
    member_id = Column(Integer, nullable=False, index=True)
    zeit = Column(DateTime, default=datetime.now, nullable=False)
    feld = Column(String(50), nullable=False)
    alt = Column(Text, nullable=True)
    neu = Column(Text, nullable=True)


class PortalAnfrage(Base):
    """Bestellung oder Änderungswunsch aus dem Portal, vom Empfang zu bearbeiten.

    typ:  bestellung – neues Abo, Kurs oder Stempelkarte (contract_type_id, menge, start)
          aenderung  – zum bestehenden Vertrag (contract_id); art: timestop |
                       verlaengerung | wechsel | kuendigung | sonstiges
    status: offen | erledigt | abgelehnt | zurueckgezogen
    Ergebnis eines übernommenen Auftrags: ergebnis_contract_id.
    """
    __tablename__ = "portal_anfragen"

    id = Column(Integer, primary_key=True)
    member_id = Column(Integer, nullable=False, index=True)
    typ = Column(String(20), nullable=False)
    art = Column(String(20), nullable=True)
    contract_type_id = Column(Integer, nullable=True)
    contract_id = Column(Integer, nullable=True)
    menge = Column(Integer, nullable=True)
    preis = Column(Float, nullable=True)            # Preis zum Zeitpunkt der Bestellung
    start = Column(Date, nullable=True)
    bis = Column(Date, nullable=True)               # z. B. Time-Stop bis
    zahlungsart = Column(String(20), nullable=True)  # rechnung | empfang
    nachricht = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="offen", index=True)
    antwort = Column(Text, nullable=True)           # Rückmeldung an den Kunden
    erstellt_am = Column(DateTime, default=datetime.now, nullable=False)
    bearbeitet_am = Column(DateTime, nullable=True)
    bearbeitet_von = Column(String(50), nullable=True)
    ergebnis_contract_id = Column(Integer, nullable=True)
