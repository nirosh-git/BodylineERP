"""
QR-Rechnung (Swiss QR-bill)
===========================
Seit 1.10.2022 ersetzt die QR-Rechnung die alten Einzahlungsscheine (ES/ESR).
Dieses Modul erzeugt den normgerechten Zahlteil (Empfangsschein +
Zahlteil, 210 × 105 mm) mit der Bibliothek "qrbill" und setzt ihn unten auf
die Rechnungsseite.

Referenz je nach Konto:
- QR-IBAN (Institut-ID 30000–31999) → QR-Referenz (QRR, 27 Ziffern)
- normale IBAN                      → Creditor Reference (SCOR, "RF…")
Beide werden aus der Rechnungsnummer gebildet und bei der Rechnung als
payment_reference gespeichert, damit der Bankimport sie wiederfindet.
"""
import io
import re
from typing import Optional

from app import config


def _iban_compact(iban: str) -> str:
    return re.sub(r"\s", "", iban or "").upper()


def ist_qr_iban(iban: str) -> bool:
    iban = _iban_compact(iban)
    try:
        return 30000 <= int(iban[4:9]) <= 31999
    except ValueError:
        return False


def zahlungsreferenz(invoice_nr: str, iban: Optional[str] = None) -> Optional[str]:
    """Referenz für die QR-Rechnung aus der Rechnungsnummer (z.B. 2026-0001)."""
    iban = _iban_compact(iban if iban is not None else config.FIRMA_IBAN)
    if not iban:
        return None
    ziffern = re.sub(r"\D", "", invoice_nr or "")
    if not ziffern:
        return None
    if ist_qr_iban(iban):
        from stdnum.ch import esr
        basis = ziffern[-26:].zfill(26)
        return basis + esr.calc_check_digit(basis)
    from stdnum.iso7064 import mod_97_10
    nutzteil = ziffern[-21:]
    return "RF" + mod_97_10.calc_check_digits(nutzteil + "RF") + nutzteil


def referenz_passt(ref: Optional[str], iban: Optional[str] = None) -> bool:
    """Ist die gespeicherte Referenz für das Konto gültig?"""
    if not ref:
        return False
    iban = iban if iban is not None else config.FIRMA_IBAN
    ref = ref.replace(" ", "")
    if ist_qr_iban(iban):
        from stdnum.ch import esr
        return esr.is_valid(ref)
    from stdnum import iso11649
    return ref.upper().startswith("RF") and iso11649.is_valid(ref)


def stelle_referenz_sicher(invoice, db) -> None:
    """Setzt eine gültige QR-Referenz, falls die Rechnung noch keine hat."""
    if not config.FIRMA_IBAN or referenz_passt(invoice.payment_reference):
        return
    ref = zahlungsreferenz(invoice.invoice_nr)
    if ref:
        invoice.payment_reference = ref
        db.commit()


def _schuldner(member) -> Optional[dict]:
    if not member or not member.plz or not member.ort:
        return None  # leeres Feld auf dem Zahlteil – Kunde füllt von Hand aus
    name = (member.display_name or "").strip()[:70]
    if not name:
        return None
    return {
        "name": name,
        "street": (member.strasse or "")[:70],
        "house_num": (member.hausnr or "")[:16],
        "pcode": member.plz[:16],
        "city": member.ort[:35],
        "country": (member.land or "CH").upper(),
    }


def qr_zahlteil(invoice):
    """Zahlteil als reportlab-Drawing, oder None (keine IBAN / nichts offen)."""
    if not config.FIRMA_IBAN:
        return None
    offen = round(invoice.open_amount, 2)
    if offen <= 0:
        return None

    from qrbill import QRBill
    from svglib.svglib import svg2rlg

    bill = QRBill(
        account=config.FIRMA_IBAN,
        creditor={
            "name": config.FIRMA_NAME,
            "street": config.FIRMA_STRASSE,
            "house_num": config.FIRMA_HAUSNR,
            "pcode": config.FIRMA_PLZ,
            "city": config.FIRMA_ORT,
            "country": config.FIRMA_LAND,
        },
        debtor=_schuldner(invoice.member),
        amount=f"{offen:.2f}",
        currency="CHF",
        reference_number=invoice.payment_reference or zahlungsreferenz(invoice.invoice_nr),
        additional_information=f"Rechnung {invoice.invoice_nr}",
        language="de",
    )
    svg = io.StringIO()
    bill.as_svg(svg)
    # svglib löst "Arial" je nach System falsch auf (z.B. nur Arial Bold unter
    # Windows). Helvetica ist laut Style Guide ebenfalls zulässig und in
    # reportlab eingebaut → identisches Ergebnis lokal und auf dem Server.
    svg_text = svg.getvalue().replace('font-family="Arial,Helvetica"', 'font-family="Helvetica"')
    return svg2rlg(io.BytesIO(svg_text.encode("utf-8")))


def qr_flowable(drawing):
    """Platypus-Flowable, das den Zahlteil am unteren Seitenrand zeichnet.

    Belegt den restlichen Platz der Seite; reicht er nicht, wird vorher
    (per CondPageBreak) eine neue Seite begonnen.
    """
    from reportlab.graphics import renderPDF
    from reportlab.platypus import Flowable

    class _QRZahlteil(Flowable):
        def wrap(self, avail_width, avail_height):
            self._h = avail_height
            return avail_width, avail_height

        def draw(self):
            c = self.canv
            # Absolute Position der Flowable-Unterkante → an Seitenrand y=0
            ax, ay = c.absolutePosition(0, 0)
            c.saveState()
            c.translate(-ax, -ay)
            renderPDF.draw(drawing, c, 0, 0)
            c.restoreState()

    return _QRZahlteil()
