"""EBICS-Kanal: HTTP-Client zum lokalen Sidecar (ebics-sidecar/, PHP, nur 127.0.0.1).

Portiert aus erp-techprax utils/ebics_client.py (ohne pain.001-Upload, den
braucht Bodyline nicht). Nur Standardbibliothek (urllib), keine Zusatzpakete.

- Der Sidecar kapselt ebics-api/ebics-client-php (EBICS 3.0, Schweiz) und hält
  die Schlüssel (Keyring) je Verbindung in seinem Volume.
- Das Keyring-Passwort kommt nur aus EBICS_KEYRING_PASSWORD (Umgebung). Es wird
  bei jedem Aufruf mitgeschickt, nie gespeichert und nie protokolliert.
- camt.053: zuerst ISO-Version 2019 («08»), lehnt die Bank das ab, Version
  2009 («04»). «Keine Daten» (EBICS 090005) ist kein Fehler.
"""
from __future__ import annotations

import base64
import json
import socket
import urllib.error
import urllib.request
from datetime import date
from typing import List, Optional

from app import config

from . import Abruf


class EbicsSidecarError(Exception):
    """Fehler vom Sidecar oder von der Bank (EBICS-Antwortcode)."""

    def __init__(self, message, code=None, meaning=None, http=None, unerreichbar=False):
        super().__init__(message)
        self.code = code
        self.meaning = meaning
        self.http = http
        self.unerreichbar = unerreichbar


STARTHINWEIS = ("Der EBICS-Dienst (Sidecar) läuft nicht. Starten: im Ordner «ebics-sidecar» "
                "«docker compose up -d --build» ausführen (siehe docs/EBICS.md). "
                "Der Datei-Upload funktioniert auch ohne.")


def _url() -> str:
    return (config.EBICS_SIDECAR_URL or "http://127.0.0.1:8077").rstrip("/")


def passwort() -> str:
    return config.EBICS_KEYRING_PASSWORD or ""


def passwort_ok() -> bool:
    return len(passwort()) >= 8


def _sauber(text: str) -> str:
    """Geheimnisse aus Meldungen entfernen (Vorsicht, falls die Bank etwas zurückspiegelt)."""
    pw = passwort()
    text = str(text or "")
    if pw:
        text = text.replace(pw, "***")
    return text[:500]


