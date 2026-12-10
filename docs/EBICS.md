# Bankanbindung mit EBICS – Kontoauszüge automatisch abgleichen

Stand: Dezember 2026 · Code: `app/services/bankkanal/`, `app/services/bankabgleich.py`,
`app/routers/bank.py`, `ebics-sidecar/` · Tests: `tests/test_bank.py`

Bodyline holt die Kontoauszüge (camt.053) direkt bei der Bank ab und gleicht die
Zahlungseingänge mit den offenen Rechnungen ab. Zahlungen mit QR-Referenz werden
automatisch verbucht, der Rest wird mit Vorschlägen zur Kontrolle angezeigt.
Bodyline kann über diese Anbindung **keine Zahlungen auslösen**, es liest nur.

## 1. Was ist EBICS?

EBICS (Electronic Banking Internet Communication Standard) ist der Standard, über den
Firmen-Software mit der Bank Dateien austauscht. Alle grossen Schweizer Banken bieten ihn an
(Raiffeisen, PostFinance, Kantonalbanken, UBS, ZKB …). Bodyline nutzt **EBICS 3.0** und holt
damit den Tagesendauszug **camt.053** (ISO 20022).

- Die Verbindung ist mit drei eigenen Schlüsseln gesichert (Signatur, Authentifikation,
  Verschlüsselung). Die öffentlichen Teile gehen an die Bank, die privaten bleiben bei uns.
- Die Bank prüft die Schlüssel anhand von zwei unterschriebenen Briefen (INI- und HIA-Brief).
- Seit November 2026 liefern die Schweizer Banken camt.053 in **Version 2019 (camt.053.001.08)**.
  Diese Version muss die Bank für den Vertrag **ausdrücklich freischalten**. Bodyline verlangt
  zuerst Version 08 und fällt auf Version 04 zurück, solange die Bank 08 noch ablehnt.

## 2. Voraussetzungen

1. **EBICS-Vertrag mit der Bank** (oft «EBICS-Anbindung» oder «Datenaustausch mit
   Finanzsoftware»; meist kostenpflichtig). Die Bank liefert:
   - **Host-ID** (z.B. `RAIFCH22`)
   - **EBICS-URL** (beginnt mit `https://`)
   - **Partner-ID** (Kunden-ID)
   - **User-ID** (Teilnehmer-ID)
2. Bei der Bank verlangen, dass für diesen Teilnehmer **camt.053.001.08 (BTF: EOP / CH /
   camt.053 / Version 08 / ZIP)** freigeschaltet ist. Nur lesender Zugriff genügt.
3. **Docker** auf dem Rechner bzw. Server, auf dem Bodyline läuft (für den EBICS-Dienst).
4. In `.env` ein **Schlüssel-Passwort** setzen (siehe Abschnitt 5).

## 3. Der EBICS-Dienst (Sidecar)

Die eigentliche EBICS-Technik steckt in einem kleinen Zusatzdienst im Ordner
`ebics-sidecar/`: PHP mit der Open-Source-Bibliothek `ebics-api/ebics-client-php` 3.0.3,
verpackt als Docker-Container. Er lauscht **nur auf 127.0.0.1:8077** (nicht aus dem Netz
erreichbar). Bodyline spricht ihn über `EBICS_SIDECAR_URL` an.

Einmalig bauen und starten:

```bash
cd ebics-sidecar
docker compose up -d --build        # lädt PHP und die Bibliothek, baut den Container
curl http://127.0.0.1:8077/health   # → {"ok": true, ...}
```

Der Container startet nach einem Neustart des Rechners automatisch (`restart: unless-stopped`).
Stoppen: `docker compose down` (Bodyline läuft ohne ihn weiter, nur der Abruf fehlt dann).

## 4. Einrichten in Bodyline (Schritt für Schritt)

Menü **Alle → Bankabgleich → EBICS einrichten** (`/bank/ebics`, Rolle Büro).
Oben zeigt die Seite, ob der Dienst läuft und ob das Passwort gesetzt ist.

