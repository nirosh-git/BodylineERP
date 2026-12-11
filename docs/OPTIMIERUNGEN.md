# Optimierungen – Prüfung vom 11.12.2026

Drei Prüfungen über den Code: Zugriff und Datenschutz, Geld und Datenintegrität,
Abläufe am Empfang und im Büro. Die wichtigsten Funde sind im Code nachgeprüft.
Nach Paketen geordnet, das dringendste zuerst.

## Paket 1 – Kiosk und Check-in (dringend, vor jedem Netzwerk-/Cloud-Betrieb)

**Erledigt am 11.12.2026** (alle Punkte 1–7, dazu Submit-Handler aus Punkt 24 und
manueller Check-in am Empfang). Details: `docs/SICHERHEIT.md`, Tests: `tests/test_kiosk.py`.

| # | Problem | Stelle |
|---|---------|--------|
| 1 | Kiosk-Schnittstellen ohne Anmeldung: `/checkin/scan`, `/checkin/scan-by-name`, `/checkin/present-list-api`, `/members/api/search`. Wer den Server erreicht, kann Namen, Fotos, offene Beträge auslesen und Leute ein-/auschecken (jeder Check-in zieht einen Punkt der Punktekarte ab). | `app/routers/checkin.py:178,266,318`, `app/routers/members.py:509` |
| 2 | Mitgliederfotos öffentlich unter `/uploads/photos/…` | `app/main.py:184` |
| 3 | Ratenzahler sind am Kiosk ab dem ersten Tag ROT: alle Raten-Rechnungen werden sofort als «sent» angelegt, der Kiosk zählt jede offene Rechnung, egal wann fällig. Dasselbe bläht «offene Beträge» im Dashboard auf. | `checkin.py:98-111`, `contracts.py:399-411` |
| 4 | Der Kiosk zeigt den offenen Betrag öffentlich an; die Leiste «Gerade im Studio» zeigt volle Namen und Fotos (Datenschutz). | `checkin.py:108`, `terminal.html:96,232` |
| 5 | Doppelscan checkt sofort wieder aus; ein abgelehnter (roter) Scan zählt trotzdem als anwesend und zieht einen Punkt ab. | `checkin.py:129-153,216-225` |
| 6 | Kiosk spricht Kunden mit «du» an («Halte deinen Ausweis…»). | `terminal.html:93,255` |
| 7 | `/dashboard` hat keine Rollenprüfung – Terminal-Konten (Rolle 0) sehen Umsatz und offene Beträge. | `app/main.py:217` |

## Paket 2 – Geld und Buchhaltung

| # | Problem | Stelle |
|---|---------|--------|
| 8 | Alte BESR-/CSV-Importe unter Rechnungen buchen dieselbe Datei beim zweiten Hochladen nochmals; CSV ordnet nach Betrag zu und kann fremde Rechnungen treffen. Der neue `/bank`-Abgleich hat diese Sperre schon. | `app/routers/invoices.py:147-219`, `services/besr_service.py`, `services/bank_import_service.py` |
| 9 | Zahlung erfassen ohne Prüfung: negative Beträge, `nan`, Überzahlung, Zahlung auf stornierte Rechnungen; Rundung fehlt (1.37 + 48.73 ergibt 50.0999…, Rechnung bleibt «Teilbezahlt» und der Kiosk ROT mit «CHF 0.00»). | `invoices.py:259-293` |
| 10 | Das Zahlungsfeld hat `step="0.05"`, Raten sind aber auf Rappen gerundet (z. B. 83.33) – der Browser blockiert den vorgeschlagenen Betrag. | `invoices/detail.html:242` |
| 11 | Zwei gleichzeitige Buchhaltungs-Syncs können doppelte Journalzeilen erzeugen (keine Sperre, kein eindeutiger Index). Der Sync läuft wegen der Check-in-Zahl in der Signatur fast bei jedem Seitenaufruf. | `services/buchhaltung.py:627-740`, `buchhaltung_abo.py:292` |
| 12 | Vertrag wird vor der Zahlungswahl gespeichert. Bricht man ab, ist er aktiv ohne Rechnung (Mitglied grün, kein Umsatz). F5 auf der Zahlungsseite legt einen zweiten Vertrag an. | `contracts.py:472-497` |
| 13 | Rechnungsnummer im manuellen Formular wird beim Öffnen vergeben → Kollision mit gleichzeitigem Abo-Verkauf ergibt 500 und verlorene Eingaben. | `invoices.py:93-140` |
| 14 | Keine Stornos: Zahlung oder Rechnung lassen sich nicht rückgängig machen. | `invoices.py` |
| 15 | MWST unter `/finanzen` (Zahlungen, Float) und `/buchhaltung/mwst` (Rechnungen, Decimal) ergeben verschiedene Zahlen. | `services/finanzen_service.py:53,173` |
| 16 | Fehler beim Lesen alter Kassendaten werden verschluckt → ein Sync würde alle `kasse:*`-Buchungen stornieren. | `services/buchhaltung.py:582-592` |

