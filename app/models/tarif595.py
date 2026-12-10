"""Tarif-595-Rückforderungsbelege (von Bodyline selbst erstellt)."""
from sqlalchemy import Column, Integer, String, Float, Boolean, Date, DateTime, Text, JSON
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database import Base
from app.models.invoice import FINANZEN_SCHEMA


class Tarif595Beleg(Base):
    """Ein Rückforderungsbeleg nach Tarif 595.

    Bestätigte Belege sind unveränderlich (Wegleitung Kap. 6): Kunden- und
    Betriebsangaben werden beim Erstellen in `data` eingefroren, das XML in
    `xml` gespeichert. Korrektur = Storno + neuer Beleg mit neuer Nummer.
    Die Rechnungsnummer ist fortlaufend je Betrieb (Wegleitung 3.16) und wird
    nie wiederverwendet, auch nicht nach einem Storno.
    status: confirmed | cancelled | error (error = Protokoll eines gescheiterten
    automatischen Versuchs, ohne Nummer).
    """
    __tablename__ = "tarif595_belege"
    __table_args__ = {"schema": FINANZEN_SCHEMA}

    id = Column(Integer, primary_key=True, index=True)
    member_id = Column(Integer, nullable=False, index=True)       # → members.id (stammdaten)
    contract_id = Column(Integer, nullable=True, index=True)      # → member_contracts.id (vertraege)
    invoice_id = Column(Integer, nullable=True)                   # → invoices.id (Bodyline-Rechnung)
    invoice_no = Column(Integer, nullable=True, unique=True)      # Tarif-595-Rechnungsnummer
    guid = Column(String(32), nullable=True, index=True)          # XML request@guid / QR
    external_ref = Column(String(80), nullable=True, index=True)  # Bodyline-Rechnungs-/Vertragsnummer
    tariff_code = Column(String(4), nullable=True)
    quantity = Column(Integer, nullable=True)
    amount = Column(Float, nullable=True)
    invoice_date = Column(Date, nullable=True)
    valid_from = Column(Date, nullable=True)
    valid_to = Column(Date, nullable=True)
    status = Column(String(20), default="confirmed", nullable=False)
    xml_ok = Column(Boolean, default=False)
    xml_error = Column(Text, nullable=True)   # fehlende XML-Angabe bzw. Fehlermeldung (status=error)
    data = Column(JSON, nullable=True)        # eingefrorene Beleg- und Betriebsangaben
    xml = Column(Text, nullable=True)         # generalInvoiceRequest 5.0
    created_at = Column(DateTime, default=datetime.now)
    cancelled_at = Column(DateTime, nullable=True)

    member = relationship("Member", foreign_keys=[member_id],
                          primaryjoin="Tarif595Beleg.member_id == Member.id", viewonly=True)
    contract = relationship("MemberContract", foreign_keys=[contract_id],
                            primaryjoin="Tarif595Beleg.contract_id == MemberContract.id", viewonly=True)
