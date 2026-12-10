"""
Finanzbuchhaltung (doppelte Buchfuehrung) – Schema finanzen.

Portiert aus dem TechPrax-ERP (models.Konto/Buchung/Periodensperre/
MwstAbrechnung), zugeschnitten auf ein Fitnesscenter mit Abos:

- Konto:          Kontenplan nach Schweizer KMU-Kontenrahmen
- Buchung:        eine Soll-/Haben-Zeile im Journal. Auto-Buchungen tragen eine
                  Herkunft («rechnung:<id>», «zahlung:<id>», «kasse:<id>» …) –
                  ein Beleg ergibt mehrere Zeilen (Ertrag je MWST-Satz + MWST),
                  deshalb ist die Herkunft nicht pro Zeile eindeutig, sondern
                  pro Beleg: idempotent = «keine aktive Buchung mit dieser
                  Herkunft und diesem Fingerabdruck».
- Periodensperre: abgeschlossene Perioden (OR 958f / GeBueV) – Buchungen mit
                  Datum <= gesperrt_bis sind unveraenderlich. Es gilt der
                  zuletzt erfasste Eintrag (Aufheben = neuer Eintrag mit
                  frueherem Datum, bleibt protokolliert).
- MwstAbrechnung: festgehaltene MWST-Abrechnung einer Periode (Ziffern).
- FibuEinstellung: kleine Schluessel/Wert-Tabelle (MWST-Methode usw.).

Konten werden in den Buchungen ueber ihre Nummer referenziert (soll/haben),
nicht ueber eine ID: Journal, DATEV-Export und Treuhaender arbeiten mit
Kontonummern. Die Nummer eines bebuchten Kontos laesst sich nicht aendern.
"""
from datetime import datetime, date

from sqlalchemy import Column, Integer, String, Float, Boolean, Date, DateTime, Text

from app.database import Base

FINANZEN_SCHEMA = "finanzen"

KONTO_TYPEN = {
    "aktiven": "Aktiven",
    "passiven": "Passiven",
    "aufwand": "Aufwand",
    "ertrag": "Ertrag",
}


class Konto(Base):
    __tablename__ = "fibu_konten"
    __table_args__ = {"schema": FINANZEN_SCHEMA}

    id = Column(Integer, primary_key=True, index=True)
    nummer = Column(String(10), unique=True, nullable=False, index=True)
    bezeichnung = Column(String(200), nullable=False)
    typ = Column(String(20), nullable=False, default="aktiven")  # aktiven|passiven|aufwand|ertrag
    mwst_relevant = Column(Boolean, default=False)   # Ertrags-/Aufwandskonto mit MWST-Code
    aktiv = Column(Boolean, default=True)
    erstellt_am = Column(DateTime, default=datetime.now)

    @property
    def typ_label(self) -> str:
        return KONTO_TYPEN.get(self.typ, self.typ)

    @property
    def ist_bilanzkonto(self) -> bool:
        return self.typ in ("aktiven", "passiven")

    @property
    def orientierung(self) -> str:
        """'soll' (Aktiven, Aufwand: Saldo = Soll − Haben) bzw. 'haben'."""
        return "soll" if self.typ in ("aktiven", "aufwand") else "haben"


class Buchung(Base):
    __tablename__ = "fibu_buchungen"
    __table_args__ = {"schema": FINANZEN_SCHEMA}

    id = Column(Integer, primary_key=True, index=True)
    datum = Column(Date, nullable=False, index=True, default=date.today)
    beleg_nr = Column(String(50), nullable=True, index=True)
    text = Column(String(300), nullable=False)
    soll = Column(String(10), nullable=False, index=True)     # Kontonummer
    haben = Column(String(10), nullable=False, index=True)    # Kontonummer
    betrag = Column(Float, nullable=False)                    # immer > 0
    # MWST: Code (normal|reduziert|beherbergung|ausgenommen|befreit), Satz, Rolle netto|steuer
    mwst_code = Column(String(20), nullable=True)
    mwst_satz = Column(Float, nullable=True)
    mwst_rolle = Column(String(10), nullable=True)
    # Auto-Buchung: Herkunft des Belegs + Fingerabdruck der Soll-Zeilen
    herkunft = Column(String(60), nullable=True, index=True)
    fingerprint = Column(String(40), nullable=True)
    manuell = Column(Boolean, default=False)
    # Storno (Kennzeichen wie im TechPrax-ERP; in gesperrten Perioden stattdessen
    # Gegenbuchung im offenen Zeitraum mit storno_von_id = Original)
    storniert = Column(Boolean, default=False, index=True)
    storniert_am = Column(DateTime, nullable=True)
    storniert_von = Column(String(50), nullable=True)
    storno_grund = Column(String(200), nullable=True)
    storno_von_id = Column(Integer, nullable=True, index=True)
    notiz = Column(String(300), nullable=True)
    erfasst_von = Column(String(50), nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    @property
    def ist_gegenbuchung(self) -> bool:
        return self.storno_von_id is not None

    @property
    def herkunft_art(self) -> str:
        if self.manuell or not self.herkunft:
            return "manuell"
        return self.herkunft.split(":", 1)[0]


class Periodensperre(Base):
    __tablename__ = "fibu_periodensperren"
    __table_args__ = {"schema": FINANZEN_SCHEMA}

    id = Column(Integer, primary_key=True, index=True)
    gesperrt_bis = Column(Date, nullable=False)
    notiz = Column(String(200), nullable=True)
    gesperrt_am = Column(DateTime, default=datetime.now)
    gesperrt_von = Column(String(50), nullable=True)


class MwstAbrechnung(Base):
    __tablename__ = "fibu_mwst_abrechnungen"
    __table_args__ = {"schema": FINANZEN_SCHEMA}

    id = Column(Integer, primary_key=True, index=True)
    periode = Column(String(10), nullable=False, index=True)   # '2026-Q1'
    von = Column(Date, nullable=False)
    bis = Column(Date, nullable=False)
    methode = Column(String(20), nullable=True)   # effektiv
    art = Column(String(20), nullable=True)       # vereinbart | vereinnahmt
    ergebnis_json = Column(Text, nullable=True)
    zahllast = Column(Float, default=0.0)         # Ziffer 500
    status = Column(String(20), default="abgerechnet")   # abgerechnet | storniert
    erstellt_am = Column(DateTime, default=datetime.now)
    erstellt_von = Column(String(50), nullable=True)


class FibuEinstellung(Base):
    __tablename__ = "fibu_einstellungen"
    __table_args__ = {"schema": FINANZEN_SCHEMA}

    schluessel = Column(String(60), primary_key=True)
    wert = Column(String(300), nullable=True)
