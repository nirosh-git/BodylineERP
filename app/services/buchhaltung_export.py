"""
Treuhand-Export – neutrales, dokumentiertes Paket (Software des Treuhaenders
unbekannt). Quelle ist immer das Journal (Hauptbuch), nicht die Belege.
Portiert und erweitert aus TechPrax routes/mwst.py (treuhand_monat, _datev_csv_bytes).

Aufbau: ExportKontext stellt die Tabellen bereit (ein neutrales Datenmodell),
kleine Writer schreiben sie in ein Format. Standard: CSV + XLSX + PDF-Berichte;
DATEV-Buchungsstapel nur als zusaetzliches Format («weitere Formate»).
Immer enthalten: mwst.txt, Rechnungs-PDFs, INDEX.txt (mit Spaltenbeschreibung).
CSV: UTF-8 mit BOM, Semikolon, Datum TT.MM.JJJJ, Betraege mit Punkt, ohne Tausendertrennung.
"""
from __future__ import annotations

import csv
import io
import tempfile
import types
import zipfile
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.buchhaltung import Buchung
from app.services import buchhaltung as bh
from app.services import buchhaltung_mwst as bmw
from app.services.buchhaltung import dez

# ── Spaltendokumentation (steht so im INDEX.txt) ─────────────────────────────
SPALTEN = {
    "buchungsjournal": [
        ("Datum", "Buchungsdatum TT.MM.JJJJ"),
        ("Beleg-Nr", "Rechnungs-, Quittungs- oder Belegnummer"),
        ("Soll", "Kontonummer Soll (KMU-Kontenrahmen, siehe kontenplan.csv)"),
        ("Haben", "Kontonummer Haben"),
        ("Betrag", "Betrag CHF, immer positiv, Punkt als Dezimaltrennzeichen"),
        ("MWST-Code", "normal | reduziert | beherbergung | ausgenommen | befreit (leer = ohne MWST)"),
        ("MWST-Satz", "Steuersatz in % (z.B. 8.1)"),
        ("MWST-Betrag", "nur auf Steuerzeilen (Gegenkonto 2200 bzw. 1170/1171) gefüllt = Betrag; "
                        "Nettozeilen tragen Code und Satz, die Steuer steht als eigene Zeile. "
                        "Software, die die Steuer selbst rechnet, muss Zeilen mit MWST-Betrag weglassen."),
        ("Text", "Buchungstext"),
        ("Herkunft", "rechnung:<id>, zahlung:<id>, kasse:<id> (frühere Kasse), "
                     "abgrenzung:<vertrag>:<JJJJ-MM> (Abo-Ertragsauflösung), manuell"),
        ("Kostenstelle", "nicht verwendet (leer)"),
    ],
    "kontenplan": [("Konto", ""), ("Bezeichnung", ""), ("Typ", "Aktiven | Passiven | Aufwand | Ertrag"),
                   ("MWST-relevant", "ja/nein"), ("Aktiv", "ja/nein")],
    "saldenliste": [("Konto", ""), ("Bezeichnung", ""), ("Typ", ""),
                    ("Anfangssaldo", "Soll − Haben vor Periodenbeginn (nur Bilanzkonten)"),
                    ("Soll", "Bewegung Soll in der Periode"), ("Haben", "Bewegung Haben in der Periode"),
                    ("Endsaldo", "Soll − Haben per Periodenende (Passiven/Ertrag negativ)")],
    "debitoren": [("Rechnungsnummer", ""), ("Datum", ""), ("Fällig", ""), ("Kundennummer", ""),
                  ("Mitglied", ""), ("Netto", ""), ("MWST", ""), ("Brutto", ""),
                  ("Bezahlt bis Stichtag", "Zahlungen bis Periodenende"),
                  ("Offen per Stichtag", "Summe = Saldo Debitoren 1100"), ("Status", ""),
                  ("Letzte Zahlung", "")],
    "abo-abgrenzung": [("Vertrag", "Vertragsnummer"), ("Mitglied", ""), ("Vertragsart", ""),
                       ("Beginn", ""), ("Letzter Leistungstag", ""),
                       ("Methode", "Tage (pro rata) | Eintritte (Mehrfachkarte) | Tage-Fallback"),
                       ("Vertragsertrag netto", "Summe der Abo-Rechnungen netto (ohne MWST)"),
                       ("Fakturiert netto bis Stichtag", ""),
                       ("Aufgelöst bis Stichtag", "Ertrag taggenau per Stichtag"),
                       ("Offen exakt", "Schuld gegenüber dem Mitglied per Stichtag (taggenau)"),
                       ("Offen laut Journal", "Saldo Konto 2030 je Vertrag (Auflösung bis Monatsende "
                                              "gebucht); Summe = Saldo 2030"),
                       ("Eintritte bis Stichtag", "nur Mehrfachkarten")],
}
METHODE_LABEL = {"zeit": "Tage (pro rata)", "eintritte": "Eintritte", "zeit_fallback": "Tage-Fallback"}


