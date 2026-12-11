"""
Bodyline ERP – zentrale Konfiguration
=====================================
Alle Einstellungen kommen aus Umgebungsvariablen. Für den lokalen Betrieb
kann zusätzlich eine Datei ".env" im Projektordner liegen (Vorlage:
".env.example"). Bereits gesetzte Umgebungsvariablen haben Vorrang –
so lässt sich dieselbe App lokal und später in der Cloud (Docker o.ä.)
betreiben, ohne Code zu ändern.
"""
import os
import secrets
import sys
import time


def _project_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


PROJECT_DIR = _project_dir()


def _load_dotenv(path: str) -> None:
    """Minimaler .env-Parser (KEY=VALUE, # Kommentare), überschreibt nichts."""
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)


_load_dotenv(os.path.join(PROJECT_DIR, ".env"))


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_bool(name: str, default: bool = False) -> bool:
    val = _env(name)
    if not val:
        return default
    return val.lower() in ("1", "true", "yes", "ja", "on")


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


# ─── Zeitzone ───────────────────────────────────────────────────────────
# Cloud-Server laufen meist in UTC. Alle Zeitstempel (Check-in, Kasse, …)
# sollen aber Schweizer Lokalzeit sein. Auf Linux/macOS wird die
# Prozess-Zeitzone gesetzt, damit datetime.now() Lokalzeit liefert.
# Windows nutzt die Zeitzone des Rechners.
TIMEZONE = _env("TZ", "Europe/Zurich")
if hasattr(time, "tzset"):
    os.environ["TZ"] = TIMEZONE
    time.tzset()


# ─── Pfade ──────────────────────────────────────────────────────────────
DATA_DIR = _env("BODYLINE_DATA_DIR", os.path.join(PROJECT_DIR, "data"))
UPLOADS_DIR = _env("BODYLINE_UPLOADS_DIR", os.path.join(PROJECT_DIR, "uploads"))
BACKUPS_DIR = _env("BODYLINE_BACKUPS_DIR", os.path.join(PROJECT_DIR, "backups"))
for _d in (DATA_DIR, UPLOADS_DIR, BACKUPS_DIR):
    os.makedirs(_d, exist_ok=True)


# ─── Webserver ──────────────────────────────────────────────────────────
HOST = _env("HOST", "127.0.0.1")
PORT = _env_int("PORT", 8000)
# Hinter HTTPS (Cloud) auf "true" setzen, damit das Session-Cookie nur
# verschlüsselt übertragen wird.
COOKIE_SECURE = _env_bool("COOKIE_SECURE", False)
# Weitere Adressen, von denen Formulare kommen dürfen (Komma-getrennt, z.B.
# "https://erp.bodyline.ch"). Die eigene Adresse und PORTAL_URL gelten immer.
CSRF_TRUSTED_ORIGINS = [o.strip() for o in _env("CSRF_TRUSTED_ORIGINS").split(",") if o.strip()]
# Läuft der Server nur auf diesem Rechner? Dann sind die Standard-Passwörter
# (admin123/empfang123) für die erste Anmeldung erlaubt – danach muss man sie
# ändern. Im Netzwerk/in der Cloud werden sie nie angenommen.
NUR_LOKAL = HOST in ("127.0.0.1", "localhost", "::1")
# Startpasswörter für neue Installationen bzw. zum Ersetzen eines noch
# gesetzten Standard-Passworts (beim Start). Leer = siehe NUR_LOKAL.
ADMIN_PASSWORT = _env("BODYLINE_ADMIN_PASSWORT")
EMPFANG_PASSWORT = _env("BODYLINE_EMPFANG_PASSWORT")


def _secret_key() -> str:
    """SECRET_KEY aus der Umgebung, sonst einmalig zufällig erzeugen und im
    Datenordner speichern (damit Logins einen Neustart überleben)."""
    key = _env("SECRET_KEY")
    if key:
        return key
    path = os.path.join(DATA_DIR, ".secret_key")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            stored = fh.read().strip()
        if stored:
            return stored
    key = secrets.token_urlsafe(48)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(key)
    return key


SECRET_KEY = _secret_key()


# ─── Check-in ───────────────────────────────────────────────────────────
# Pflichtenheft 2.5.2: Vergessener Check-out wird auf Check-in + 60 Min.
# gesetzt. Damit Mitglieder, die länger als eine Stunde trainieren, beim
# Hinausgehen nicht neu eingecheckt werden, gilt ein Check-in erst nach
# dieser Wartezeit (oder ab dem Folgetag) als "vergessen".
AUTO_CHECKOUT_DAUER_MIN = _env_int("AUTO_CHECKOUT_DAUER_MIN", 60)
AUTO_CHECKOUT_NACH_MIN = _env_int("AUTO_CHECKOUT_NACH_MIN", 240)
# Zweiter Scan derselben Person innerhalb dieser Zeit wird ignoriert (kein
# sofortiges Auschecken, wenn der Scanner doppelt liest oder jemand nochmals scannt)
KIOSK_DOPPELSCAN_SEK = _env_int("KIOSK_DOPPELSCAN_SEK", 120)


