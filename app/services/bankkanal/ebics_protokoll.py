"""Portiert aus erp-techprax utils/ebics_protokoll.py.

Antworten der Bank aus EBICS lesen: Kundenprotokoll (HAC, pain.002) und freigeschaltete
Auftragsarten (HAA). Bewusst tolerant (Namensräume und Versionen unterscheiden sich je Bank):
gesucht wird über die lokalen Elementnamen; was nicht passt, bleibt als Rohtext sichtbar.

Quelle Ablauf: Swiss Market Practice Guidelines EBICS 3.0 (SIX), Kap. 6.3 «Kundenprotokoll»:
alle Aktionen beim Senden, Abholen und Unterschreiben als pain.002, abholbar mit HAC.
"""
from __future__ import annotations

from xml.etree import ElementTree as ET


def _lokal(tag: str) -> str:
    return tag.rsplit('}', 1)[-1]


def _kinder(el, name):
    return [k for k in el.iter() if _lokal(k.tag) == name]


def _text(el, name) -> str:
    for k in el.iter():
        if _lokal(k.tag) == name and (k.text or '').strip():
            return k.text.strip()
    return ''


def _xml(daten: bytes | str):
    if isinstance(daten, bytes):
        daten = daten.decode('utf-8', errors='replace')
    try:
        return ET.fromstring(daten.lstrip('﻿').strip())
    except ET.ParseError:
        return None


def lies_protokoll(dateien: list) -> list[dict]:
    """HAC (pain.002) → [{'auftrag', 'status', 'codes', 'texte', 'zeit'}], neueste zuerst wenn datiert."""
    eintraege = []
    for d in dateien or []:
        wurzel = _xml(d)
        if wurzel is None:
            continue
        zeit = _text(wurzel, 'CreDtTm')
        bloecke = _kinder(wurzel, 'OrgnlPmtInfAndSts') or _kinder(wurzel, 'OrgnlGrpInfAndSts')
        for b in bloecke:
            codes = [c.text.strip() for c in b.iter() if _lokal(c.tag) == 'Cd' and (c.text or '').strip()]
            texte = [t.text.strip() for t in b.iter() if _lokal(t.tag) == 'AddtlInf' and (t.text or '').strip()]
            eintraege.append({
                'auftrag': _text(b, 'OrgnlPmtInfId') or _text(b, 'OrgnlMsgId'),
                'status': _text(b, 'PmtInfSts') or _text(b, 'GrpSts'),
                'codes': codes[:10],
                'texte': [t[:300] for t in texte[:10]],
                'zeit': _text(b, 'DtTm') or _text(b, 'CreDtTm') or zeit,
            })
    eintraege.sort(key=lambda e: e['zeit'] or '', reverse=True)
    return eintraege


def lies_auftragsarten(dateien: list) -> list[dict]:
    """HAA → [{'service', 'scope', 'option', 'msg', 'version', 'container'}]."""
    aus = []
    for d in dateien or []:
        wurzel = _xml(d)
        if wurzel is None:
            continue
        for s in _kinder(wurzel, 'Service'):
            msg = next((k for k in s.iter() if _lokal(k.tag) == 'MsgName'), None)
            cont = next((k for k in s.iter() if _lokal(k.tag) == 'Container'), None)
            aus.append({
                'service': _text(s, 'ServiceName'),
                'scope': _text(s, 'Scope'),
                'option': _text(s, 'ServiceOption'),
                'msg': (msg.text or '').strip() if msg is not None else '',
                'version': msg.get('version', '') if msg is not None else '',
                'container': (cont.get('containerType') or (cont.text or '').strip()) if cont is not None else '',
            })
    return aus


def camt053_versionen(arten: list[dict]) -> list[str]:
    """Freigeschaltete Versionen von camt.053 (EOP, CH), z.B. ['08', '04']. Leer = unbekannt/keine."""
    return sorted({a['version'] or '?' for a in arten if a['msg'] == 'camt.053'}, reverse=True)
