"""Kundenportal: Trainingspläne, Übungskatalog und absolvierte Trainings.

Alle Tabellen liegen in stammdaten (main). Bezug zum Mitglied nur als
Ganzzahl-ID (member_id) ohne Fremdschlüssel; Fremdschlüssel gibt es nur
zwischen den Trainingstabellen.

  TrainingUebung      Übung aus dem Studio-Katalog (member_id leer) oder
                      eigene Übung eines Kunden (member_id gesetzt)
  TrainingPlan        Plan eines Kunden, höchstens einer ist «aktiv»
  TrainingTag         Trainingstag eines Plans («Tag A», «Tag B» …)
  TrainingPlanUebung  Übung an einem Tag mit Sätzen, Wiederholungen, Gewicht …
  TrainingEinheit     absolviertes Training (Datum, Dauer)
  TrainingSatz        ein Satz einer Einheit (Gewicht, Wiederholungen)

Einheiten speichern Plan-, Tag- und Übungsnamen zusätzlich als Text, damit
der Verlauf erhalten bleibt, wenn ein Plan später gelöscht wird.
"""
from datetime import date, datetime

from sqlalchemy import Boolean, Column, Date, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from app.database import Base


class TrainingUebung(Base):
    __tablename__ = "training_uebungen"

    id = Column(Integer, primary_key=True)
    member_id = Column(Integer, nullable=True, index=True)   # leer = Studio-Katalog
    name = Column(String(100), nullable=False)
    muskelgruppe = Column(String(30), nullable=False, default="Rumpf")
    geraet = Column(String(30), nullable=False, default="Gerät")
    anleitung = Column(Text, nullable=True)
    erstellt_am = Column(DateTime, default=datetime.now)

    @property
    def ist_eigen(self) -> bool:
        return self.member_id is not None

    @property
    def ist_cardio(self) -> bool:
        return self.geraet == "Cardio"


class TrainingPlan(Base):
    __tablename__ = "training_plaene"

    id = Column(Integer, primary_key=True)
    member_id = Column(Integer, nullable=False, index=True)
    name = Column(String(80), nullable=False)
    ziel = Column(String(200), nullable=True)
    aktiv = Column(Boolean, default=False, nullable=False)
    erstellt_am = Column(DateTime, default=datetime.now)
    geaendert_am = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    tage = relationship("TrainingTag", back_populates="plan", cascade="all, delete-orphan",
                        order_by="(TrainingTag.position, TrainingTag.id)")


class TrainingTag(Base):
    __tablename__ = "training_tage"

    id = Column(Integer, primary_key=True)
    plan_id = Column(Integer, ForeignKey("training_plaene.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(60), nullable=False)
    position = Column(Integer, default=0, nullable=False)

    plan = relationship("TrainingPlan", back_populates="tage")
    eintraege = relationship("TrainingPlanUebung", back_populates="tag", cascade="all, delete-orphan",
                             order_by="(TrainingPlanUebung.position, TrainingPlanUebung.id)")


class TrainingPlanUebung(Base):
    __tablename__ = "training_plan_uebungen"

    id = Column(Integer, primary_key=True)
    tag_id = Column(Integer, ForeignKey("training_tage.id", ondelete="CASCADE"), nullable=False, index=True)
    uebung_id = Column(Integer, ForeignKey("training_uebungen.id"), nullable=False, index=True)
    position = Column(Integer, default=0, nullable=False)
    saetze = Column(Integer, default=3, nullable=False)
    wiederholungen = Column(String(20), default="8–12")      # Text, z. B. «8–12» oder «30 s»
    gewicht_kg = Column(Float, nullable=True)
    pause_s = Column(Integer, default=90)
    notiz = Column(String(300), nullable=True)
    # Gerät im Studio und persönliche Einstellungen (A–D, je Stufe 1–10)
    geraet_name = Column(String(60), nullable=True)
    geraet_nr = Column(String(20), nullable=True)
    einst_a = Column(Integer, nullable=True)
    einst_b = Column(Integer, nullable=True)
    einst_c = Column(Integer, nullable=True)
    einst_d = Column(Integer, nullable=True)

    tag = relationship("TrainingTag", back_populates="eintraege")
    uebung = relationship("TrainingUebung", lazy="joined")

    EINSTELLUNGEN = ("a", "b", "c", "d")
    GERAETE_FELDER = ("geraet_name", "geraet_nr", "einst_a", "einst_b", "einst_c", "einst_d")

    @property
    def einstellungen(self) -> list[tuple[str, int]]:
        """[("A", 1), ("B", 4)] – nur gesetzte Einstellungen."""
        return [(k.upper(), getattr(self, f"einst_{k}")) for k in self.EINSTELLUNGEN
                if getattr(self, f"einst_{k}") is not None]

    @property
    def hat_geraet(self) -> bool:
        return bool(self.geraet_name or self.geraet_nr or self.einstellungen)


class TrainingEinheit(Base):
    __tablename__ = "training_einheiten"

    id = Column(Integer, primary_key=True)
    member_id = Column(Integer, nullable=False, index=True)
    plan_id = Column(Integer, ForeignKey("training_plaene.id", ondelete="SET NULL"), nullable=True, index=True)
    tag_id = Column(Integer, ForeignKey("training_tage.id", ondelete="SET NULL"), nullable=True, index=True)
    plan_name = Column(String(80), nullable=True)
    tag_name = Column(String(60), nullable=True)
    datum = Column(Date, default=date.today, nullable=False, index=True)
    beginn = Column(DateTime, nullable=True)
    ende = Column(DateTime, nullable=True)
    dauer_min = Column(Integer, nullable=True)
    erstellt_am = Column(DateTime, default=datetime.now)

    saetze = relationship("TrainingSatz", back_populates="einheit", cascade="all, delete-orphan",
                          order_by="(TrainingSatz.reihenfolge, TrainingSatz.satz_nr, TrainingSatz.id)")

    @property
    def volumen_kg(self) -> float:
        return sum((s.gewicht_kg or 0) * (s.wiederholungen or 0) for s in self.saetze)


class TrainingSatz(Base):
    __tablename__ = "training_saetze"

    id = Column(Integer, primary_key=True)
    einheit_id = Column(Integer, ForeignKey("training_einheiten.id", ondelete="CASCADE"), nullable=False, index=True)
    uebung_id = Column(Integer, ForeignKey("training_uebungen.id", ondelete="SET NULL"), nullable=True, index=True)
    uebung_name = Column(String(100), nullable=False)
    reihenfolge = Column(Integer, default=0, nullable=False)   # Position der Übung in der Einheit
    satz_nr = Column(Integer, default=1, nullable=False)
    gewicht_kg = Column(Float, nullable=True)
    wiederholungen = Column(Integer, nullable=True)

    einheit = relationship("TrainingEinheit", back_populates="saetze")
