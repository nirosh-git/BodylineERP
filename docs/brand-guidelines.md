# Bodyline – Markenrichtlinien (Studio-App)

Grundlage für die Oberfläche der Bodyline-App (Empfang, Büro, Check-in-Terminal).
Erarbeitet mit den Skills *ui-ux-pro-max*, *design-system* und *brand*.

## Idee

**„Energie, nicht Verwaltung.“** Bodyline ist ein Fitnessstudio – die Software
soll sich anfühlen wie das Studio selbst: kraftvoll, schnell, aufgeräumt.
Keine Register-Seitenleiste, keine grauen Formularwüsten. Stattdessen:

- **Befehlspalette** (Ctrl K / `/`) als schnellster Weg zu allem
- **Dock** am unteren Rand für die sechs Kernbereiche
- **Bento-Kacheln** für Übersichten, grosse Zahlen in Condensed-Schrift
- **Dunkles Grafit** als Bühne, **Ignite-Orange** als Energie-Akzent

## Farben

| Rolle | Token | Dunkel (Standard) | Hell |
|---|---|---|---|
| Hintergrund | `--bg` | `#0B0D10` | `#F4F5F7` |
| Fläche (Karten) | `--surface-1` | `#14171C` | `#FFFFFF` |
| Fläche erhöht | `--surface-2` | `#1C2027` | `#F0F2F5` |
| Linie | `--border` | `#262B33` | `#E2E5EA` |
| Text | `--text` | `#F3F5F8` | `#111418` |
| Text gedämpft | `--text-muted` | `#9AA3B2` | `#5B6472` |
| **Primär (Ignite)** | `--primary` | `#FF6B1A` | `#EA580C` |
| Auf Primär | `--on-primary` | `#0B0D10` | `#FFFFFF` |
| Erfolg (Pulse) | `--success` | `#2DD47A` | `#16A34A` |
| Gefahr | `--danger` | `#FF4D5E` | `#DC2626` |
| Warnung | `--warning` | `#FFB020` | `#D97706` |
| Info | `--info` | `#4DA3FF` | `#2563EB` |

Regeln: Orange nur für die wichtigste Aktion pro Bereich und für aktive
Zustände. Grün/Rot transportieren Status immer zusätzlich mit Icon und Text
(nie nur über Farbe). Kontrast Text ≥ 4.5:1.

## Schrift

- **Barlow Condensed** (600/700) – Titel, Zahlen, Labels in Grossbuchstaben
- **Barlow** (400/500/600) – Fliesstext, Formulare, Tabellen
- Basisgrösse 16 px, Zeilenhöhe 1.5; Zahlen mit `tabular-nums`
- Bezug über Bunny Fonts (DSGVO-freundlicher Google-Fonts-Ersatz)

## Logo

Bildmarke: ein abgerundetes Quadrat in Ignite-Orange mit einem stilisierten
„B“, dessen Bauch als Puls-/Herzschlaglinie ausläuft. Wortmarke **BODYLINE**
in Barlow Condensed 700, gesperrt (+0.08em). Datei: `app/static/img/logo.svg`.

## Icons

Eigenes SVG-Icon-Set (`templates/_icons.html`), 24 × 24, Linienstärke 2,
runde Enden, `currentColor`. **Keine Emojis als Icons.** Icons neben Text oder
mit `aria-label`.

## Bewegung

150–250 ms, `cubic-bezier(.2,.8,.2,1)`; Ausblenden schneller als Einblenden.
`prefers-reduced-motion` schaltet Animationen ab. Check-in-Ergebnis als
vollflächiger Farbblitz (grün/rot) – die einzige „laute“ Animation.

## Tonalität (Texte in der App)

Schweizer Hochdeutsch (ss statt ß), du-neutral/Sie im Kundenkontakt:

- **Kurz und aktiv:** „Mitglied erfassen“ statt „Neues Mitglied anlegen“
- **Freundlich am Terminal:** „Willkommen, Anna!“ / „Bitte kurz zum Empfang.“
- **Klare Fehler:** was passiert ist + was zu tun ist („Kein gültiges Abo. Bitte beim Empfang melden.“)
- **Zahlen im Schweizer Format:** CHF 1'234.50, 10.12.2026, 18:30
