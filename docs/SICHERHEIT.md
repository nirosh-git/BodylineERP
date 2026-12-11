# Sicherheit: Formulare und Anmeldung

## Schutz gegen gefälschte Formulare (CSRF)

Gilt für jede POST-, PUT-, PATCH- und DELETE-Anfrage, im ERP und im Kundenportal
(`app/security.py`). Es gibt zwei Schichten:

1. **Herkunft:** Der Browser meldet mit `Sec-Fetch-Site` bzw. `Origin`, woher ein
   Formular kommt. Kommt es von einer fremden Seite, weist der Server es ab.
2. **Token:** Jeder Browser erhält ein zufälliges Geheimnis im Cookie `bl_csrf`
   (httponly, 400 Tage, wird bei jedem Seitenaufruf erneuert). Daraus wird ein
   Token abgeleitet, das jedes Formular mitschicken muss.
   - In einer Vorlage: `{{ csrf_feld() }}` direkt nach dem `<form method="POST" …>`.
     Der Test `test_jedes_post_formular_hat_token` schlägt fehl, wenn das Feld
     irgendwo fehlt.
   - Für `fetch()`: Header `X-CSRF-Token` mit dem Wert aus
     `<meta name="csrf-token">`. Dieses Meta-Tag steht in `base.html`,
     `portal/base.html`, `login.html` und auf dem Kiosk.

Wird eine Anfrage abgewiesen, bekommt der Browser den Status 403. Formulare
zeigen eine Seite mit dem Hinweis «Bitte noch einmal versuchen», `fetch()`
erhält JSON mit `{"ok": false}`. Der Kiosk lädt sich in diesem Fall selbst neu.

Zusätzlich setzt der Server bei jeder Antwort diese Header: `X-Frame-Options: SAMEORIGIN`
(Schutz vor Clickjacking), `X-Content-Type-Options: nosniff` und `Referrer-Policy: same-origin`.

**Hinter einem Reverse-Proxy bzw. in der Cloud:** Die eigene Adresse und `PORTAL_URL`
gelten automatisch. Kommen Formulare von einer weiteren Adresse, gehört diese in
`CSRF_TRUSTED_ORIGINS`.

## Anmeldung ERP

- **Sperre nach Fehlversuchen** (Tabelle `login_versuche`): Innerhalb von 15 Minuten
  sind 5 Fehlversuche pro Benutzername und Gerät (IP) erlaubt, 20 pro Gerät und
  50 pro Benutzername. Danach gibt es eine Wartezeit. Eine erfolgreiche Anmeldung
  setzt den Zähler für dieses Gerät zurück. Einträge werden nach 30 Tagen gelöscht.
- Die Fehlermeldung ist für unbekannte Benutzer und falsche Passwörter gleich.
  Auch die Antwortzeit ist gleich, weil der Server in beiden Fällen bcrypt rechnet.
- **Passwortregeln:** mindestens 10 Zeichen, kein bekanntes Passwort (z. B.
  admin123, passwort123, bodyline…), nicht nur ein oder zwei Zeichen wiederholt
  und den Benutzernamen nicht enthaltend.
- **Pflicht zum Wechsel:** Nach der Anmeldung mit einem Standard- oder schwachen
  Passwort kommt man nur noch auf `/system/password`. Dasselbe gilt, wenn das Büro
  ein Passwort für jemand anderen setzt.
- Ändert jemand sein Passwort, sind seine Sitzungen auf allen anderen Geräten
  beendet, weil die Sitzung einen Fingerabdruck des Passwort-Hashes enthält.

## Standard-Passwörter (admin123 / empfang123)

| Betrieb | Verhalten |
|---|---|
| Nur lokal (`HOST=127.0.0.1`) | Anmeldung möglich, danach ist der Wechsel Pflicht |
| Netzwerk/Cloud (`HOST=0.0.0.0` o. ä.) | Anmeldung mit Standard-Passwort **wird abgelehnt** |

Für den Betrieb im Netzwerk oder in der Cloud setzt man in der `.env` die
Variablen `BODYLINE_ADMIN_PASSWORT` und `BODYLINE_EMPFANG_PASSWORT`. Beim Start
ersetzen sie ein noch gesetztes Standard-Passwort. Bei einer neuen Installation
ohne diese Variablen erzeugt der Server im Netzwerkbetrieb ein Zufallspasswort
und schreibt es einmal ins Log.

## Check-in-Kiosk und Fotos

- Der Kiosk (`/checkin/terminal`) und seine Schnittstellen (`/checkin/scan`,
  `/checkin/present-count`, `/checkin/present-list-api`) laufen nur
  - mit ERP-Anmeldung (jede Rolle, auch «Terminal»), oder
  - auf einem **freigeschalteten Gerät**: angemeldet den Kiosk öffnen →
    «Gerät freischalten». Das Gerät bekommt ein Cookie `bl_kiosk` (400 Tage),
    gespeichert wird nur ein Hash (`kiosk_geraete`). Die Mitarbeiter-Anmeldung
    auf dem Gerät wird dabei beendet.
- Das Büro sieht und sperrt Geräte unter System → Kiosk-Geräte.
- Konten mit Rolle «Terminal» landen nach der Anmeldung direkt am Kiosk und
  sehen kein Dashboard.
- Am Kiosk nur Kundennummer, QR-Ausweis oder gedruckter Barcode `BL000123` –
  keine nackte interne ID mehr (sonst liesse sich 1, 2, 3 … durchprobieren).
- Kein offener Betrag auf dem Bildschirm («Offene Rechnung»); die Leiste
  «Gerade im Studio» zeigt nur «Vorname N.» ohne Foto.
- Mitgliederfotos `/uploads/photos/…` nur mit Kiosk-Zugang oder ERP-Anmeldung;
  Kunden sehen ihr eigenes Foto über `/portal/foto`. Der Rest von `/uploads`
  wird nicht mehr ausgeliefert.
- Mitgliedersuche `/members/api/search` nur für Empfang/Büro.

Zutrittsregeln am Kiosk:
- Rot wegen Geld nur bei **fälligen** Rechnungen (Fälligkeit vorbei, ohne
  Datum, oder gemahnt). Raten mit späterem Datum sperren nicht.
- Bei Rot wird nichts erfasst und kein Punkt abgezogen. Der Empfang kann auf
  der Mitgliederseite «Einchecken» (auch trotz Rot, mit Rückfrage).
- Zweiter Scan innerhalb `KIOSK_DOPPELSCAN_SEK` (Standard 120 s) → «Schon da»,
  kein Auschecken.

## Noch offen vor dem Cloud-Betrieb

- `COOKIE_SECURE=true` setzen (nur über HTTPS).
- uvicorn übernimmt die Client-IP aus `X-Forwarded-For` nur von `127.0.0.1`
  (`proxy_headers`). Läuft der Proxy auf einem anderen Rechner, muss
  `FORWARDED_ALLOW_IPS` gesetzt werden, sonst greift die Sperre pro Gerät für alle
  zusammen.
