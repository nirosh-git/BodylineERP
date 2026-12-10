from sqlalchemy import Column, Integer, String, Float, Boolean, Date, DateTime, Text, ForeignKey, JSON
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database import Base
from app.config import MWST_NORMAL

FINANZEN_SCHEMA = "finanzen"


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = {"schema": FINANZEN_SCHEMA}

    id = Column(Integer, primary_key=True, index=True)
    member_id = Column(Integer, nullable=False)  # → members.id (stammdaten)
    invoice_nr = Column(String(50), unique=True, nullable=False, index=True)
    date = Column(Date, nullable=False)
    due_date = Column(Date, nullable=True)
    items = Column(JSON, default=list)
    subtotal = Column(Float, default=0.0)
    vat_amount = Column(Float, default=0.0)
    total = Column(Float, default=0.0)
    paid_amount = Column(Float, default=0.0)
    status = Column(String(20), default="draft")
    notes = Column(Text, nullable=True)
    payment_reference = Column(String(50), nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    member = relationship("Member", back_populates="invoices",
                          foreign_keys=[member_id],
                          primaryjoin="Invoice.member_id == Member.id")
    payments = relationship("Payment", back_populates="invoice")
    reminders = relationship("Reminder", back_populates="invoice")

    @property
    def open_amount(self):
        return max(0.0, self.total - self.paid_amount)


class InvoiceItem(Base):
    __tablename__ = "invoice_items"
    __table_args__ = {"schema": FINANZEN_SCHEMA}

    id = Column(Integer, primary_key=True, index=True)
    invoice_id = Column(Integer, ForeignKey("finanzen.invoices.id"), nullable=False)
    description = Column(String(300), nullable=False)
    quantity = Column(Float, default=1.0)
    unit_price = Column(Float, default=0.0)
    vat_rate = Column(Float, default=MWST_NORMAL)
    total = Column(Float, default=0.0)


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = {"schema": FINANZEN_SCHEMA}

    id = Column(Integer, primary_key=True, index=True)
    invoice_id = Column(Integer, ForeignKey("finanzen.invoices.id"), nullable=False)
    amount = Column(Float, nullable=False)
    date = Column(Date, nullable=False)
    reference_nr = Column(String(100), nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    invoice = relationship("Invoice", back_populates="payments")


class Reminder(Base):
    __tablename__ = "reminders"
    __table_args__ = {"schema": FINANZEN_SCHEMA}

    id = Column(Integer, primary_key=True, index=True)
    invoice_id = Column(Integer, ForeignKey("finanzen.invoices.id"), nullable=False)
    level = Column(Integer, default=1)
    sent_date = Column(Date, nullable=False)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    invoice = relationship("Invoice", back_populates="reminders")
