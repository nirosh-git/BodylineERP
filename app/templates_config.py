"""Shared Jinja2Templates instance with automatic context injection."""
import os
import sys
from datetime import date
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse


def _get_base_dir():
    if getattr(sys, 'frozen', False):
        return sys._MEIPASS
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


BASE_DIR = _get_base_dir()


class BodylineTemplates(Jinja2Templates):
    """Jinja2Templates subclass that injects 'today' into every response."""

    def TemplateResponse(self, name: str, context: dict, **kwargs) -> HTMLResponse:
        if "today" not in context:
            context["today"] = date.today()
        return super().TemplateResponse(name, context, **kwargs)


templates = BodylineTemplates(directory=os.path.join(BASE_DIR, "app", "templates"))

# MwSt-Sätze zentral aus der Konfiguration (in allen Vorlagen verfügbar)
from app.config import MWST_NORMAL, MWST_REDUZIERT  # noqa: E402
templates.env.globals["mwst_satz_normal"] = MWST_NORMAL
templates.env.globals["mwst_satz_reduziert"] = MWST_REDUZIERT

# CSRF: {{ csrf_feld() }} in jedes POST-Formular, {{ csrf_token() }} für fetch()
from app.security import csrf_feld, csrf_token  # noqa: E402
templates.env.globals["csrf_feld"] = csrf_feld
templates.env.globals["csrf_token"] = csrf_token


def get_templates() -> BodylineTemplates:
    return templates


# ─── Schweizer Formatierung ──────────────────────────────────────────────
_WOCHENTAGE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
_MONATE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
           "August", "September", "Oktober", "November", "Dezember"]


def _datum_lang(d):
    """Donnerstag, 10. Dezember 2026"""
    if not d:
        return ""
    return f"{_WOCHENTAGE[d.weekday()]}, {d.day}. {_MONATE[d.month - 1]} {d.year}"


def _monat(d):
    return f"{_MONATE[d.month - 1]} {d.year}" if d else ""


def _chf(value, prefix=True):
    """1234.5 -> CHF 1'234.50"""
    try:
        s = f"{float(value or 0):,.2f}".replace(",", "'")
    except (TypeError, ValueError):
        s = "0.00"
    return f"CHF {s}" if prefix else s


templates.env.filters["datum_lang"] = _datum_lang
templates.env.filters["monat"] = _monat
templates.env.filters["chf"] = _chf


def _portal_anfragen_offen() -> int:
    """Offene Bestellungen/Änderungswünsche aus dem Kundenportal (Badge im Menü)."""
    try:
        from app.database import SessionLocal
        from app.models.portal import PortalAnfrage
        db = SessionLocal()
        try:
            return db.query(PortalAnfrage).filter(PortalAnfrage.status == "offen").count()
        finally:
            db.close()
    except Exception:
        return 0


templates.env.globals["portal_anfragen_offen"] = _portal_anfragen_offen