def journal(db: Session, von: date, bis: date):
    """Alle gueltigen Buchungen von..bis (inkl.) in Journal-Reihenfolge."""
    return (db.query(Buchung).filter(Buchung.storniert == False, Buchung.datum >= von,  # noqa: E712
                                     Buchung.datum <= bis)
            .order_by(Buchung.datum, Buchung.id).all())


def _f(x) -> str:
    return f"{x or 0:.2f}"


def _d(d) -> str:
    return d.strftime("%d.%m.%Y") if d else ""


class ExportKontext:
    """Neutrales Datenmodell eines Exports: Tabellen als (kopf, zeilen)."""

    def __init__(self, db: Session, von: date, bis: date, label: str, benutzer: str = ""):
        self.db, self.von, self.bis, self.label, self.benutzer = db, von, bis, label, benutzer
        self.konten = bh.konten_map(db)
        self.buchungen = journal(db, von, bis)
        self.sl = bh.saldenliste(db, von, bis)
        self.tabellen = {}
        self.notizen = {}
        self._journal()
        self._kontenplan()
        self._saldenliste()
        self._debitoren()
        self._abo()
        self._tagesabschluesse()

    def _kopf(self, name):
        return [k for k, _ in SPALTEN[name]]

    def _journal(self):
        z = []
        for b in self.buchungen:
            steuer = b.mwst_rolle == "steuer"
            z.append([_d(b.datum), b.beleg_nr or "", b.soll, b.haben, _f(b.betrag), b.mwst_code or "",
                      f"{b.mwst_satz:g}" if b.mwst_satz is not None else "", _f(b.betrag) if steuer else "",
                      b.text, "manuell" if b.manuell else (b.herkunft or ""), ""])
        self.tabellen["buchungsjournal"] = (self._kopf("buchungsjournal"), z)
        self.notizen["buchungsjournal"] = f"{len(z)} Buchungen aus dem Hauptbuch"

    def _kontenplan(self):
        z = [[k.nummer, k.bezeichnung, k.typ_label, "ja" if k.mwst_relevant else "nein",
              "ja" if k.aktiv else "nein"] for k in self.konten.values()]
        self.tabellen["kontenplan"] = (self._kopf("kontenplan"), z)

    def _saldenliste(self):
        sl = self.sl
        z = [[r["nr"], r["bezeichnung"], r["typ"], _f(r["anfang"]), _f(r["soll"]), _f(r["haben"]), _f(r["ende"])]
             for r in sl["zeilen"]]
        z.append(["", "Total", "", "", _f(sl["total_soll"]), _f(sl["total_haben"]), ""])
        self.tabellen["saldenliste"] = (self._kopf("saldenliste"), z)

    def _debitoren(self):
        from app.models.invoice import Invoice
        db, von, bis = self.db, self.von, self.bis
        offen = {x["inv"].id: x for x in bh.debitoren_offen(db, bis)}
        rechnungen = {inv.id: inv for inv in db.query(Invoice).filter(
            Invoice.status != "draft", Invoice.date >= von, Invoice.date <= bis).all()}
        for iid, x in offen.items():
            if abs(x["offen"]) >= 0.005:
                rechnungen.setdefault(iid, x["inv"])
        z, total = [], Decimal(0)
        for inv in sorted(rechnungen.values(), key=lambda i: (i.date, i.invoice_nr)):
            x = offen.get(inv.id)
            bezahlt = x["bezahlt"] if x else sum(p.amount or 0 for p in inv.payments if p.date <= bis)
            rest = 0.0 if inv.status == "cancelled" or not x else x["offen"]
            total += dez(rest)
            m = inv.member
            letzte = max((p.date for p in inv.payments if p.date <= bis), default=None)
            z.append([inv.invoice_nr, _d(inv.date), _d(inv.due_date), getattr(m, "kundennummer", "") or "",
                      m.display_name if m else "", _f(inv.subtotal), _f(inv.vat_amount), _f(inv.total),
                      _f(bezahlt), _f(rest), inv.status, _d(letzte)])
        self.offen_total = float(total)
        self.tabellen["debitoren"] = (self._kopf("debitoren"), z)
        self.notizen["debitoren"] = (f"{len(z)} Rechnungen; offen per {bis:%d.%m.%Y}: "
                                     f"CHF {total:,.2f}".replace(",", "'"))

    def _abo(self):
        from app.services import buchhaltung_abo as ba
        st = ba.stand(self.db, self.bis)
        self.abo = st
        z = []
        for r in st["zeilen"]:
            v = r["v"]
            z.append([v.id, r["member"].display_name if r["member"] else "", r["typ"].name if r["typ"] else "",
                      _d(v.start), _d(v.ende), METHODE_LABEL.get(v.methode, v.methode), _f(r["P"]),
                      _f(r["fakturiert"]), _f(r["aufgeloest"]), _f(r["offen_exakt"]), _f(r["offen_journal"]),
                      "" if r["eintritte"] is None else r["eintritte"]])
        z.append(["", "Total", "", "", "", "", "", "", "", _f(st["summe_exakt"]), _f(st["summe_journal"]), ""])
        self.tabellen["abo-abgrenzung"] = (self._kopf("abo-abgrenzung"), z)
        self.notizen["abo-abgrenzung"] = (f"{len(st['zeilen'])} Verträge; Saldo {st['konto']} per "
                                          f"{self.bis:%d.%m.%Y}: CHF {st['saldo_konto']:,.2f}".replace(",", "'"))

    def _tagesabschluesse(self):
        from app.models.pos import CashRegisterClose
        rows = (self.db.query(CashRegisterClose).filter(CashRegisterClose.close_date >= self.von,
                                                        CashRegisterClose.close_date <= self.bis)
                .order_by(CashRegisterClose.close_date).all())
        if not rows:
            return
        z = [[_d(r.close_date), _f(r.total_bar), _f(r.total_karte), _f(r.total_twint), _f(r.total_brutto),
              _f(r.total_netto), _f(r.total_mwst), "" if r.cash_counted is None else _f(r.cash_counted),
              "" if r.cash_difference is None else _f(r.cash_difference), r.transaction_count or 0,
              (r.notes or "").replace("\n", " ")] for r in rows]
        self.tabellen["tagesabschluesse"] = (["Datum", "Bar", "Karte", "TWINT", "Total Eingänge", "Netto", "MWST",
                                              "Kasse gezählt", "Kassendifferenz", "Anzahl", "Notiz"], z)
        self.notizen["tagesabschluesse"] = f"{len(rows)} Tagesabschlüsse"


