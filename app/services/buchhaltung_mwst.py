"""
MWST-Abrechnung (ESTV-Formular) – portiert aus TechPrax utils/mwst_abrechnung.py.

Umsaetze aus den Belegen nach der eingestellten Abrechnungsart:
- vereinbart (Vorgabe, MWSTG Art. 40): gestellte Rechnungen nach Rechnungsdatum;
- vereinnahmt (mit Bewilligung der ESTV): Zahlungen der Periode, je Zahlung
  anteilig nach der MWST-Aufteilung der bezahlten Rechnung.
Die Abo-Abgrenzung (2030 → 3400) beruehrt die MWST nicht: die Steuer ist beim
Stellen bzw. bei Zahlung geschuldet, nicht bei der Ertragsaufloesung.
Dazu in beiden Faellen: fruehere Kassenverkaeufe (bar bezahlt) nach
Verkaufsdatum und manuelle Ertragsbuchungen mit MWST-Code aus dem Journal.
Vorsteuer aus dem Journal (1170 → Ziff. 400, 1171 → Ziff. 405).

Effektive Methode: Umsatz netto je Satz, Steuer = Satz × Umsatz (eCH-0217:
ohne Zwischenrundung). Saldosteuersatz: Umsatz brutto × bewilligter Satz,
keine Vorsteuer. Abstimmung mit dem Journal (Konto 2200, Ertragskonten).
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.config import MWST_NORMAL, MWST_REDUZIERT
from app.models.buchhaltung import Buchung, Konto, MwstAbrechnung
from app.services import buchhaltung as bh
from app.services.buchhaltung import dez, rappen

# Seit 1.1.2024 gueltige Saetze (fuer Warnungen bei Altbelegen)
GUELTIG_AB_2024 = {"normal": MWST_NORMAL, "reduziert": MWST_REDUZIERT, "beherbergung": 3.8}
SATZ_ZIFFERN = {"normal": ("302", "303"), "reduziert": ("312", "313"), "beherbergung": ("342", "343")}
CODE_REIHENFOLGE = ("normal", "reduziert", "beherbergung", "befreit", "ausgenommen")


def methode(db: Session, datum: Optional[date] = None) -> str:
    """Abrechnungsart am Datum: effektiv (Vorgabe, mit Vorsteuerabzug) | saldo
    (Saldosteuersatz, umschaltbar ab einem Stichtag) | befreit (nicht pflichtig)."""
    if not bh.mwst_pflichtig(db, datum):
        return "befreit"
    return "saldo" if bh.einstellung_per(db, "abrechnungsart", datum) == "saldo" else "effektiv"


def art(db: Session, datum: Optional[date] = None) -> str:
    """Abrechnungsmethode: vereinbart (Vorgabe) | vereinnahmt (ESTV-Bewilligung)."""
    return "vereinnahmt" if bh.einstellung_per(db, "mwst_methode", datum) == "vereinnahmt" else "vereinbart"


def perioden(jahr: int, meth: str = "effektiv"):
    """[(key, label, von, bis)] – effektiv Quartale, Saldosteuersatz Semester."""
    if meth == "saldo":
        return [(f"{jahr}-S1", f"1. Semester {jahr}", date(jahr, 1, 1), date(jahr, 6, 30)),
                (f"{jahr}-S2", f"2. Semester {jahr}", date(jahr, 7, 1), date(jahr, 12, 31))]
    return [(f"{jahr}-Q{q}", f"{q}. Quartal {jahr}", *bh.quartal_grenzen(jahr, q)) for q in (1, 2, 3, 4)]


def periode(key: str):
    jahr = int(key[:4])
    for p in perioden(jahr, "saldo" if key[5] == "S" else "effektiv"):
        if p[0] == key:
            return p
    raise ValueError("Unbekannte Periode")


def _leer():
    return {"brutto": Decimal(0), "netto": Decimal(0), "mwst": Decimal(0)}


def umsaetze(db: Session, von: date, bis: date, abr_art: Optional[str] = None):
    """{(code, satz): {brutto, netto, mwst}} + Belegliste."""
    from app.models.invoice import Invoice, Payment
    abr_art = abr_art or art(db, von)
    nc = bh.einstellung(db, "null_satz_code")
    g = defaultdict(_leer)
    belege = []

    def add(code, satz, brutto, netto, mwst, faktor=Decimal(1)):
        e = g[(code, float(satz or 0))]
        e["brutto"] += dez(brutto) * faktor
        e["netto"] += dez(netto) * faktor
        e["mwst"] += dez(mwst) * faktor

    if abr_art == "vereinnahmt":
        for p in (db.query(Payment).filter(Payment.date >= von, Payment.date <= bis)
                  .order_by(Payment.date, Payment.id).all()):
            inv = p.invoice
            if inv is None or not inv.total or inv.status in ("draft", "cancelled"):
                continue
            f = dez(p.amount) / dez(inv.total)
            for t in bh.rechnung_teile(inv, nc):
                add(t["code"], t["satz"], t["brutto"], t["netto"], t["mwst"], f)
            belege.append(("Zahlung", inv.invoice_nr, p.date, float(p.amount or 0)))
    else:
        for inv in (db.query(Invoice).filter(Invoice.status.notin_(("draft", "cancelled")),
                                             Invoice.date >= von, Invoice.date <= bis)
                    .order_by(Invoice.date).all()):
            for t in bh.rechnung_teile(inv, nc):
                add(t["code"], t["satz"], t["brutto"], t["netto"], t["mwst"])
            belege.append(("Rechnung", inv.invoice_nr, inv.date, float(inv.total or 0)))

    # Fruehere Kassenverkaeufe: sofort bezahlt → in beiden Abrechnungsarten
    for r in bh._pos_rows(db):
        if r.is_cancelled:
            continue
        zs = bh.kasse_zeilen(r, True, null_code=nc)
        if not zs or not (von <= zs[0]["datum"] <= bis):
            continue
        netto = sum(dez(z["betrag"]) for z in zs if z["mwst_rolle"] != "steuer")
        mwst = sum(dez(z["betrag"]) for z in zs if z["mwst_rolle"] == "steuer")
        add(zs[0]["mwst_code"], zs[0]["mwst_satz"], netto + mwst, netto, mwst)
        belege.append(("Kasse", zs[0]["beleg_nr"], zs[0]["datum"], float(netto + mwst)))

    # Manuelle Ertragsbuchungen mit MWST-Code (Netto-Zeile; Steuer = Satz × Netto)
    konten = bh.konten_map(db)
    for b in (db.query(Buchung).filter(Buchung.storniert == False, Buchung.manuell == True,  # noqa: E712
                                       Buchung.mwst_code.isnot(None), Buchung.datum >= von,
                                       Buchung.datum <= bis).all()):
        if b.mwst_rolle == "steuer":
            continue
        ks, kh = konten.get(b.soll), konten.get(b.haben)
        if kh is not None and kh.typ == "ertrag":
            vz = 1
        elif ks is not None and ks.typ == "ertrag":
            vz = -1
        else:
            continue
        s = bh.MWST_CODE_SAETZE.get(b.mwst_code) or 0
        netto = dez(b.betrag) * vz
        mwst = netto * dez(s) / 100
        add(b.mwst_code, s, netto + mwst, netto, mwst)
        belege.append(("Buchung", b.beleg_nr or f"#{b.id}", b.datum, float(netto + mwst)))
    return g, belege


def _journal(db: Session, nr: str, von: date, bis: date, seite: str) -> Decimal:
    """Bewegung eines Kontos in der Periode (ohne MWST-Abrechnungsbuchungen)."""
    s, h = bh.konto_salden(db, bis, von, ohne_herkunft_praefix=("mwst-abr:",)).get(nr, (0.0, 0.0))
    return dez(s) - dez(h) if seite == "soll" else dez(h) - dez(s)


def _ertrag_journal(db: Session, von: date, bis: date) -> Decimal:
    """Umsatz netto laut Journal: Netto-Zeilen mit MWST-Code (Gegenkonto Ertrag
    oder Abo-Vorauszahlungen 2030), Haben positiv, Erloesminderung negativ."""
    vk = bh.konto(db, "konto_abo_voraus")
    konten = bh.konten_map(db)
    total = Decimal(0)
    for b in (db.query(Buchung).filter(Buchung.storniert == False, Buchung.mwst_rolle == "netto",  # noqa: E712
                                       Buchung.datum >= von, Buchung.datum <= bis).all()):
        kh, ks_ = konten.get(b.haben), konten.get(b.soll)
        if b.haben == vk or (kh is not None and kh.typ == "ertrag"):
            total += dez(b.betrag)
        elif b.soll == vk or (ks_ is not None and ks_.typ == "ertrag"):
            total -= dez(b.betrag)
    return total


def berechnen(db: Session, von: date, bis: date, meth: Optional[str] = None,
              abr_art: Optional[str] = None, manuell: Optional[dict] = None) -> dict:
    meth = meth or methode(db, von)
    abr_art = abr_art or art(db, von)
    m = {k: dez((manuell or {}).get(k) or 0) for k in ("221", "225", "235", "280", "415", "420")}
    g, belege = umsaetze(db, von, bis, abr_art)
    feld = "brutto" if meth == "saldo" else "netto"
    U_code = defaultdict(Decimal)
    for (code, _satz), e in g.items():
        U_code[code] += e[feld]
    z = {}
    z["200"] = sum(U_code.values(), Decimal(0))
    z["220"] = U_code.get("befreit", Decimal(0))
    z["221"], z["225"], z["235"], z["280"] = m["221"], m["225"], m["235"], m["280"]
    z["230"] = U_code.get("ausgenommen", Decimal(0))
    z["289"] = z["220"] + z["221"] + z["225"] + z["230"] + z["235"] + z["280"]
    z["299"] = z["200"] - z["289"]
    saetze, steuern, warnungen = [], Decimal(0), []
    if meth == "saldo":
        sss = dez(bh.parse_betrag(bh.einstellung(db, "sss_satz")) or 0)
        steuerbar = sum((U_code.get(c, Decimal(0)) for c in ("normal", "reduziert", "beherbergung")),
                        Decimal(0)) - z["235"]
        st = steuerbar * sss / 100
        steuern += st
        saetze.append({"art": "saldo", "code": "saldo", "satz": float(sss), "umsatz": rappen(steuerbar),
                       "steuer": rappen(st), "ziffern": ("322", "323"),
                       "taetigkeit": bh.einstellung(db, "sss_taetigkeit")})
        if not sss:
            warnungen.append("Saldosteuersatz fehlt (Einstellungen auf dieser Seite).")
    else:
        for (code, satz), e in sorted(g.items(), key=lambda kv: (CODE_REIHENFOLGE.index(kv[0][0])
                                                                  if kv[0][0] in CODE_REIHENFOLGE else 9,
                                                                  -kv[0][1])):
            if code not in SATZ_ZIFFERN:
                continue
            umsatz = e["netto"] - (z["235"] if code == "normal" and satz == MWST_NORMAL else 0)
            st = umsatz * dez(satz) / 100
            steuern += st
            zu, zs = SATZ_ZIFFERN[code]
            saetze.append({"art": "gesetzlich", "code": code, "satz": satz, "umsatz": rappen(umsatz),
                           "steuer": rappen(st), "ziffern": (zu, zs),
                           "gebucht_mwst": rappen(e["mwst"])})
            gueltig = GUELTIG_AB_2024.get(code)
            if von >= date(2024, 1, 1) and gueltig is not None and abs(satz - gueltig) > 0.001:
                warnungen.append(f"Belege mit {satz:g} % ({code}) in einer Periode ab 2024 – gültig ist "
                                 f"{gueltig:g} %. Satz der Belege prüfen (Altbestand früherer Kasse?).")
    z["399"] = steuern
    if meth == "saldo":
        z["400"] = z["405"] = Decimal(0)
        z["415"], z["420"] = m["415"], Decimal(0)
        z["479"] = -z["415"]
    else:
        z["400"] = _journal(db, "1170", von, bis, "soll")
        z["405"] = _journal(db, "1171", von, bis, "soll")
        z["415"], z["420"] = m["415"], m["420"]
        z["479"] = z["400"] + z["405"] - z["415"] - z["420"]
    z["500"] = z["399"] - z["479"]

    netto_total = sum((e["netto"] for e in g.values()), Decimal(0))
    abst = {
        "ertrag_buchhaltung": rappen(_ertrag_journal(db, von, bis)),
        "umsatz_netto_belege": rappen(netto_total),
        "steuerkonto_2200": rappen(_journal(db, bh.konto(db, "konto_mwst"), von, bis, "haben")),
        "steuer_399": rappen(z["399"]),
        "vorsteuer_konten": rappen(_journal(db, "1170", von, bis, "soll") + _journal(db, "1171", von, bis, "soll")),
        "vorsteuer_abzug": rappen(z["400"] + z["405"]),
    }
    abst["diff_umsatz"] = rappen(dez(abst["ertrag_buchhaltung"]) - dez(abst["umsatz_netto_belege"]))
    abst["diff_steuer"] = rappen(dez(abst["steuerkonto_2200"]) - dez(abst["steuer_399"]))
    if meth != "saldo" and abs(abst["diff_steuer"]) > 0.05:
        if abr_art == "vereinnahmt":
            warnungen.append(f"Konto 2200 weicht um CHF {abst['diff_steuer']:.2f} von Ziffer 399 ab. Bei "
                             "vereinnahmten Entgelten normal: die Buchhaltung bucht die MWST beim Stellen der "
                             "Rechnung, die Abrechnung erst bei Zahlung (offene Rechnungen).")
        else:
            warnungen.append(f"Konto 2200 weicht um CHF {abst['diff_steuer']:.2f} von Ziffer 399 ab – "
                             "Rundung (Steuer = Satz × Umsatz ohne Zwischenrundung, Konto = Summe der "
                             "Belege) oder Buchungen auf 2200 ohne MWST-Code.")
    if abs(abst["diff_umsatz"]) > 0.05:
        warnungen.append(f"Umsatz laut Journal weicht um CHF {abst['diff_umsatz']:.2f} vom deklarierten "
                         "Umsatz (netto) ab – bei vereinnahmten Entgelten: offene Rechnungen.")
    if meth == "saldo" and abst["vorsteuer_konten"]:
        warnungen.append("Saldosteuersatz: auf 1170/1171 sind Beträge gebucht – Vorsteuer ist nicht abziehbar.")
    if meth == "befreit":
        warnungen.insert(0, "Der Betrieb ist als nicht MWST-pflichtig eingestellt – keine Abrechnung nötig.")
    return {"von": von, "bis": bis, "methode": meth, "art": abr_art,
            "ziffern": {k: rappen(v) for k, v in z.items()}, "saetze": saetze,
            "gruppen": [{"code": c, "satz": s, **{k: rappen(v) for k, v in e.items()}}
                        for (c, s), e in sorted(g.items(), key=lambda kv: (kv[0][0], -kv[0][1]))],
            "belege": belege, "abstimmung": abst, "warnungen": warnungen,
            "manuell": {k: rappen(v) for k, v in m.items()}}


def _ziff(nr, label, betrag):
    return f"Ziff. {nr}  {label:<52}CHF {betrag:>12,.2f}".replace(",", "'")


def monat_text(db: Session, von: date, bis: date, periode_label: str) -> str:
    """MWST-Zusammenfassung (gleicher Aufbau wie TechPrax routes/mwst._mwst_monat_text)."""
    if not bh.mwst_pflichtig(db):
        return ("HINWEIS: Firma ist NICHT MWST-pflichtig – keine Umsatzsteuer, kein Vorsteuerabzug.\n\n"
                f"MWST-Zusammenfassung {periode_label}\n")
    e = berechnen(db, von, bis)
    z = e["ziffern"]
    abr = next((p for p in perioden(von.year, e["methode"]) if p[2] <= von <= p[3]), None)
    zeilen = [
        f"MWST-Zusammenfassung {periode_label} ({von:%d.%m.%Y} – {bis:%d.%m.%Y})",
        "=" * 60,
        f"Gleiche Berechnung wie Buchhaltung → MWST-Abrechnung (Methode: {e['methode']}, "
        f"Abrechnungsart: {e['art']}).",
    ]
    if abr and not (abr[2] == von and abr[3] == bis):
        art_ = "Semester" if e["methode"] == "saldo" else "Quartal"
        if bis <= abr[3]:
            zeilen.append(f"Nur dieser Zeitraum – die MWST-Abrechnung umfasst {abr[1]} "
                          f"({abr[2]:%d.%m.%Y} – {abr[3]:%d.%m.%Y}).")
        else:
            zeilen.append(f"Summe über mehrere Abrechnungsperioden – die MWST wird je {art_} abgerechnet.")
    zeilen.append("Manuelle Ziffern (z.B. 221, 280, 415) erfasst die MWST-Abrechnung, sie fehlen hier.")
    zeilen += ["", _ziff("200", "Total vereinbarte/vereinnahmte Entgelte", z.get("200", 0)),
               _ziff("289", "Abzüge", z.get("289", 0)),
               _ziff("299", "Steuerbarer Gesamtumsatz", z.get("299", 0))]
    for s in e["saetze"]:
        bez = f"Satz {s['satz']:g} %" + (f" (Tätigkeit {s['taetigkeit']})" if s.get("taetigkeit") else "")
        zeilen += [_ziff(s["ziffern"][0], f"Umsatz {bez}", s["umsatz"]),
                   _ziff(s["ziffern"][1], f"Steuer {bez}", s["steuer"])]
    zeilen.append(_ziff("399", "Total geschuldete Steuer", z.get("399", 0)))
    if e["methode"] == "saldo":
        zeilen.append("Saldosteuersatz: kein Vorsteuerabzug (Ziff. 400/405 entfallen).")
    else:
        zeilen += [_ziff("400", "Vorsteuer Material/Dienstleistungen (Konto 1170)", z.get("400", 0)),
                   _ziff("405", "Vorsteuer Investitionen/übr. Betriebsaufw. (1171)", z.get("405", 0))]
    zeilen += [_ziff("479", "Total Vorsteuer", z.get("479", 0)),
               _ziff("500", "Zu bezahlen (+) / Guthaben (−)", z.get("500", 0))]
    if e["warnungen"]:
        zeilen += ["", "Hinweise:"] + [f"  - {w}" for w in e["warnungen"]]
    return "\n".join(zeilen) + "\n"


# ── Festhalten ───────────────────────────────────────────────────────────────
def _json_default(o):
    if isinstance(o, (date, datetime)):
        return o.isoformat()
    raise TypeError


def festhalten(db: Session, key: str, benutzer: str = "", manuell: Optional[dict] = None) -> MwstAbrechnung:
    """Ergebnis einer Periode unveraenderlich speichern (Snapshot)."""
    _k, _l, von, bis = periode(key)
    e = berechnen(db, von, bis, manuell=manuell)
    alt = db.query(MwstAbrechnung).filter(MwstAbrechnung.periode == key,
                                          MwstAbrechnung.status == "abgerechnet").first()
    if alt is not None:
        raise bh.BuchungsFehler(f"Für {key} ist bereits eine Abrechnung festgehalten. Erst stornieren.")
    abr = MwstAbrechnung(periode=key, von=von, bis=bis, methode=e["methode"], art=e["art"],
                         ergebnis_json=json.dumps(e, default=_json_default, ensure_ascii=False),
                         zahllast=e["ziffern"]["500"], status="abgerechnet", erstellt_von=benutzer)
    db.add(abr)
    db.commit()
    return abr


def ergebnis_laden(abr: MwstAbrechnung) -> dict:
    e = json.loads(abr.ergebnis_json or "{}")
    for k in ("von", "bis"):
        if e.get(k):
            e[k] = date.fromisoformat(e[k])
    return e
