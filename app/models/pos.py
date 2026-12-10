from sqlalchemy import Column, Integer, String, Float, DateTime, Date, Text, ForeignKey, Boolean
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database import Base
from app.config import MWST_NORMAL

FINANZEN_SCHEMA = "finanzen"


class POSSale(Base):
    """Einzelne POS-Transaktion (Kassenverkauf)."""
    __tablename__ = "pos_sales"
    __table_args__ = {"schema": FINANZEN_SCHEMA}

    id = Column(Integer, primary_key=True, index=True)
    # Fortlaufende Quittungsnummer (z.B. Q-2026-00001)
    receipt_nr = Column(String(30), unique=True, nullable=True, index=True)
    # Cross-DB Referenzen → kein ForeignKey, nur plain Integer + primaryjoin
    member_id = Column(Integer, nullable=True)        # → members.id (stammdaten)
    article_id = Column(Integer, nullable=True)       # → articles.id (artikel)
    article_name = Column(String(200), nullable=False)
    quantity = Column(Float, default=1)
    unit_price = Column(Float, nullable=False)
    # Steuerrelevante Felder
    vat_rate = Column(Float, default=MWST_NORMAL)       # MwSt-Satz (8.1% normal, 2.6% reduziert, 0% befreit)
    vat_amount = Column(Float, default=0.0)      # MwSt-Betrag
    subtotal = Column(Float, default=0.0)        # Netto (ohne MwSt)
    total_price = Column(Float, nullable=False)  # Brutto (inkl. MwSt)
    # Zahlungsmethode
    payment_method = Column(String(20), nullable=False, default="bar")  # bar | karte | twint
    # Buchhaltung (Schweizer KMU-Kontenplan)
    booking_account = Column(String(10), default="3400")  # Dienstleistungserlös
    sale_date = Column(DateTime, default=datetime.now)
    created_by_id = Column(Integer, nullable=True)    # → users.id (stammdaten)
    notes = Column(Text, nullable=True)
    # Storno
    is_cancelled = Column(Boolean, default=False)
    cancelled_at = Column(DateTime, nullable=True)
    cancelled_by_id = Column(Integer, nullable=True)  # → users.id (stammdaten)

    member = relationship("Member", foreign_keys=[member_id],
                          primaryjoin="POSSale.member_id == Member.id")
    article = relationship("Article", foreign_keys=[article_id],
                           primaryjoin="POSSale.article_id == Article.id")
    created_by = relationship("User", foreign_keys=[created_by_id],
                              primaryjoin="POSSale.created_by_id == User.id")
    cancelled_by = relationship("User", foreign_keys=[cancelled_by_id],
                                primaryjoin="POSSale.cancelled_by_id == User.id")


class CashRegisterClose(Base):
    """Tagesabschluss / Kassenabschluss."""
    __tablename__ = "cash_register_closes"
    __table_args__ = {"schema": FINANZEN_SCHEMA}

    id = Column(Integer, primary_key=True, index=True)
    close_date = Column(Date, unique=True, nullable=False)
    # Soll-Beträge (aus POS berechnet)
    total_bar = Column(Float, default=0.0)
    total_karte = Column(Float, default=0.0)
    total_twint = Column(Float, default=0.0)
    total_brutto = Column(Float, default=0.0)
    total_netto = Column(Float, default=0.0)
    total_mwst = Column(Float, default=0.0)
    # Ist-Bestand Kasse (manuell)
    cash_counted = Column(Float, nullable=True)
    cash_difference = Column(Float, nullable=True)  # Ist minus Soll
    # Transaktionszähler
    transaction_count = Column(Integer, default=0)
    storno_count = Column(Integer, default=0)
    # MwSt-Aufschlüsselung
    mwst_normal = Column(Float, default=0.0)       # Normalsatz
    mwst_reduziert = Column(Float, default=0.0)     # reduzierter Satz
    netto_normal = Column(Float, default=0.0)
    netto_reduziert = Column(Float, default=0.0)
    # Meta – Cross-DB Referenz
    closed_by_id = Column(Integer, nullable=True)  # → users.id (stammdaten)
    closed_at = Column(DateTime, default=datetime.now)
    notes = Column(Text, nullable=True)

    closed_by = relationship("User", foreign_keys=[closed_by_id],
                             primaryjoin="CashRegisterClose.closed_by_id == User.id")
