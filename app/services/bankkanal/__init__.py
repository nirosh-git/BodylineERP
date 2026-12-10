"""Bankkanal: gemeinsame Schnittstelle aller Wege, auf denen Kontoauszüge ins ERP kommen.

Architektur nach erp-techprax docs/BANKANBINDUNG-PLAN.md («Bankkanal»): Jeder
Kanal liefert für einen Zeitraum eine Liste camt-XML-Dokumente. Parser
(camt.py), Ablage und Abgleich (app/services/bankabgleich.py) sind für alle
Kanäle gleich.

Kanäle:
- DateiKanal (datei.py): Upload camt.053/054-XML oder ZIP aus dem E-Banking.
- EbicsKanal (ebics.py): Abruf per EBICS über den lokalen Sidecar.
(CSV/Excel läuft weiter über app/services/bank_import_service.py.)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import List, Optional, Protocol, Tuple


@dataclass
class Abruf:
    """Ergebnis eines Kanals: camt-Dokumente als (Dateiname, Inhalt)."""
    dateien: List[Tuple[str, bytes]] = field(default_factory=list)
    version: Optional[str] = None
    hinweise: List[str] = field(default_factory=list)
    quelle: str = "datei"


class Bankkanal(Protocol):
    name: str

    def auszuege_holen(self, von: date, bis: date) -> Abruf: ...
