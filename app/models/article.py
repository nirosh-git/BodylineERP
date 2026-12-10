from sqlalchemy import Column, Integer, String, Float, Boolean, Text
from app.database import Base
from app.config import MWST_NORMAL


class Article(Base):
    __tablename__ = "articles"
    __table_args__ = {"schema": "artikel"}

    id = Column(Integer, primary_key=True, index=True)
    art_nr = Column(String(50), nullable=True, unique=True, index=True)
    name = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    # Types: abo, service, product
    article_type = Column(String(20), default="product")
    price = Column(Float, default=0.0)
    vat_rate = Column(Float, default=MWST_NORMAL)  # 8.1% normal, 2.6% reduziert, 0% befreit (seit 2024)
    unit = Column(String(20), default="Stk")
    # Schweizer KMU-Kontenplan: Buchungskonto für die Buchhaltung
    booking_account = Column(String(10), default="3400")  # 3400=Dienstleistungserlöse, 3200=Handelswarenerlöse
    is_active = Column(Boolean, default=True)
