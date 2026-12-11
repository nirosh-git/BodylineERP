"""Mitgliederfotos sicher aus uploads/photos lesen."""
import os
import re

from app.config import UPLOADS_DIR

_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,120}$")


def foto_datei(name: str) -> str | None:
    """Pfad eines Fotos in uploads/photos – nur einfache Dateinamen, kein ../"""
    if not name or not _NAME.match(name) or name.startswith("."):
        return None
    basis = os.path.realpath(os.path.join(UPLOADS_DIR, "photos"))
    pfad = os.path.realpath(os.path.join(basis, name))
    if os.path.dirname(pfad) != basis or not os.path.isfile(pfad):
        return None
    return pfad
