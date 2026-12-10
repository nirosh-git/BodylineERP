from sqlalchemy import Column, Integer, String, Float, Boolean, Date, DateTime, Text, ForeignKey
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database import Base
from app.config import MWST_NORMAL


class ContractType(Base):
    __tablename__ = "contract_types"
    __table_args__ = {"schema": "vertraege"}

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    price = Column(Float, default=0.0)
    duration_months = Column(Integer, default=12)
    # Time window for access: e.g. "00:00" to "17:00" or "00:00" to "23:59"
    time_from = Column(String(5), default="00:00")
    time_to = Column(String(5), default="23:59")
    is_abo = Column(Boolean, default=True)
    is_punktekarte = Column(Boolean, default=False)
    punkte_total = Column(Integer, default=10)
    vat_rate = Column(Float, default=MWST_NORMAL)
    is_active = Column(Boolean, default=True)
    # Tarif 595 (Rückforderungsbeleg Krankenkasse, in Bodyline erzeugt)
    # vertragsart_nr: Nummer laut Bodyline-Preisliste (NICHT die Tarifziffer!)
    vertragsart_nr = Column(String(10), nullable=True, index=True)
    # fitness | kombi | gruppenkurse | "" = nicht über Tarif 595 abrechenbar
    tarif595_art = Column(String(20), nullable=True, default="")
    # Anzahl Lektionen (nur Lektions-Abos wie 10er-Abo)
    lektionen = Column(Integer, nullable=True)

    contracts = relationship("MemberContract", back_populates="contract_type")


class MemberContract(Base):
    __tablename__ = "member_contracts"
    __table_args__ = {"schema": "vertraege"}

    id = Column(Integer, primary_key=True, index=True)
    member_id = Column(Integer, nullable=False)  # → members.id (stammdaten)
    contract_type_id = Column(Integer, ForeignKey("vertraege.contract_types.id"), nullable=False)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=True)
    # Time-Stop (pause period)
    paused_from = Column(Date, nullable=True)
    paused_to = Column(Date, nullable=True)
    notes = Column(Text, nullable=True)
    punkte_verbleibend = Column(Integer, nullable=True)
    # Zahlungsart: bar, karte, twint, rechnung, ratenzahlung
    payment_method = Column(String(30), default="bar")
    # Ratenzahlung: Anzahl Raten (z.B. 3, 6, 12)
    installment_count = Column(Integer, default=1)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.now)

    member = relationship("Member", back_populates="contracts", foreign_keys=[member_id],
                          primaryjoin="MemberContract.member_id == Member.id")
    contract_type = relationship("ContractType", back_populates="contracts")

    @property
    def is_currently_paused(self):
        from datetime import date
        today = date.today()
        if self.paused_from and self.paused_to:
            return self.paused_from <= today <= self.paused_to
        return False

    @property
    def is_valid(self):
        from datetime import date
        today = date.today()
        if not self.is_active:
            return False
        if self.start_date > today:
            return False
        if self.end_date and self.end_date < today:
            return False
        return True