1. **Bankdaten erfassen:** Bank, IBAN, Host-ID, URL, Partner-ID, User-ID. Speichern.
2. **INI und HIA senden:** erzeugt die drei Schlüssel im Dienst und sendet die öffentlichen
   Teile an die Bank. Danach sind die EBICS-Kennungen gesperrt.
3. **Briefe als PDF:** INI- und HIA-Brief ausdrucken, von einer zeichnungsberechtigten
   Person unterschreiben und der Bank senden (Post oder wie die Bank es verlangt).
   Die Bank vergleicht die Fingerabdrücke und schaltet frei (einige Tage bis Wochen).
4. **Bankschlüssel abholen (HPB):** erst nach der Bestätigung der Bank. Klappt das nicht,
   ist die Freischaltung noch nicht durch (Meldung im Protokoll). Danach: Status **Aktiv**.
5. **Testabruf:** holt die letzten 7 Tage. **Auftragsarten prüfen** zeigt, welche Formate
   die Bank freigeschaltet hat (camt.053 Version 08 sollte dabei sein).

Ab jetzt auf der Seite **Bankabgleich** (`/bank/`) mit **Abrufen** den Zeitraum holen
(Standard: letzte 30 Tage, `EBICS_ABRUF_TAGE`). Mit `EBICS_AUTO=1` holt Bodyline die
Auszüge selbst alle `EBICS_AUTO_STUNDEN` Stunden.

## 5. Schlüssel, Passwort und Sicherheit

- Die privaten Schlüssel liegen **verschlüsselt** als Datei im Dienst:
  `ebics-sidecar/keyrings/<connection_id>.json`. Sie liegen **nicht** in der Bodyline-Datenbank
  und **nie** im Git (`.gitignore`).
- Das Passwort dazu steht **nur** in der Umgebung bzw. `.env`: `EBICS_KEYRING_PASSWORD`
  (mindestens 8 Zeichen). Es wird nie in der Datenbank gespeichert und nie protokolliert.
- **Nach dem Einrichten das Passwort nicht mehr ändern** und den Ordner `keyrings/` nicht
  löschen – sonst müssen neue Schlüssel erzeugt und neue Briefe an die Bank gesendet werden.
- **Sichern:** `ebics-sidecar/keyrings/` und das Passwort gehören ins Backup (getrennt
  voneinander aufbewahren, z.B. Passwort im Passwort-Manager).
- Der Dienst ist nur lokal erreichbar (`127.0.0.1:8077`). Den Port nie öffentlich freigeben.
- Der Dienst hat keinen Zahlungs-Upload: Mit diesen Schlüsseln lassen sich über Bodyline
  keine Zahlungen auslösen. Für den Vertrag genügt reiner Abholzugriff.
- **Zurücksetzen** (unten auf der Einrichtungsseite) erzeugt beim nächsten INI/HIA neue
  Schlüssel; die alte Datei im Ordner `keyrings/` kann danach gelöscht werden.

## 6. Wo landen die Daten?

Alles in `finanzen.db` (Schema `finanzen`):

| Tabelle | Inhalt |
|---|---|
| `bank_ebics_verbindungen` | Bankparameter, Status (neu, INI gesendet, HIA gesendet, aktiv, Fehler), letzter Abruf |
| `bank_bewegungen` | jede Buchung genau einmal (Dedup-Schlüssel), Status offen/zugeordnet/ignoriert/Ausgabe, Rechnung und Zahlung |
| `bank_protokoll` | jeder Schritt mit der Bank und jede Zuordnung (ohne Geheimnisse) |

Beim Abgleich:

- **Automatisch:** Eingang mit QR-Referenz bzw. SCOR (`RF…`), die genau zur Referenz einer
  offenen Rechnung passt → Zahlung mit Zahlungsart «QR-Rechnung», Datum = Buchungsdatum,
  Rechnung wird «bezahlt» oder «teilbezahlt» (dieselbe Regel wie beim Bank-Import und der
  manuellen Zahlung).
