# Kundenportal (App für Mitglieder)

Adresse: `/portal/` – eine mobile Web-App, die sich auf dem Handy wie eine App
auf dem Home-Bildschirm speichern lässt (PWA). Kunden sehen dort:

- **Ausweis** mit QR-Code für Check-in und Check-out am Kiosk (funktioniert auch offline)
- **Training**: eigene Trainingspläne zusammenstellen, Trainings erfassen, Verlauf
- **Abo**: Status, Rest-Eintritte, Änderungswünsche (Time-Stop, Verlängerung, Wechsel, Kündigung)
- **Angebote**: Abos, Kurse und Stempelkarten bestellen (auch frei wählbare Menge)
- **Dokumente**: Rechnungen (mit QR-Einzahlungsschein), Rückforderungsbelege Tarif 595, unterschriebene Verträge
- **Profil**: Adresse, Telefon und Krankenkassen-Angaben selbst ergänzen; angemeldete Geräte verwalten

## Anmeldung ohne Passwort

| Weg | Ablauf |
|---|---|
| E-Mail | Kunde gibt seine E-Mail ein → erhält E-Mail mit **6-stelligem Code** und **Link** (15 Min., einmalig). |
| QR am Empfang | Mitglied öffnen → Kachel «Kundenportal» → **Anmelde-QR zeigen** → Kunde scannt mit der Handykamera (10 Min.). |
| Einladung | Tarif-595-Kachel → **Link zum Ergänzen senden** (oder «Einladung senden»): Link per E-Mail, 7 Tage gültig, führt direkt zu «Daten ergänzen». |

Danach bleibt das Gerät **180 Tage angemeldet** (`PORTAL_SITZUNG_TAGE`).
Warum Code *und* Link: Auf dem iPhone hat die installierte App einen eigenen
Speicher. Ein Link aus dem Mailprogramm öffnet Safari, nicht die App – den Code
tippt man direkt in der App ein.

Sicherheit:

- Tokens, Codes und Sitzungen werden nur gehasht gespeichert.
- Nach 5 falschen Codes ist Schluss, und pro Adresse sind höchstens 5 Anfragen pro Stunde möglich.
- Die Antwort verrät nicht, ob eine E-Mail-Adresse bekannt ist.
- Links aus E-Mails werden erst nach einem Klick auf «Weiter» eingelöst. So verbrauchen Virenscanner im Mailprogramm den Link nicht.
- Kunde und Empfang können Geräte abmelden.

Name und E-Mail ändert nur der Empfang, weil die E-Mail das Login ist.

## QR-Ausweis

Inhalt: `BL1.<id>.<version>.<signatur>` – fälschungssicher (HMAC mit `SECRET_KEY`).
Der Kiosk nimmt ihn wie einen Barcode an (2D-Scanner oder **Kamera-Modus** auf
Tablets mit Chrome). Handy verloren → Mitglied → **QR-Ausweis ersetzen**: der
alte Code wird am Kiosk abgewiesen. Der gedruckte Ausweis (Kundennummer) gilt weiter.

## Bestellungen und Änderungen

Bei der Vertragsart einstellen (Abos › Abo-Arten):

- **Kategorie:** Abo, Kurs oder Stempelkarte. Leer heisst automatisch.
- **Im Kundenportal bestellbar**
- **Menge frei wählbar** (nur Punktekarte): Preis pro Eintritt sowie Mindest- und Höchstmenge

Bestellungen werden nicht automatisch zu Verträgen, weil es keine Online-Zahlung gibt.
Sie landen unter **Portal-Anfragen** (Menü «Alle»):

- **Bestellung:** «Vertrag erfassen» öffnet das Vertragsformular vorausgefüllt. Nach dem Speichern ist die Anfrage erledigt.
- **Time-Stop:** «Time-Stop eintragen» übernimmt die Daten direkt in den Vertrag.
- **Verlängerung oder Wechsel:** Vertrag erfassen, vorausgefüllt.
- **Kündigung und Anderes:** bearbeiten und mit einer Antwort an den Kunden abschliessen.

Gekaufte Menge und Preis stehen am Vertrag (`menge`, `preis`). Rechnung,
Check-in (Rest-Eintritte), Buchhaltung (Auflösung pro Eintritt) und Tarif 595
rechnen damit.

## Einrichtung (.env)

```
PORTAL_URL=https://portal.bodyline.ch   # Adresse in E-Mails/QR; lokal leer lassen
SMTP_HOST=mail.example.ch
SMTP_PORT=587
SMTP_USER=...
SMTP_PASSWORD=...
SMTP_FROM=info@bodyline.ch
SMTP_SICHERHEIT=starttls                 # starttls | ssl | none
COOKIE_SECURE=true                       # hinter HTTPS
```

Ohne SMTP funktioniert alles ausser dem E-Mail-Login. Einladungslinks zeigt
die App dann zum Kopieren, als QR-Code und als «Im Mailprogramm öffnen» an.
Für die Installation als App verlangen Handys **HTTPS**. Lokal im WLAN geht es
nur eingeschränkt, im Cloud-Betrieb voll.