def _anfrage(methode: str, pfad: str, payload: Optional[dict] = None, timeout: Optional[int] = None) -> dict:
    url = f"{_url()}{pfad}"
    daten = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=daten, method=methode,
                                 headers={"Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout or config.EBICS_SIDECAR_TIMEOUT) as resp:
            status, roh = resp.status, resp.read()
    except urllib.error.HTTPError as e:            # Sidecar antwortet mit 4xx/5xx + JSON
        status, roh = e.code, e.read()
    except (urllib.error.URLError, socket.timeout, ConnectionError, OSError) as e:
        grund = getattr(e, "reason", e)
        raise EbicsSidecarError(f"Sidecar nicht erreichbar ({_url()}): {_sauber(grund)}",
                                unerreichbar=True) from None
    try:
        data = json.loads(roh.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        raise EbicsSidecarError(f"Ungültige Sidecar-Antwort (HTTP {status})", http=status) from None
    if not data.get("ok"):
        meldung = data.get("message") or data.get("error") or "Unbekannter Sidecar-Fehler"
        raise EbicsSidecarError(_sauber(meldung), code=data.get("code"),
                                meaning=_sauber(data.get("meaning") or "") or None, http=status)
    return data


def _post(pfad: str, payload: dict) -> dict:
    return _anfrage("POST", pfad, payload)


def verbindung_payload(v, extra: Optional[dict] = None) -> dict:
    """Payload aus einer EbicsVerbindung + Passwort aus der Umgebung."""
    if not passwort_ok():
        raise EbicsSidecarError("EBICS_KEYRING_PASSWORD fehlt oder ist kürzer als 8 Zeichen "
                                "(in .env bzw. Umgebung setzen und Bodyline neu starten).")
    payload = {
        "connection_id": v.connection_id,
        "host_id": v.host_id,
        "host_url": v.host_url,
        "partner_id": v.partner_id,
        "user_id": v.user_id,
        "version": v.version or "VERSION_30",
        "is_certified": bool(v.is_certified if v.is_certified is not None else True),
        "password": passwort(),
    }
    if extra:
        payload.update(extra)
    return payload


# ── Operationen ───────────────────────────────────────────────────────────────

def health() -> dict:
    return _anfrage("GET", "/health", timeout=5)


def erreichbar() -> dict:
    """{'ok': bool, 'info': dict|None, 'fehler': str|None} – wirft nie."""
    try:
        h = health()
        return {"ok": bool(h.get("ok")), "info": h, "fehler": None}
    except EbicsSidecarError as e:
        return {"ok": False, "info": None, "fehler": str(e)}


def keyring_info(v) -> dict:
    return _post("/keyring/info", {"connection_id": v.connection_id, "version": v.version or "VERSION_30"})


def keyring_create(v) -> dict:
    """Erzeugt die drei EBICS-Schlüssel (A006/E002/X002) und speichert den Keyring im Sidecar."""
    return _post("/keyring/create", verbindung_payload(v))


def bank_letter(v, fmt: str = "pdf") -> dict:
    """INI-/HIA-Brief (txt|html|pdf) zum Ausdrucken, Unterschreiben und Senden an die Bank."""
    return _post("/bank-letter", verbindung_payload(v, {"format": fmt}))


def bank_letter_pdf(v) -> bytes:
    res = bank_letter(v, "pdf")
    return base64.b64decode(res.get("content_base64") or b"")


def ini(v) -> dict:
    return _post("/ini", verbindung_payload(v))


def hia(v) -> dict:
    return _post("/hia", verbindung_payload(v))


def hpb(v) -> dict:
    """Bank-Schlüssel abholen (erst nach Freischaltung durch die Bank möglich)."""
    return _post("/hpb", verbindung_payload(v))


def download(v, btf: dict, start: Optional[str] = None, end: Optional[str] = None,
             parser_format: Optional[str] = None) -> List[bytes]:
    """BTD-Download (z.B. camt.053). Gibt die Datei-Inhalte (ZIP bereits entpackt) als Bytes zurück."""
    extra = {"btf": btf}
    if start:
        extra["start"] = start
    if end:
        extra["end"] = end
    if parser_format:
        extra["parser_format"] = parser_format
    data = _post("/download", verbindung_payload(v, extra))
    return [base64.b64decode(b) for b in data.get("files_base64", [])]


def auftragsarten(v) -> List[bytes]:
    """HAA: für den Teilnehmer freigeschaltete Auftragsarten (BTF-Liste der Bank)."""
    data = _post("/haa", verbindung_payload(v))
    return [base64.b64decode(b) for b in data.get("files_base64", [])]


def protokoll_abholen(v, start: Optional[str] = None, end: Optional[str] = None) -> List[bytes]:
    """HAC: Kundenprotokoll (pain.002) der Bank."""
    extra = {}
    if start:
        extra["start"] = start
    if end:
        extra["end"] = end
    data = _post("/hac", verbindung_payload(v, extra))
    return [base64.b64decode(b) for b in data.get("files_base64", [])]


# ── camt.053 (Tagesendauszug) mit Versionswahl ────────────────────────────────
# Die Schweizer Banken stellen per November 2026 von ISO-Version 2009 (camt.053
# «04») auf Version 2019 («08») um; die neue Version muss die Bank freischalten.
CAMT053_VERSIONEN = ("08", "04")
CAMT053_BTF = {"ServiceName": "EOP", "Scope": "CH", "MsgName": "camt.053", "Container": "ZIP"}


def keine_daten(fehler: Exception) -> bool:
    code = str(getattr(fehler, "code", "") or "")
    text = f'{fehler} {getattr(fehler, "meaning", "") or ""}'.upper()
    return code == "090005" or "NO_DOWNLOAD_DATA" in text


def camt053_abholen(v, start: Optional[str] = None, end: Optional[str] = None) -> dict:
    """{'dateien': [bytes], 'version': '08'|'04', 'versuche': [(version, fehler)]}.
    Wirft den letzten Fehler, wenn keine Version zulässig ist."""
    versuche = []
    letzter = None
    for version in CAMT053_VERSIONEN:
        try:
            dateien = download(v, btf={**CAMT053_BTF, "MsgNameVersion": version}, start=start, end=end)
        except EbicsSidecarError as e:
            if e.unerreichbar:
                raise
            if keine_daten(e):
                return {"dateien": [], "version": version, "versuche": versuche}
            versuche.append((version, str(e)[:160]))
            letzter = e
            continue
        return {"dateien": dateien, "version": version, "versuche": versuche}
    raise letzter


class EbicsKanal:
    """Bankkanal über EBICS (Sidecar)."""
    name = "ebics"

    def __init__(self, verbindung):
        self.v = verbindung

    def auszuege_holen(self, von: date, bis: date) -> Abruf:
        erg = camt053_abholen(self.v, start=von.isoformat(), end=bis.isoformat())
        hinweise = []
        if erg["versuche"]:
            hinweise.append(f"camt.053 Version {erg['version']} verwendet "
                            f"(Version {erg['versuche'][0][0]} von der Bank abgelehnt: {erg['versuche'][0][1]}).")
        if not erg["dateien"]:
            hinweise.append("Keine neuen Auszüge im Zeitraum (Tagesendauszüge erscheinen nach Bankschluss).")
        dateien = [(f"ebics_camt053_v{erg['version']}_{i + 1}.xml", d) for i, d in enumerate(erg["dateien"])]
        return Abruf(dateien=dateien, version=erg["version"], hinweise=hinweise, quelle="ebics")
