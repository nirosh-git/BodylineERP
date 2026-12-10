"""Datei-Kanal: camt.053/054-XML oder ZIP (mit mehreren XML) aus dem E-Banking hochladen.

Rückfall, wenn EBICS (noch) nicht eingerichtet ist oder der Sidecar nicht läuft.
"""
from __future__ import annotations

import io
import zipfile
from datetime import date
from typing import List, Tuple

from . import Abruf
from .camt import ist_camt

MAX_DATEIEN = 500
MAX_GROESSE = 20 * 1024 * 1024        # 20 MB entpackt je Datei


class DateiFehler(ValueError):
    pass


def entpacken(name: str, inhalt: bytes) -> List[Tuple[str, bytes]]:
    """XML direkt, ZIP → enthaltene XML-Dateien (auch verschachtelte ZIP eine Stufe tief)."""
    if inhalt[:2] == b"PK":
        try:
            zf = zipfile.ZipFile(io.BytesIO(inhalt))
        except zipfile.BadZipFile as e:
            raise DateiFehler(f"{name}: ZIP-Datei ist beschädigt.") from e
        out = []
        for info in zf.infolist():
            if info.is_dir() or info.file_size > MAX_GROESSE:
                continue
            daten = zf.read(info)
            if daten[:2] == b"PK":
                out.extend(entpacken(info.filename, daten))
            elif info.filename.lower().endswith(".xml") or ist_camt(daten):
                out.append((info.filename, daten))
            if len(out) > MAX_DATEIEN:
                raise DateiFehler(f"{name}: zu viele Dateien im ZIP.")
        if not out:
            raise DateiFehler(f"{name}: keine camt-XML-Datei im ZIP gefunden.")
        return out
    return [(name, inhalt)]


def ist_camt_upload(name: str, inhalt: bytes) -> bool:
    n = (name or "").lower()
    return n.endswith((".xml", ".zip")) or inhalt[:2] == b"PK" or ist_camt(inhalt)


class DateiKanal:
    """Bankkanal aus hochgeladenen Dateien (der Zeitraum ist durch die Dateien gegeben)."""
    name = "datei"

    def __init__(self, dateien: List[Tuple[str, bytes]]):
        self._dateien = dateien

    def auszuege_holen(self, von: date = None, bis: date = None) -> Abruf:
        out: List[Tuple[str, bytes]] = []
        for name, inhalt in self._dateien:
            out.extend(entpacken(name, inhalt))
        return Abruf(dateien=out, quelle="datei")
