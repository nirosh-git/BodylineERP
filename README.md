# Bodyline ERP

Verwaltungssoftware für das Fitnesszentrum Bodyline (Nachfolge der bisherigen
Studio-Software). Browser-App auf Basis von FastAPI, Jinja2/Bootstrap und
SQLite; vorbereitet für den späteren Betrieb in der Cloud.

Anforderungen: `docs/anforderungen/` (Pflichtenheft ERP_NK).

Umfang: reines Fitnesscenter-System – Mitglieder, Check-in, Abo-Verwaltung und
Abo-Verkauf. Bezahlt wird ein Abo per Rechnung (QR-Rechnung, auch in Raten),
Karte, Twint oder bar; Sofortzahlungen erzeugen eine bezahlte Rechnung als
Quittung. Tagesabschluss und MwSt-Abrechnung (`/finanzen/`) rechnen mit den
Zahlungseingängen. Eine Kasse für Produkte (POS) gibt es nicht mehr.

## Lokal starten

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python run_server.py --open
```

Oder Doppelklick auf `start_bodyline.bat`. Die App läuft dann unter
<http://127.0.0.1:8000>.

## Einstellungen

Alle Einstellungen kommen aus Umgebungsvariablen oder einer Datei `.env` im
Projektordner (Vorlage: `.env.example`). Wichtig vor dem Produktivbetrieb:

- `FIRMA_*` – Firmendaten für Rechnungen
- `FIRMA_IBAN` – IBAN oder QR-IBAN; ohne IBAN fehlt der QR-Zahlteil
- `SECRET_KEY` – in der Cloud fest setzen (lokal wird er automatisch erzeugt)
- `HOST=0.0.0.0`, `COOKIE_SECURE=true` – für den Betrieb hinter HTTPS

## Daten

- `data/` – fünf SQLite-Datenbanken (Stammdaten, Verträge, Finanzen,
  Check-in, Artikel); nicht im Git. Artikel und alte Kassenverkäufe bleiben
  nur als Altdaten erhalten (alte Verkäufe fliessen lesend in Tagesabschluss
  und MwSt ein).
- `uploads/` – Fotos und Dokumente; nicht im Git
- Backup: in der App unter System → Backup (ZIP aller Datenbanken)

Beim Start laufen automatisch kleine Migrationen (`app/migrations.py`):
fehlende Spalten ergänzen, MwSt-Sätze der Stammdaten auf 8.1 % / 2.6 %.

## Desktop-Variante (alt)

`bodyline_desktop.py` startet die App in einem eigenen Fenster (pywebview),
`build_windows.bat` baut daraus eine EXE. Abhängigkeiten dafür:
`requirements-desktop.txt`.
