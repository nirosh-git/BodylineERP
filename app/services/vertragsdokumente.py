"""Unterschriebene Verträge hochladen und als PDF ablegen.

Erlaubt sind ein PDF (z. B. vom Scanner) oder ein bis mehrere Fotos/Scans
(JPG, PNG, WebP, TIFF). Fotos werden gedreht wie aufgenommen (EXIF),
verkleinert und je Bild als eine A4-Seite in ein PDF gesetzt.
"""
from __future__ import annotations

import hashlib
import io
import os
import re
import uuid
from dataclasses import dataclass

from app.config import DATA_DIR

DOK_DIR = os.path.join(DATA_DIR, "dokumente", "vertraege")

MAX_DATEI = 20 * 1024 * 1024      # je Datei
MAX_TOTAL = 60 * 1024 * 1024      # je Upload
MAX_DATEIEN = 30                  # Seiten/Fotos je Upload
MAX_KANTE = 2200                  # px, lange Seite (≈ A4 mit 190 dpi)
JPEG_QUALITAET = 82

BILD_ENDUNGEN = (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp", ".gif")


class DokumentFehler(ValueError):
    """Verständliche Fehlermeldung für die Oberfläche."""


@dataclass
class PdfErgebnis:
    daten: bytes
    seiten: int | None


def _ist_pdf(daten: bytes) -> bool:
    return daten[:1024].lstrip().startswith(b"%PDF-")


def pdf_seiten(daten: bytes) -> int | None:
    """Seitenzahl grob aus dem PDF lesen (ohne Zusatzbibliothek)."""
    n = len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", daten))
    return n or None


def _bild_zu_jpeg(name: str, daten: bytes) -> tuple[bytes, int, int]:
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        img = Image.open(io.BytesIO(daten))
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        if name.lower().endswith((".heic", ".heif")):
            raise DokumentFehler(
                f"«{name}» ist im iPhone-Format HEIC. Bitte als JPG oder PDF hochladen "
                "(iPhone: Einstellungen › Kamera › Formate › «Maximale Kompatibilität»).")
        raise DokumentFehler(f"«{name}» ist weder ein PDF noch ein lesbares Bild.")

    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        weiss = Image.new("RGB", img.size, (255, 255, 255))
        weiss.paste(img, mask=img.split()[-1])
        img = weiss
    elif img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    img.thumbnail((MAX_KANTE, MAX_KANTE), Image.LANCZOS)

    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=JPEG_QUALITAET, optimize=True)
    return buf.getvalue(), img.width, img.height


def bilder_zu_pdf(bilder: list[tuple[str, bytes]], titel: str = "Vertrag") -> PdfErgebnis:
    """Je Bild eine A4-Seite (hoch oder quer, je nach Bild), Bild eingepasst."""
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(titel)
    c.setAuthor("Bodyline")
    rand = 5 * mm
    for name, daten in bilder:
        jpeg, w, h = _bild_zu_jpeg(name, daten)
        seite = landscape(A4) if w > h else A4
        c.setPageSize(seite)
        pw, ph = seite
        massstab = min((pw - 2 * rand) / w, (ph - 2 * rand) / h)
        bw, bh = w * massstab, h * massstab
        c.drawImage(ImageReader(io.BytesIO(jpeg)), (pw - bw) / 2, (ph - bh) / 2, bw, bh)
        c.showPage()
    c.save()
    return PdfErgebnis(buf.getvalue(), len(bilder))


def erstelle_pdf(dateien: list[tuple[str, bytes]], titel: str = "Vertrag") -> PdfErgebnis:
    """Aus den hochgeladenen Dateien ein PDF machen (oder ein PDF übernehmen)."""
    dateien = [(n or "Datei", d) for n, d in dateien if d]
    if not dateien:
        raise DokumentFehler("Bitte eine Datei auswählen.")
    if len(dateien) > MAX_DATEIEN:
        raise DokumentFehler(f"Höchstens {MAX_DATEIEN} Dateien auf einmal.")
    if sum(len(d) for _, d in dateien) > MAX_TOTAL:
        raise DokumentFehler("Die Dateien sind zusammen zu gross (max. 60 MB).")
    for name, daten in dateien:
        if len(daten) > MAX_DATEI:
            raise DokumentFehler(f"«{name}» ist zu gross (max. 20 MB je Datei).")

    pdfs = [(n, d) for n, d in dateien if _ist_pdf(d)]
    if pdfs:
        if len(dateien) > 1:
            raise DokumentFehler(
                "Bitte entweder ein einzelnes PDF oder nur Fotos hochladen, nicht gemischt.")
        name, daten = pdfs[0]
        if b"%%EOF" not in daten[-2048:]:
            raise DokumentFehler(f"«{name}» ist kein vollständiges PDF.")
        if re.search(rb"/Encrypt\b", daten):
            raise DokumentFehler(f"«{name}» ist passwortgeschützt. Bitte ohne Passwort speichern.")
        return PdfErgebnis(daten, pdf_seiten(daten))
    return bilder_zu_pdf(dateien, titel)


def speichern(member_id: int, pdf: bytes) -> tuple[str, str]:
    """PDF ablegen. Gibt (relativer Pfad, sha256) zurück."""
    rel = f"{int(member_id)}/{uuid.uuid4().hex}.pdf"
    ziel = os.path.join(DOK_DIR, rel)
    os.makedirs(os.path.dirname(ziel), exist_ok=True)
    tmp = ziel + ".tmp"
    with open(tmp, "wb") as f:
        f.write(pdf)
    os.replace(tmp, ziel)
    return rel, hashlib.sha256(pdf).hexdigest()


def pfad(rel: str) -> str:
    """Absoluter Pfad, nur innerhalb von DOK_DIR."""
    basis = os.path.realpath(DOK_DIR)
    voll = os.path.realpath(os.path.join(basis, rel))
    if os.path.commonpath([basis, voll]) != basis:
        raise DokumentFehler("Ungültiger Dateipfad.")
    return voll


def download_name(dok, member) -> str:
    teile = ["Vertrag", member.kundennummer or str(member.id),
             member.nachname or "", member.vorname or ""]
    if dok.unterschrieben_am:
        teile.append(dok.unterschrieben_am.strftime("%Y-%m-%d"))
    roh = "_".join(t for t in teile if t)
    roh = (roh.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
           .replace("Ä", "Ae").replace("Ö", "Oe").replace("Ü", "Ue"))
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", roh).strip("-") + ".pdf"
