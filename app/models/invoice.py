from sqlalchemy import Column, Integer, String, Float, Boolean, Date, DateTime, Text, ForeignKey, JSON
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database import Base
from app.config import MWST_NORMAL

FINANZEN_SCHEMA = "finanzen"

# Zahlungsarten einer Zahlung (Payment.payment_method). NULL = "bank" (Altbestand).
PAYMENT_METHODS = {
    "bar": "Bar",
    "karte": "Karte",
    "twint": "Twint",
    "bank": "Bank",
    "qr": "QR-Rechnung",
}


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

    @property
    def prices_include_vat(self) -> bool:
        """Sind die Einzelpreise der Positionen Bruttopreise (inkl. MwSt)?

        Manuelle Rechnungen erfassen Nettopreise (MwSt kommt dazu), Abo-
        Rechnungen den Bruttopreis der Vertragsart. Neue Abo-Rechnungen tragen
        dafuer "price_incl_vat"; bei aelteren entscheidet die Summe.
        """
        items = self.items or []
        if not items:
            return False
        if any(it.get("price_incl_vat") for it in items):
            return True
        raw = sum(float(it.get("quantity", 1) or 0) * float(it.get("unit_price", 0) or 0) for it in items)
        has_vat = any(float(it.get("vat_rate", MWST_NORMAL) or 0) > 0 for it in items)
        return has_vat and abs(raw - (self.total or 0.0)) < 0.02

    def line_gross(self, item) -> float:
        """Bruttobetrag (inkl. MwSt) einer Position."""
        base = float(item.get("quantity", 1) or 0) * float(item.get("unit_price", 0) or 0)
        if self.prices_include_vat:
            return round(base, 2)
        vat = float(item.get("vat_rate", MWST_NORMAL) or 0)
        return round(base * (1 + vat / 100), 2)

    @property
    def last_payment(self):
        pays = sorted(self.payments or [], key=lambda p: (p.date, p.id or 0))
        return pays[-1] if pays else None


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
    # bar | karte | twint | bank | qr  (NULL bei Altbestand = bank)
    payment_method = Column(String(20), default="bank")
    created_at = Column(DateTime, default=datetime.now)

    invoice = relationship("Invoice", back_populates="payments")

    @property
    def method(self) -> str:
        return self.payment_method or "bank"

    @property
    def method_label(self) -> str:
        return PAYMENT_METHODS.get(self.method, self.method)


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
