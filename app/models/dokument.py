"""Unterschriebene Verträge (Scan oder Foto des Papiervertrags), als PDF abgelegt."""
from sqlalchemy import Column, Integer, String, Date, DateTime, Text
from datetime import datetime
from app.database import Base


class VertragsDokument(Base):
    """Ein hochgeladener, von Hand unterschriebener Vertrag eines Kunden.

    Die Datei liegt als PDF unter DATA_DIR/dokumente/vertraege/<member_id>/
    (nicht unter /uploads, das ohne Login erreichbar ist) und wird nur über
    eine geschützte Route ausgeliefert. `datei` ist relativ zu diesem Ordner.
    Löschen ist ein Soft-Delete: die Datei bleibt erhalten (Aufbewahrung).
    Keine Fremdschlüssel über Datenbanken hinweg, nur Ganzzahl-IDs.
    """
    __tablename__ = "vertrag_dokumente"
    __table_args__ = {"schema": "vertraege"}

    id = Column(Integer, primary_key=True, index=True)
    member_id = Column(Integer, nullable=False, index=True)
    contract_id = Column(Integer, nullable=True, index=True)
    bezeichnung = Column(String(120), nullable=False, default="Abovertrag")
    unterschrieben_am = Column(Date, nullable=True)
    notiz = Column(Text, nullable=True)

    datei = Column(String(300), nullable=False)
    original_name = Column(String(255), nullable=True)
    seiten = Column(Integer, nullable=True)
    groesse = Column(Integer, nullable=True)  # Bytes
    sha256 = Column(String(64), nullable=True)

    hochgeladen_von = Column(String(50), nullable=True)
    hochgeladen_am = Column(DateTime, default=datetime.now)
    geloescht_am = Column(DateTime, nullable=True)
    geloescht_von = Column(String(50), nullable=True)

    @property
    def groesse_text(self) -> str:
        n = self.groesse or 0
        if n >= 1024 * 1024:
            return f"{n / (1024 * 1024):.1f} MB".replace(".", ",")
        return f"{max(1, round(n / 1024))} KB"
