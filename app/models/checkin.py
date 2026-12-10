from sqlalchemy import Column, Integer, ForeignKey, DateTime, Float, String
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database import Base


class CheckIn(Base):
    __tablename__ = "checkins"
    __table_args__ = {"schema": "checkin"}

    id = Column(Integer, primary_key=True, index=True)
    member_id = Column(Integer, nullable=False)  # → members.id (stammdaten)
    # Vertrag, der den Zutritt gewährt hat → member_contracts.id (vertraege).
    # Bewusst kein ForeignKey (andere Datenbankdatei). NULL = kein gültiger
    # Vertrag (Zutritt verweigert) bzw. alter, nicht zuordenbarer Check-in.
    contract_id = Column(Integer, nullable=True, index=True)
    checkin_time = Column(DateTime, default=datetime.now, nullable=False)
    checkout_time = Column(DateTime, nullable=True)
    duration_minutes = Column(Float, nullable=True)
    notes = Column(String(200), nullable=True)
    method = Column(String(20), default="barcode")

    member = relationship("Member", back_populates="checkins",
                          foreign_keys=[member_id],
                          primaryjoin="CheckIn.member_id == Member.id")
    contract = relationship("MemberContract", foreign_keys=[contract_id],
                            primaryjoin="CheckIn.contract_id == MemberContract.id",
                            viewonly=True)