## Paket 3 – Betrieb und Stabilität

| # | Problem | Stelle |
|---|---------|--------|
| 17 | Backups nur per Knopf, ohne Rotation, auf derselben Platte; Fotos und `data/.secret_key` fehlen. | `app/routers/system.py:178-220` |
| 18 | Viele alte Routen sind `async def` mit synchroner DB/PDF/Excel-Arbeit → blockieren den ganzen Server (auch den Kiosk). Kein `busy_timeout` gesetzt. | `app/database.py:44`, Routen in invoices/reports/system/members/checkin |
| 19 | Fehlende Indizes (checkins.member_id/checkin_time, member_contracts.member_id, invoices.member_id/status, payments.invoice_id) und N+1-Abfragen in Statistik und Dashboard. | `app/models/*`, `reports.py:78,153`, `main.py:235,282` |
| 20 | Veraltete Starlette 0.38 / python-multipart 0.0.9 mit bekannten Speicher-DoS-Lücken. | `requirements.txt` |
| 21 | Portal-Loginlink nimmt den Host aus der Anfrage, wenn `PORTAL_URL` leer ist → Link könnte auf fremde Domain zeigen. | `services/portal_auth.py:46` |
| 22 | Service Worker cacht Portalseiten (inkl. QR-Ausweis) auch nach dem Abmelden; CSS/JS veralten nach Updates. | `app/static/…/sw.js` |

## Paket 4 – Bedienung

| # | Problem | Stelle |
|---|---------|--------|
| 23 | Keine Fehlerseiten: 400/404 zeigen rohes JSON (`{"detail":"Not Found"}`), Eingaben gehen verloren. | `app/main.py` |
| 24 | Globaler Submit-Handler ignoriert «Abbrechen» bei Bestätigungen; Button bleibt 5 s gesperrt, Symbole gehen verloren. | `app/static/js/app.js:50-67` |
| 25 | Keine Erfolgsmeldung nach dem Speichern (Toast vorhanden, aber nie genutzt). | `bodyline.js:21` |
| 26 | Abo-Verkauf: Mitglied als lange Auswahlliste statt Suche, Startdatum nicht vorbelegt, Enddatum rechnet bei Typwechsel nicht neu (und anders als der Server). | `contracts/form.html` |
| 27 | Rechnungsformular: Einzelpreis ist netto, MWST kommt obendrauf – anders als die «inkl. MwSt»-Preise. | `invoices/form.html:70`, `invoices.py:116` |
| 28 | Sitzung endet fix nach 8 h, auch mitten in der Schicht. | `app/auth.py` |
| 29 | Kontrast im hellen Thema unter 4.5:1 (weisser Text auf Orange, grüner/gelber Statustext). | `bodyline.css:125-136` |

## Grössere Ideen

- **Mahnlauf:** Rechnungen nach Fälligkeit + X Tagen automatisch überfällig; Mahn-PDF mit QR-Rechnung, Gebühr, neue Frist, Versand per E-Mail. Nur überfällige Rechnungen sperren am Kiosk.
- **Verlängern und Kündigen:** «Verlängern» mit einem Klick (neuer Vertrag + Rechnung); Kündigung mit Datum, Grund, Frist; Liste ausgelaufener Abos für Rückgewinnung. Heute verschiebt «Verlängern» nur das Enddatum, ohne Rechnung.
- **«Heute»-Eingang am Empfang:** rote Scans live, offene Portal-Anfragen, Verträge ohne Zahlung, heute fällige Rechnungen.
- **Rechnungen direkt mailen** (QR-Rechnung als PDF) statt nur «als gesendet markieren».
- **Schnellaktionen in Ctrl+K:** Einchecken, Abo verkaufen, Ausweis, Zahlung erfassen direkt aus der Mitgliedersuche.

## Geprüft und in Ordnung

Portal-Daten strikt pro Mitglied getrennt (kein Zugriff auf fremde Pläne/Rechnungen),
Portal-Tokens stark und einmalig, Rollen für Bank/Buchhaltung/Benutzer korrekt,
kein XXE beim XML-Import, Vertragsdokumente privat abgelegt, Jinja-Escaping aktiv,
keine offenen Weiterleitungen, kein SQL aus Benutzereingaben, Buchhaltungskern mit
Decimal und korrekter Rundung, neuer Bankabgleich mit Doppelsperre, Backups über die
SQLite-Backup-API.
