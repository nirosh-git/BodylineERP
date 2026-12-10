from sqlalchemy import Column, Integer, ForeignKey, DateTime, Float, String
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database import Base


class CheckIn(Base):
    __tablename__ = "checkins"
    __table_args__ = {"schema": "checkin"}

    id = Column(Integer, primary_key=True, index=True)
    member_id = Column(Integer, nullable=False)  # → members.id (stammdaten)
    checkin_time = Column(DateTime, default=datetime.now, nullable=False)
    checkout_time = Column(DateTime, nullable=True)
    duration_minutes = Column(Float, nullable=True)
    notes = Column(String(200), nullable=True)
    method = Column(String(20), default="barcode")

    member = relationship("Member", back_populates="checkins",
                          foreign_keys=[member_id],
                          primaryjoin="CheckIn.member_id == Member.id")
