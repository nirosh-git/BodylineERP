"""
Setzt die Standard-Passwörter der Default-Benutzer zurück.
Nötig wenn bcrypt-Hashes inkompatibel sind (z.B. nach passlib → bcrypt Migration).

Aufruf: python reset_passwords.py
"""
import os
import sys

# Pfade setzen
os.environ["BODYLINE_DATA_DIR"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

from app.database import SessionLocal
from app.models.user import User
from app.auth import hash_password

db = SessionLocal()
try:
    admin = db.query(User).filter(User.username == "admin").first()
    if admin:
        admin.password_hash = hash_password("admin123")
        print(f"Admin-Passwort zurueckgesetzt (admin123)")

    empfang = db.query(User).filter(User.username == "empfang").first()
    if empfang:
        empfang.password_hash = hash_password("empfang123")
        print(f"Empfang-Passwort zurueckgesetzt (empfang123)")

    db.commit()
    print("Fertig! Passwoerter wurden aktualisiert.")
except Exception as e:
    db.rollback()
    print(f"Fehler: {e}")
finally:
    db.close()
