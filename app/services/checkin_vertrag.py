"""
Check-in ↔ Vertrag: welcher Vertrag gewährt den Zutritt?

Jeder Check-in speichert den Vertrag, der den Zutritt gewährt hat
(CheckIn.contract_id, schlichte Integer-Id, kein Fremdschlüssel über
Datenbankdateien hinweg). Die Buchhaltung löst Mehrfach-/Punktekarten über
diese Verknüpfung nach Eintritten auf.

Auswahlregel, wenn mehrere Verträge gleichzeitig gültig sind
(gilt für den Kiosk und für die nachträgliche Zuordnung alter Check-ins):
  1. Zeit-Abos vor Mehrfach-/Punktekarten – solange ein Abo den Besuch deckt,
     wird kein Eintritt einer Karte verbraucht.
  2. Innerhalb derselben Art der Vertrag, der zuerst endet (unbefristet zuletzt),
     damit eine bald ablaufende Karte zuerst aufgebraucht wird.
  3. Dann der früher begonnene, zuletzt die kleinere Vertrags-Id
     (eindeutig, unabhängig von der Reihenfolge in der Datenbank).
"""
from __future__ import annotations

from datetime import date, datetime, time
from typing import Iterable, List, Optional


def ist_punktekarte(contract) -> bool:
    ct = getattr(contract, "contract_type", None)
    return bool(ct is not None and ct.is_punktekarte)


def prioritaet(contract) -> tuple:
    """Sortierschlüssel: kleiner = bevorzugt (siehe Modul-Docstring)."""
    return (
        1 if ist_punktekarte(contract) else 0,
        contract.end_date or date.max,
        contract.start_date or date.min,
        contract.id or 0,
    )


def sortiert(contracts: Iterable) -> List:
    return sorted(contracts, key=prioritaet)


def _im_zeitfenster(ct, t: time) -> bool:
    """Zeitfenster der Vertragsart (wie beim Kiosk, auf die Minute)."""
    try:
        tf_h, tf_m = map(int, (ct.time_from or "00:00").split(":"))
        tt_h, tt_m = map(int, (ct.time_to or "23:59").split(":"))
    except Exception:  # noqa: BLE001 – unlesbares Fenster sperrt nicht (wie Kiosk)
        return True
    t = t.replace(second=0, microsecond=0)
    return time(tf_h, tf_m) <= t <= time(tt_h, tt_m)


def gueltig_am(contract, zeitpunkt: datetime) -> bool:
    """War der Vertrag zum Zeitpunkt nutzbar? (für die nachträgliche Zuordnung)

    Laufzeit start_date..end_date (inklusive, wie MemberContract.is_valid),
    nicht im Time-Stop. Ein inaktiver (beendeter) Vertrag zählt nur bis zu
    seinem Enddatum – «Beenden» setzt end_date auf den Beendigungstag; ohne
    Enddatum ist unbekannt, seit wann er inaktiv ist, er zählt dann nicht.
    Zeitfenster der Vertragsart wie am Kiosk (gilt nicht für Punktekarten).
    """
    d = zeitpunkt.date()
    if contract.start_date is None or contract.start_date > d:
        return False
    if contract.end_date is not None and contract.end_date < d:
        return False
    if not contract.is_active and contract.end_date is None:
        return False
    if contract.paused_from and contract.paused_to and contract.paused_from <= d <= contract.paused_to:
        return False
    ct = getattr(contract, "contract_type", None)
    if ct is not None and not ct.is_punktekarte and not _im_zeitfenster(ct, zeitpunkt.time()):
        return False
    return True


def waehle(kandidaten: Iterable) -> Optional[object]:
    """Bevorzugten Vertrag aus bereits gültigen Kandidaten wählen."""
    ks = sortiert(kandidaten)
    return ks[0] if ks else None