# ─── Mehrwertsteuer (Schweiz, gültig seit 1.1.2024) ─────────────────────
MWST_NORMAL = 8.1
MWST_REDUZIERT = 2.6
MWST_SAETZE = (MWST_NORMAL, MWST_REDUZIERT, 0.0)


# ─── Firmendaten (Rechnungen, QR-Rechnung) ──────────────────────────────
FIRMA_NAME = _env("FIRMA_NAME", "Bodyline Fitness Center")
FIRMA_STRASSE = _env("FIRMA_STRASSE", "Güterstrasse")
FIRMA_HAUSNR = _env("FIRMA_HAUSNR", "14")
FIRMA_PLZ = _env("FIRMA_PLZ", "3550")
FIRMA_ORT = _env("FIRMA_ORT", "Langnau")
FIRMA_LAND = _env("FIRMA_LAND", "CH")
FIRMA_TELEFON = _env("FIRMA_TELEFON", "034 402 19 33")
FIRMA_EMAIL = _env("FIRMA_EMAIL", "info@bodyline.ch")
FIRMA_MWST_NR = _env("FIRMA_MWST_NR", "CHE-123.456.789 MWST")
# IBAN oder QR-IBAN des Bodyline-Kontos. Leer = kein QR-Zahlteil.
FIRMA_IBAN = _env("FIRMA_IBAN", "")


# ─── Tarif 595 (Rückforderungsbelege für die Krankenkasse) ──────────────
# Bodyline erstellt die Belege selbst (PDF, Barcodeblatt, XML 5.0).
# ZSR und GLN des Betriebs sind für jeden Beleg Pflicht (Wegleitung 3.1):
# ohne beide lassen sich Belege prüfen, aber nicht erstellen.
FIRMA_ZSR = _env("FIRMA_ZSR", "Y005289")
FIRMA_GLN = _env("FIRMA_GLN", "")
# Kanton des Betriebs (Behandlungskanton im XML)
FIRMA_KANTON = _env("FIRMA_KANTON", "BE")
# "1" = nach einem erfolgreichen Abo-Verkauf den Beleg automatisch erstellen,
# sofern alle Daten vollständig sind. Fehler brechen den Verkauf nie ab.
TARIF595_AUTO = _env_bool("TARIF595_AUTO", False)


# ─── Bankanbindung (EBICS) ──────────────────────────────────────────────
# Kontoauszüge (camt.053) per EBICS über den lokalen Sidecar (ebics-sidecar/,
# Docker, nur 127.0.0.1). Doku: docs/EBICS.md
EBICS_SIDECAR_URL = _env("EBICS_SIDECAR_URL", "http://127.0.0.1:8077").rstrip("/")
EBICS_SIDECAR_TIMEOUT = _env_int("EBICS_SIDECAR_TIMEOUT", 90)
# Passwort, mit dem der Sidecar die EBICS-Schlüssel (Keyring) verschlüsselt.
# Nur hier (Umgebung/.env), nie in der Datenbank. Mindestens 8 Zeichen.
# Nach dem Einrichten nicht mehr ändern, sonst lassen sich die Schlüssel
# nicht mehr öffnen.
EBICS_KEYRING_PASSWORD = os.environ.get("EBICS_KEYRING_PASSWORD", "")
# "1" = Kontoauszüge automatisch abrufen (alle EBICS_AUTO_STUNDEN Stunden)
EBICS_AUTO = _env_bool("EBICS_AUTO", False)
EBICS_AUTO_STUNDEN = _env_int("EBICS_AUTO_STUNDEN", 6)
# Zeitraum eines Abrufs in Tagen (Doppelte werden erkannt)
EBICS_ABRUF_TAGE = _env_int("EBICS_ABRUF_TAGE", 30)


# ─── Kundenportal ───────────────────────────────────────────────────────
# Öffentliche Adresse für Links in E-Mails (z. B. https://portal.bodyline.ch).
# Leer = Adresse aus der aktuellen Anfrage (lokal: http://127.0.0.1:8000).
PORTAL_URL = _env("PORTAL_URL", "").rstrip("/")
# So lange bleibt ein Gerät angemeldet (Tage), danach neuer Code nötig.
PORTAL_SITZUNG_TAGE = _env_int("PORTAL_SITZUNG_TAGE", 180)
# Gültigkeit: Anmelde-Link/Code (Minuten), Einladung «Daten ergänzen» (Tage)
PORTAL_LOGIN_MINUTEN = _env_int("PORTAL_LOGIN_MINUTEN", 15)
PORTAL_EINLADUNG_TAGE = _env_int("PORTAL_EINLADUNG_TAGE", 7)

# ─── E-Mail-Versand (SMTP) ──────────────────────────────────────────────
# Leer = kein Versand; Links werden dann am Bildschirm angezeigt (QR/Kopieren).
SMTP_HOST = _env("SMTP_HOST", "")
SMTP_PORT = _env_int("SMTP_PORT", 587)
SMTP_USER = _env("SMTP_USER", "")
SMTP_PASSWORD = _env("SMTP_PASSWORD", "")
SMTP_FROM = _env("SMTP_FROM", "")           # leer = FIRMA_EMAIL
# starttls (Port 587) | ssl (Port 465) | none (nur lokal/Test)
SMTP_SICHERHEIT = _env("SMTP_SICHERHEIT", "starttls").lower()
