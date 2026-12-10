from sqlalchemy import Column, Integer, String, Boolean, DateTime, Date, Text, ForeignKey, Table
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database import Base

member_category = Table(
    "member_category",
    Base.metadata,
    Column("member_id", Integer, ForeignKey("members.id"), primary_key=True),
    Column("category_id", Integer, ForeignKey("categories.id"), primary_key=True),
)


class Category(Base):
    __tablename__ = "categories"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    parent_id = Column(Integer, ForeignKey("categories.id"), nullable=True)
    is_hauptrubrik = Column(Boolean, default=False)

    parent = relationship("Category", remote_side=[id], back_populates="children")
    children = relationship("Category", back_populates="parent")
    members = relationship("Member", secondary=member_category, back_populates="categories")


# Keep MemberCategory alias for import compatibility
MemberCategory = member_category


class Member(Base):
    __tablename__ = "members"

    id = Column(Integer, primary_key=True, index=True)
    kundennummer = Column(String(10), nullable=True, unique=True, index=True)

    # Personal data
    firma = Column(String(100), nullable=True)
    anrede = Column(String(20), nullable=True)
    vorname = Column(String(100), nullable=True)
    nachname = Column(String(100), nullable=False)
    zusatz = Column(String(100), nullable=True)

    # Address
    strasse = Column(String(150), nullable=True)
    hausnr = Column(String(20), nullable=True)
    land = Column(String(5), default="CH")
    plz = Column(String(10), nullable=True)
    ort = Column(String(100), nullable=True)

    # Contact
    telefon_privat = Column(String(30), nullable=True)
    telefon_geschaeft = Column(String(30), nullable=True)
    mobile = Column(String(30), nullable=True)
    email = Column(String(150), nullable=True, index=True)

    # Additional
    geburtsdatum = Column(Date, nullable=True)
    notizen = Column(Text, nullable=True)
    photo_path = Column(String(300), nullable=True)

    # Krankenkasse (Tarif 595 / Rückforderungsbeleg)
    geschlecht = Column(String(10), nullable=True)  # male | female | NULL = aus Anrede
    ahv_nr = Column(String(20), nullable=True)  # 756.XXXX.XXXX.XX
    versicherten_nr = Column(String(35), nullable=True)
    krankenkasse = Column(String(80), nullable=True)
    krankenkasse_gln = Column(String(13), nullable=True)

    # Kundenportal: QR-Ausweis (Version erhöhen = alte QR-Codes ungültig)
    qr_version = Column(Integer, default=1)

    # Roles
    is_kunde = Column(Boolean, default=True)

    # Status
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    # Relationships
    categories = relationship("Category", secondary=member_category, back_populates="members")
    # Cross-DB Relationships – primaryjoin nötig da andere Schemas
    contracts = relationship("MemberContract", back_populates="member",
                             foreign_keys="[MemberContract.member_id]",
                             primaryjoin="Member.id == MemberContract.member_id")
    checkins = relationship("CheckIn", back_populates="member",
                            foreign_keys="[CheckIn.member_id]",
                            primaryjoin="Member.id == CheckIn.member_id")
    invoices = relationship("Invoice", back_populates="member",
                            foreign_keys="[Invoice.member_id]",
                            primaryjoin="Member.id == Invoice.member_id")

    @property
    def full_name(self):
        parts = []
        if self.vorname:
            parts.append(self.vorname)
        if self.nachname:
            parts.append(self.nachname)
        return " ".join(parts) if parts else self.nachname or ""

    @property
    def gender_t595(self):
        """male/female für den Tarif-595-Beleg: Feld Geschlecht, sonst aus der Anrede."""
        if self.geschlecht in ("male", "female"):
            return self.geschlecht
        return {"Herr": "male", "Frau": "female"}.get((self.anrede or "").strip())

    @property
    def display_name(self):
        if self.firma:
            return self.firma
        return self.full_name