# ── Writer ───────────────────────────────────────────────────────────────────
def csv_bytes(kopf, zeilen) -> bytes:
    buf = io.StringIO()
    buf.write("﻿")   # UTF-8 BOM fuer Excel
    w = csv.writer(buf, delimiter=";", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    w.writerow(kopf)
    for z in zeilen:
        w.writerow(z)
    return buf.getvalue().encode("utf-8")


class CsvWriter:
    key, label, standard = "csv", "CSV (Semikolon, UTF-8) – neutral, für jede Software", True

    def dateien(self, k: ExportKontext):
        for name, (kopf, zeilen) in k.tabellen.items():
            yield f"{name}.csv", csv_bytes(kopf, zeilen), k.notizen.get(name, "")


class XlsxWriter:
    key, label, standard = "xlsx", "Excel-Arbeitsmappe (gleiche Tabellen als Blätter)", True

    def dateien(self, k: ExportKontext):
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font
        except ImportError:
            return
        wb = Workbook()
        wb.remove(wb.active)
        geld = {"Betrag", "MWST-Betrag", "Anfangssaldo", "Soll", "Haben", "Endsaldo", "Netto", "MWST", "Brutto",
                "Bezahlt bis Stichtag", "Offen per Stichtag", "Vertragsertrag netto",
                "Fakturiert netto bis Stichtag", "Aufgelöst bis Stichtag", "Offen exakt", "Offen laut Journal",
                "Bar", "Karte", "TWINT", "Total Eingänge", "Kasse gezählt", "Kassendifferenz"}
        for name, (kopf, zeilen) in k.tabellen.items():
            ws = wb.create_sheet(name[:31])
            ws.append(kopf)
            for c in ws[1]:
                c.font = Font(bold=True)
            for z in zeilen:
                row = []
                for h, v in zip(kopf, z):
                    if h in geld and isinstance(v, str) and v:
                        try:
                            v = float(v)
                        except ValueError:
                            pass
                    elif h in ("Soll", "Haben", "Konto") and isinstance(v, str) and v.isdigit():
                        v = v                      # Kontonummern als Text lassen
                    row.append(v)
                ws.append(row)
            for i, h in enumerate(kopf, start=1):
                if h in geld:
                    for c in ws.iter_cols(min_col=i, max_col=i, min_row=2):
                        for cell in c:
                            cell.number_format = "#,##0.00"
                ws.column_dimensions[ws.cell(1, i).column_letter].width = max(10, min(45, len(h) + 4))
        buf = io.BytesIO()
        wb.save(buf)
        yield f"buchhaltung-{k.label}.xlsx", buf.getvalue(), "alle Tabellen als Blätter"


class PdfBerichteWriter:
    key, label, standard = "pdf", "PDF-Berichte (Bilanz, Erfolgsrechnung, Saldenliste)", True

    def dateien(self, k: ExportKontext):
        b = bh.bilanz(k.db, k.bis)
        er = bh.erfolgsrechnung(k.db, k.von, k.bis)
        zeilen = []
        for seite in b["seiten"]:
            zeilen.append(("h", seite["label"], ""))
            for ab in seite["abschnitte"]:
                zeilen.append(("s", ab["label"], _chf(ab["total"])))
                for pos in ab["positionen"]:
                    zeilen.append(("p", pos["label"], _chf(pos["betrag"])))
                    for kz in pos["konten"]:
                        zeilen.append(("k", f"{kz['konto'].nummer} {kz['konto'].bezeichnung}", _chf(kz["betrag"])))
            zeilen.append(("t", f"Total {seite['label']}", _chf(seite["total"])))
        zeilen.append(("h", f"Erfolgsrechnung {k.von:%d.%m.%Y} – {k.bis:%d.%m.%Y}", ""))
        for z in er["zeilen"]:
            if z["art"] == "pos":
                zeilen.append(("p", z["label"], _chf(z["betrag"])))
                for kz in z["konten"]:
                    zeilen.append(("k", f"{kz['konto'].nummer} {kz['konto'].bezeichnung}", _chf(kz["betrag"])))
            else:
                zeilen.append(("s", z["label"], _chf(z["betrag"])))
        yield "berichte/bilanz-erfolgsrechnung.pdf", _pdf_bericht(
            f"Bilanz per {k.bis:%d.%m.%Y} und Erfolgsrechnung", zeilen), "Bilanz und Erfolgsrechnung"
        sl = k.sl
        sz = [("k", f"{r['nr']} {r['bezeichnung']}", f"{_chf(r['soll'])}   {_chf(r['haben'])}   {_chf(r['ende'])}")
              for r in sl["zeilen"]]
        sz.append(("t", "Total Soll / Haben", f"{_chf(sl['total_soll'])}   {_chf(sl['total_haben'])}"))
        yield "berichte/saldenliste.pdf", _pdf_bericht(
            f"Saldenliste {k.von:%d.%m.%Y} – {k.bis:%d.%m.%Y}  (Soll · Haben · Endsaldo)", sz), "Saldenliste"


class DatevWriter:
    key, label, standard = "datev", "DATEV-Buchungsstapel (bexio/Lexware/DATEV-Import)", False

    KOPF = ["Umsatz (ohne Soll/Haben-Kennzeichen)", "Soll/Haben-Kennzeichen", "WKZ Umsatz",
            "Kurs", "Basis-Umsatz", "WKZ Basis-Umsatz", "Konto", "Gegenkonto (ohne BU-Schlüssel)",
            "BU-Schlüssel", "Belegdatum", "Belegfeld 1", "Belegfeld 2", "Skonto", "Buchungstext"]

    def dateien(self, k: ExportKontext):
        yield f"datev-buchungsstapel-{k.label}.csv", datev_bytes(k.buchungen), \
            "gleiche Buchungen im DATEV-Format (Konto = Soll, Gegenkonto = Haben)"


def datev_bytes(buchungen) -> bytes:
    """DATEV-Buchungsstapel exakt wie TechPrax (Hauptbuch-Modus): Umsatz «1234,56»,
    Kennzeichen S, WKZ CHF, Belegdatum TTMM, Belegfeld 1 max. 36, Text max. 60."""
    zeilen = [[f"{b.betrag or 0:.2f}".replace(".", ","), "S", "CHF", "", "", "", b.soll, b.haben, "",
               b.datum.strftime("%d%m"), (b.beleg_nr or b.herkunft or "")[:36], "", "", (b.text or "")[:60]]
              for b in buchungen]
    return csv_bytes(DatevWriter.KOPF, zeilen)


WRITER = {w.key: w for w in (CsvWriter(), XlsxWriter(), PdfBerichteWriter(), DatevWriter())}
STANDARD_FORMATE = [k for k, w in WRITER.items() if w.standard]
WEITERE_FORMATE = [k for k, w in WRITER.items() if not w.standard]


def _chf(x) -> str:
    return f"{x or 0:,.2f}".replace(",", "'")


def _pdf_bericht(titel: str, zeilen) -> bytes:
    """Einfacher Tabellenbericht (reportlab). zeilen: (art, text, betrag)."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    from app import config
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    y = [H - 20 * mm]

    def kopf():
        c.setFont("Helvetica-Bold", 13)
        c.drawString(20 * mm, H - 15 * mm, titel)
        c.setFont("Helvetica", 8)
        c.drawString(20 * mm, H - 20 * mm, f"{getattr(config, 'FIRMA_NAME', '')} · erstellt "
                                           f"{datetime.now():%d.%m.%Y %H:%M}")
        y[0] = H - 28 * mm

    kopf()
    for art, text_, betrag in zeilen:
        if y[0] < 18 * mm:
            c.showPage()
            kopf()
        font, size, x = {"h": ("Helvetica-Bold", 11, 20), "s": ("Helvetica-Bold", 9, 22),
                         "t": ("Helvetica-Bold", 10, 20), "p": ("Helvetica", 9, 26),
                         "k": ("Helvetica", 8, 32)}.get(art, ("Helvetica", 9, 20))
        if art == "h":
            y[0] -= 3 * mm
        c.setFont(font, size)
        c.drawString(x * mm, y[0], str(text_)[:80])
        c.drawRightString(W - 20 * mm, y[0], str(betrag))
        if art == "t":
            c.line(20 * mm, y[0] - 1.5 * mm, W - 20 * mm, y[0] - 1.5 * mm)
            y[0] -= 2 * mm
        y[0] -= (5 if art in ("h", "t") else 4.2) * mm
    c.save()
    return buf.getvalue()


def rechnung_pdf_bytes(inv) -> bytes:
    """Rechnungs-PDF ueber pdf_service.generate_invoice_pdf, aber in einen
    temporaeren Ordner statt nach static/pdfs (Kopie der Funktion mit eigenem
    PDF_DIR – threadsicher, aendert das Modul nicht)."""
    from app.services import pdf_service
    f = pdf_service.generate_invoice_pdf
    with tempfile.TemporaryDirectory(prefix="bl-treuhand-") as tmp:
        g = dict(f.__globals__)
        g["PDF_DIR"] = tmp
        kopie = types.FunctionType(f.__code__, g, f.__name__, f.__defaults__, f.__closure__)
        pfad = kopie(inv)
        with open(pfad, "rb") as fh:
            return fh.read()


def _tarif595_pdfs(db: Session, von: date, bis: date):
    """[(dateiname, bytes)], [fehlend] – nur wenn das Modul vorhanden ist."""
    try:
        from app.models.tarif595 import Tarif595Beleg
        from app.services import tarif595_docs as docs
    except Exception:  # noqa: BLE001
        return None, []
    out, fehlend = [], []
    for b in (db.query(Tarif595Beleg).filter(Tarif595Beleg.status == "confirmed",
                                             Tarif595Beleg.invoice_date >= von,
                                             Tarif595Beleg.invoice_date <= bis).all()):
        try:
            out.append((f"belege/tarif595/Tarif595_{b.invoice_no}.pdf", docs.beleg_pdf(b.data)))
        except Exception as e:  # noqa: BLE001
            fehlend.append(f"Tarif-595-Beleg {b.invoice_no}: {e}")
    return out, fehlend


def periode_aus(art: str, jahr: int, nr: int = 1):
    """(von, bis, label) für art monat|quartal|jahr."""
    if art == "monat":
        von, bis = bh.monat_grenzen(jahr, nr)
        return von, bis, f"{jahr}-{nr:02d}"
    if art == "quartal":
        von, bis = bh.quartal_grenzen(jahr, nr)
        return von, bis, f"{jahr}-Q{nr}"
    return date(jahr, 1, 1), date(jahr, 12, 31), f"{jahr}"


def treuhand_zip(db: Session, von: date, bis: date, label: str, benutzer: str = "",
                 formate=None) -> bytes:
    """Ein-Klick-Paket fuer das Treuhandbuero (sync laeuft vorher im Router)."""
    from app import config
    from app.models.invoice import Invoice
    formate = [f for f in (formate or STANDARD_FORMATE) if f in WRITER]
    k = ExportKontext(db, von, bis, label, benutzer)
    buf = io.BytesIO()
    inhalt, fehlend = [], []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for key in formate:
            for name, data, notiz in WRITER[key].dateien(k):
                zf.writestr(name, data)
                inhalt.append(name + (f" ({notiz})" if notiz else ""))
        if "tagesabschluesse" not in k.tabellen:
            inhalt.append("tagesabschluesse – keine Tagesabschlüsse in dieser Periode erfasst")

        zf.writestr("mwst.txt", bmw.monat_text(db, von, bis, label).encode("utf-8"))
        inhalt.append("mwst.txt (MWST-Ziffern, gleiche Berechnung wie die MWST-Abrechnung)")

        pdf_n = 0
        for inv in (db.query(Invoice).filter(Invoice.status != "draft", Invoice.date >= von,
                                             Invoice.date <= bis).order_by(Invoice.invoice_nr).all()):
            try:
                zf.writestr(f"belege/rechnungen/Rechnung_{inv.invoice_nr}.pdf", rechnung_pdf_bytes(inv))
                pdf_n += 1
            except Exception as e:  # noqa: BLE001
                fehlend.append(f"Rechnung {inv.invoice_nr}: PDF konnte nicht erzeugt werden ({e})")
        inhalt.append(f"belege/rechnungen/ ({pdf_n} Rechnungs-PDFs)")

        t595, t_fehl = _tarif595_pdfs(db, von, bis)
        if t595 is not None:
            for name, data in t595:
                zf.writestr(name, data)
            inhalt.append(f"belege/tarif595/ ({len(t595)} Belege Tarif 595)")
            fehlend += t_fehl

        sl, ks = k.sl, bh.kontoset(db)
        doku = []
        for name, spalten in SPALTEN.items():
            doku.append(f"  {name}.csv:")
            doku += [f"    - {s}" + (f": {d}" if d else "") for s, d in spalten]
        idx = (f"Treuhand-Export · {getattr(config, 'FIRMA_NAME', 'Bodyline')}\n"
               f"Periode: {von:%d.%m.%Y} – {bis:%d.%m.%Y}\n"
               f"Erstellt: {datetime.now():%d.%m.%Y %H:%M}" + (f" von {benutzer}" if benutzer else "") + "\n"
               f"Formate: {', '.join(formate)}\n\n"
               "Inhalt:\n" + "\n".join(f"  - {x}" for x in inhalt) + "\n\n"
               + ("FEHLENDE DATEIEN:\n" + "\n".join(f"  - {x}" for x in fehlend) + "\n\n" if fehlend
                  else "Fehlende Dateien: keine\n\n")
               + "Kontrolle:\n"
               + f"  - Journal Soll CHF {_chf(sl['total_soll'])} = Haben CHF {_chf(sl['total_haben'])}"
               + ("  (ausgeglichen)\n" if not sl["differenz"] else "  (DIFFERENZ!)\n")
               + f"  - Saldo Debitoren {ks['konto_debitoren']} per {bis:%d.%m.%Y}: CHF "
                 f"{_chf(bh.saldo(db, ks['konto_debitoren'], bis))} / offene Posten debitoren.csv: CHF "
                 f"{_chf(k.offen_total)}\n"
               + f"  - Saldo Abo-Vorauszahlungen {ks['konto_abo_voraus']} per {bis:%d.%m.%Y}: CHF "
                 f"{_chf(k.abo['saldo_konto'])} / Summe abo-abgrenzung.csv (laut Journal): CHF "
                 f"{_chf(k.abo['summe_journal'])}\n\n"
               "Buchungsregeln:\n"
               f"  - Abo-Rechnungen: Debitoren {ks['konto_debitoren']} an Vorauszahlungen Kunden "
               f"{ks['konto_abo_voraus']} (netto) + MWST {ks['konto_mwst']}.\n"
               "    Die MWST ist bei Rechnungsstellung geschuldet (vereinbartes Entgelt), der Ertrag wird\n"
               f"    taggenau über die Vertragsdauer aufgelöst: {ks['konto_abo_voraus']} an "
               f"{ks['konto_abo_ertrag']} je Vertrag und Monat\n"
               "    (Herkunft abgrenzung:<vertrag>:<JJJJ-MM>, per Monatsende bzw. Vertragsende).\n"
               f"    Am Jahresende entspricht der Saldo {ks['konto_abo_voraus']} den passiven "
               "Rechnungsabgrenzungen – keine zusätzliche Abgrenzung nötig.\n"
               f"  - Rechnungen ohne Vertrag: direkt Ertrag {ks['konto_ertrag_rechnung']}. "
               "Frühere Kassenverkäufe: direkt Ertrag (ohne Abgrenzung).\n"
               f"  - Zahlungen: bar → {ks['konto_kasse']}, Karte/TWINT → {ks['konto_karten']} (Durchlauf bis "
               f"zur Gutschrift), Bank/QR → {ks['konto_bank']}.\n"
               "    Kartenkommissionen bitte auf 6940 buchen.\n\n"
               "Spalten der CSV-Dateien (Semikolon, UTF-8 mit BOM, Datum TT.MM.JJJJ, Beträge mit Punkt):\n"
               + "\n".join(doku) + "\n")
        zf.writestr("INDEX.txt", idx.encode("utf-8"))
    return buf.getvalue()


def dateiname_firma() -> str:
    from app import config
    return (getattr(config, "FIRMA_NAME", "bodyline") or "bodyline").lower().replace(" ", "-") \
        .replace(".", "")[:20]