- **Vorschläge:** übrige Eingänge nach Betrag, Name, Kundennummer und Rechnungsnummer.
  Ein Klick ordnet zu (Zahlungsart «Bank»), oder Rechnung aus der Liste wählen.
- **Ignorieren**, **Wieder öffnen** und **Rückgängig** (löscht die erzeugte Zahlung; die
  Bewegung wird danach nicht mehr automatisch zugeordnet).
- **Ausgänge** (Belastungen) erscheinen als «Ausgabe» und werden nie Rechnungen zugeordnet.
- Derselbe Auszug (oder ein überlappender Zeitraum) kann beliebig oft geholt werden: bereits
  vorhandene Bewegungen werden erkannt (Bankreferenz `AcctSvcrRef`, sonst Datum/Betrag/Referenz).
- Die **Buchhaltung** bucht die Zahlungen beim nächsten Abgleich selbst (Bank/QR: 1020 an 1100);
  gelöschte Zahlungen storniert sie.

## 7. Ohne EBICS: Datei hochladen

Auf `/bank/` lässt sich jederzeit eine Datei aus dem E-Banking hochladen – auch wenn der
Dienst nicht läuft:

- camt.053 oder camt.054 als **XML** oder **ZIP** (Version 04 oder 08),
- **CSV/Excel** (Gutschriften; Spalten Datum, Betrag, Referenz/Mitteilung, Auftraggeber).

Der bisherige Weg **Rechnungen → Bankimport** (`/invoices/bank-import`, CSV/Excel) funktioniert
unverändert weiter, legt aber keine Bankbewegungen an.

## 8. Fehlerbehebung

| Meldung | Ursache und Lösung |
|---|---|
| «Der EBICS-Dienst (Sidecar) läuft nicht» | `cd ebics-sidecar && docker compose up -d --build`; prüfen mit `curl http://127.0.0.1:8077/health`. Läuft er auf einem anderen Port/Rechner: `EBICS_SIDECAR_URL` anpassen. |
| «EBICS_KEYRING_PASSWORD fehlt» | In `.env` setzen (mind. 8 Zeichen), Bodyline neu starten. |
| «Keyring-Passwort falsch» / Schlüssel lassen sich nicht öffnen | Passwort wurde geändert. Altes Passwort wieder setzen – sonst zurücksetzen und neu einrichten. |
| HPB: EBICS-Code 091002 (`EBICS_INVALID_USER_OR_USER_STATE`) | Die Bank hat noch nicht freigeschaltet (Briefe angekommen?). Später erneut versuchen oder bei der Bank nachfragen. |
| Abruf: «Version 04 verwendet (Version 08 abgelehnt)» | camt.053.001.08 ist nicht freigeschaltet. Bei der Bank verlangen (BTF EOP/CH/camt.053/08/ZIP). Bis dahin läuft Version 04. |
| Abruf: EBICS-Code 091005 bei beiden Versionen | Die Auftragsart camt.053 ist für den Teilnehmer gar nicht freigeschaltet → Bank. «Auftragsarten prüfen» zeigt die Liste. |
| «Keine neuen Auszüge im Zeitraum» (EBICS 090005) | Kein Fehler. Tagesendauszüge erscheinen erst nach Bankschluss; manche Banken liefern einen Auszug nur einmal. |
| Zahlung wurde nicht automatisch zugeordnet | Keine oder eine fremde Referenz, Rechnung schon bezahlt (Hinweis «evtl. doppelt bezahlt») oder Bewegung nach «Rückgängig» gesperrt → Vorschlag nutzen oder von Hand zuordnen. |
| «Sammelbuchung ohne Einzelheiten» | Die Bank bucht QR-Zahlungen als Sammelbuchung und liefert die Einzelzahlungen per camt.054. Bei der Bank Einzelbuchung oder Details im camt.053 verlangen, oder camt.054 hochladen. |

Technische Details zur Architektur («Bankkanal») und zu den ISO-20022-Versionen:
erp-techprax `docs/BANKANBINDUNG-PLAN.md`, aus dem diese Anbindung portiert ist.
