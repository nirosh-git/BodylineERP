"""camt-Parser (ISO 20022): camt.053 Kontoauszug, camt.054 Avis, camt.052 Zwischenstand.

Portiert aus erp-techprax utils/bank_parser.py und erweitert:
- Versionen .001.02 bis .001.10, gesucht wird über lokale Elementnamen
  (Namensraum egal), Typ und Version kommen aus dem Namensraum.
- Version 2019 (.001.08): Gegenpartei ist eine Auswahl (Party40Choice), der
  Name steht unter RltdPties/Dbtr/Pty/Nm (bzw. Agt/FinInstnId/Nm), in .04
  direkt unter RltdPties/Dbtr/Nm. Beide Stellen werden gelesen.
- Sammelbuchungen mit mehreren TxDtls werden in einzelne Zahlungen aufgeteilt
  (jede mit eigenem Betrag und eigener QR-Referenz).
- Sammelbuchungen ohne Details (Details kommen per camt.054) werden markiert.
- Dedup-Schlüssel: AcctSvcrRef der Bank, sonst ein Hash aus Konto, Datum,
  Betrag, Richtung, Referenz und EndToEndId (+ laufende Nummer im Dokument).

Ergebnis je Bewegung (dict): buchungsdatum, valutadatum, betrag (positiv),
richtung (CRDT/DBIT), waehrung, referenz, referenz_typ, gegenpartei,
gegenpartei_iban, text, acct_svcr_ref, end_to_end_id, konto_iban, camt_typ,
camt_id, sammel (bool), dedup_key.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime
from typing import Iterable, List, Optional
from xml.etree import ElementTree as ET


class CamtFehler(ValueError):
    pass


def _lokal(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _kinder(el, name: str) -> list:
    return [k for k in list(el) if _lokal(k.tag) == name]


def _finde(el, pfad: str):
    """Pfad aus lokalen Namen, z.B. 'RltdPties/Dbtr/Pty/Nm' (erster Treffer je Stufe)."""
    aktuell = el
    for teil in pfad.split("/"):
        if aktuell is None:
            return None
        treffer = None
        for k in list(aktuell):
            if _lokal(k.tag) == teil:
                treffer = k
                break
        aktuell = treffer
    return aktuell


def _text(el, pfad: str, vorgabe: str = "") -> str:
    if el is None:
        return vorgabe
    node = _finde(el, pfad)
    if node is None or node.text is None:
        return vorgabe
    return node.text.strip()


def _alle_texte(el, name: str) -> List[str]:
    return [k.text.strip() for k in el.iter() if _lokal(k.tag) == name and (k.text or "").strip()]


def _datum(s: str) -> Optional[date]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s[:10]).date()
    except ValueError:
        return None


def _betrag(s: str) -> Optional[float]:
    if not s:
        return None
    try:
        return round(abs(float(s.replace(",", ".").replace("'", ""))), 2)
    except ValueError:
        return None


def normalisiere_referenz(ref: str) -> str:
    """QR-Referenz/SCOR vergleichbar machen: ohne Leerzeichen, gross, QRR ohne führende Nullen."""
    r = re.sub(r"\s", "", ref or "").upper()
    if r.isdigit():
        r = r.lstrip("0") or "0"
    return r


def _referenz_typ(ref: str, tp: str) -> str:
    tp = (tp or "").upper()
    if tp in ("QRR", "SCOR", "ISR"):
        return tp
    r = re.sub(r"\s", "", ref or "").upper()
    if r.startswith("RF"):
        return "SCOR"
    if r.isdigit() and len(r) in (26, 27):
        return "QRR"
    return ""


def _decodieren(inhalt) -> str:
    if isinstance(inhalt, bytes):
        for enc in ("utf-8-sig", "latin-1"):
            try:
                return inhalt.decode(enc)
            except UnicodeDecodeError:
                continue
    return (inhalt or "").lstrip("﻿")


def ist_camt(inhalt) -> bool:
    kopf = _decodieren(inhalt[:4000] if isinstance(inhalt, (bytes, str)) else b"")
    return "camt.05" in kopf or "BkToCstmr" in kopf


def _partei_name(tx, tag: str) -> str:
    basis = f"RltdPties/{tag}"
    return (_text(tx, f"{basis}/Pty/Nm") or _text(tx, f"{basis}/Nm")
            or _text(tx, f"{basis}/Agt/FinInstnId/Nm"))


def _partei_iban(tx, tag: str) -> str:
    return _text(tx, f"RltdPties/{tag}Acct/Id/IBAN") or _text(tx, f"RltdPties/{tag}Acct/Id/Othr/Id")


def _tx_betrag(tx) -> Optional[float]:
    return _betrag(_text(tx, "Amt")) or _betrag(_text(tx, "AmtDtls/TxAmt/Amt"))


def _details(tx, richtung: str) -> dict:
    """Felder aus einem TxDtls-Block."""
    ref = _text(tx, "RmtInf/Strd/CdtrRefInf/Ref")
    tp = (_text(tx, "RmtInf/Strd/CdtrRefInf/Tp/CdOrPrtry/Prtry")
          or _text(tx, "RmtInf/Strd/CdtrRefInf/Tp/CdOrPrtry/Cd"))
    ustrd = []
    rmt = _finde(tx, "RmtInf")
    if rmt is not None:
        ustrd = [k.text.strip() for k in _kinder(rmt, "Ustrd") if (k.text or "").strip()]
    text = " | ".join(ustrd) or _text(tx, "AddtlTxInf")
    e2e = _text(tx, "Refs/EndToEndId")
    if e2e.upper() == "NOTPROVIDED":
        e2e = ""
    if richtung == "CRDT":
        name = _partei_name(tx, "Dbtr") or _partei_name(tx, "UltmtDbtr")
        iban = _partei_iban(tx, "Dbtr")
    else:
        name = _partei_name(tx, "Cdtr") or _partei_name(tx, "UltmtCdtr")
        iban = _partei_iban(tx, "Cdtr")
    return {
        "referenz": re.sub(r"\s", "", ref)[:60],
        "referenz_typ": _referenz_typ(ref, tp),
        "text": text,
        "gegenpartei": name[:200],
        "gegenpartei_iban": iban.replace(" ", "")[:40],
        "acct_svcr_ref": _text(tx, "Refs/AcctSvcrRef")[:120],
        "end_to_end_id": e2e[:120],
    }


def parse_camt(inhalt, dateiname: str = "") -> dict:
    """Ein camt-Dokument lesen. Rückgabe: {'typ', 'version', 'bewegungen': [...], 'konten': [...]}.
    Wirft CamtFehler bei ungültigem XML oder unbekanntem Dokument."""
    xml = _decodieren(inhalt).strip()
    try:
        wurzel = ET.fromstring(xml)
    except ET.ParseError as e:
        raise CamtFehler(f"Kein gültiges XML ({dateiname or 'Datei'}): {e}") from e

    ns = wurzel.tag[1:].split("}")[0] if wurzel.tag.startswith("{") else ""
    m = re.search(r"(camt\.05[234])\.001\.(\d{2})", ns)
    typ, version = (m.group(1), m.group(2)) if m else ("", "")

    # Nachricht (BkToCstmrStmt / BkToCstmrAcctRpt / BkToCstmrDbtCdtNtfctn)
    nachricht = None
    for kind in list(wurzel) if _lokal(wurzel.tag) == "Document" else [wurzel]:
        if _lokal(kind.tag).startswith("BkToCstmr"):
            nachricht = kind
            break
    if nachricht is None:
        raise CamtFehler(f"Kein camt-Kontoauszug ({dateiname or 'Datei'}): BkToCstmr… fehlt.")
    if not typ:
        typ = {"BkToCstmrStmt": "camt.053", "BkToCstmrAcctRpt": "camt.052",
               "BkToCstmrDbtCdtNtfctn": "camt.054"}.get(_lokal(nachricht.tag), "camt")
    msg_id = _text(nachricht, "GrpHdr/MsgId")
    camt_typ = f"{typ}.001.{version}" if version else typ

    bewegungen: List[dict] = []
    konten: List[str] = []
    zaehler: dict = {}
    for block in list(nachricht):
        if _lokal(block.tag) not in ("Stmt", "Rpt", "Ntfctn"):
            continue
        konto = (_text(block, "Acct/Id/IBAN") or _text(block, "Acct/Id/Othr/Id")).replace(" ", "")
        if konto and konto not in konten:
            konten.append(konto)
        camt_id = (_text(block, "Id") or msg_id)[:120]
        for ntry in _kinder(block, "Ntry"):
            bewegungen.extend(_eintrag(ntry, konto, camt_typ, camt_id, zaehler))
    return {"typ": typ, "version": version, "camt_typ": camt_typ, "msg_id": msg_id,
            "konten": konten, "bewegungen": bewegungen}


def _eintrag(ntry, konto: str, camt_typ: str, camt_id: str, zaehler: dict) -> List[dict]:
    sts = _text(ntry, "Sts/Cd") or _text(ntry, "Sts")
    if sts and sts.upper() not in ("BOOK",):
        return []                                    # vorgemerkt / Info: nicht übernehmen
    betrag = _betrag(_text(ntry, "Amt"))
    if betrag is None:
        return []
    amt = _finde(ntry, "Amt")
    waehrung = (amt.get("Ccy") if amt is not None else None) or "CHF"
    richtung = "DBIT" if _text(ntry, "CdtDbtInd").upper() == "DBIT" else "CRDT"
    buchung = _datum(_text(ntry, "BookgDt/Dt") or _text(ntry, "BookgDt/DtTm"))
    valuta = _datum(_text(ntry, "ValDt/Dt") or _text(ntry, "ValDt/DtTm"))
    buchung = buchung or valuta or date.today()
    ntry_ref = _text(ntry, "AcctSvcrRef")[:120]
    addtl = _text(ntry, "AddtlNtryInf")

    txs = [tx for d in _kinder(ntry, "NtryDtls") for tx in _kinder(d, "TxDtls")]
    anz_batch = 0
    for d in _kinder(ntry, "NtryDtls"):
        try:
            anz_batch = max(anz_batch, int(_text(d, "Btch/NbOfTxs") or 0))
        except ValueError:
            pass

    basis = {"buchungsdatum": buchung, "valutadatum": valuta, "waehrung": waehrung,
             "konto_iban": konto, "camt_typ": camt_typ, "camt_id": camt_id, "sammel": False}

    teile: List[dict] = []
    if len(txs) > 1 and all(_tx_betrag(tx) is not None for tx in txs):
        # Sammelbuchung mit Details: jede Zahlung einzeln
        for i, tx in enumerate(txs):
            r = _text(tx, "CdtDbtInd").upper()
            rr = "DBIT" if r == "DBIT" else ("CRDT" if r == "CRDT" else richtung)
            d = _details(tx, rr)
            if not d["text"]:
                d["text"] = addtl
            teile.append({**basis, **d, "betrag": _tx_betrag(tx), "richtung": rr,
                          "_ntry_ref": f"{ntry_ref}:{i}" if ntry_ref else ""})
    else:
        d = {"referenz": "", "referenz_typ": "", "text": "", "gegenpartei": "",
             "gegenpartei_iban": "", "acct_svcr_ref": "", "end_to_end_id": ""}
        texte = []
        for tx in txs:                               # 0 oder 1 TxDtls (oder Beträge fehlen)
            dt = _details(tx, richtung)
            for k, v in dt.items():
                if k == "text":
                    if v:
                        texte.append(v)
                elif v and not d[k]:
                    d[k] = v
        d["text"] = " | ".join(texte) or addtl
        if len(txs) > 1:
            d["acct_svcr_ref"] = ""                  # gehört nicht zu einer einzelnen Zahlung
        sammel = anz_batch > 1 and len(txs) < 2
        teile.append({**basis, **d, "betrag": betrag, "richtung": richtung,
                      "sammel": sammel, "_ntry_ref": ntry_ref})

    for t in teile:
        t["dedup_key"] = _dedup_key(t, zaehler)
        t.pop("_ntry_ref", None)
    return teile


def _dedup_key(t: dict, zaehler: dict) -> str:
    """Stabiler Schlüssel: gleiche Bankbuchung → gleicher Schlüssel, auch wenn derselbe
    Auszug (oder ein überlappender Zeitraum) mehrmals abgeholt wird."""
    konto = t.get("konto_iban") or ""
    if t.get("acct_svcr_ref"):
        basis = f"tx|{konto}|{t['acct_svcr_ref']}"
    elif t.get("_ntry_ref"):
        basis = f"ntry|{konto}|{t['_ntry_ref']}"
    else:
        basis = "|".join(["h", konto, t["buchungsdatum"].isoformat(), f"{t['betrag']:.2f}",
                          t.get("waehrung") or "", t["richtung"], normalisiere_referenz(t.get("referenz") or ""),
                          t.get("end_to_end_id") or "", (t.get("gegenpartei_iban") or "")])
        n = zaehler.get(basis, 0)
        zaehler[basis] = n + 1
        basis = f"{basis}|{n}"
    return hashlib.sha1(basis.encode("utf-8")).hexdigest()


def parse_viele(dokumente: Iterable) -> List[dict]:
    """Mehrere Dokumente [(name, bytes)] → Liste der Ergebnisse (mit 'datei' und ggf. 'fehler')."""
    out = []
    for name, inhalt in dokumente:
        try:
            erg = parse_camt(inhalt, name)
            erg["datei"] = name
            out.append(erg)
        except CamtFehler as e:
            out.append({"datei": name, "fehler": str(e), "bewegungen": [], "konten": []})
    return out
