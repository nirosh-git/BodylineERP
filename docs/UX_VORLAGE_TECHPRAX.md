# UX-Vorlage: TechPrax ERP im Stil von Bodyline ERP umbauen

Du bist ein erfahrener Frontend-Entwickler und arbeitest im Projekt **TechPrax ERP**
(`C:\Projekte\erp-techprax`). Setze für TechPrax dieselbe Bedienung und dasselbe
Erscheinungsbild um wie in **Bodyline ERP** (`C:\Projekte\BodylineERP`): keine
Seitenleiste, Topbar mit Befehlspalette, Dock unten, Launcher «Alle Bereiche»,
Startseite «Heute» mit Bento-Kacheln, ruhiges dunkles Theme mit einem einzigen
kräftigen Akzent.

Bodyline ist die **Referenz**. Lies diese Dateien zuerst vollständig (nur lesen, dort
nichts ändern):

| Datei | Wofür |
|---|---|
| `C:\Projekte\BodylineERP\app\static\css\bodyline.css` | Tokens, Themes, alle Komponenten, Bootstrap-Umleitung |
| `C:\Projekte\BodylineERP\app\templates\base.html` | Topbar, Dock, Launcher, Befehlspalette, Skip-Link, Toast-Container |
| `C:\Projekte\BodylineERP\app\templates\dashboard.html` | Startseite «Heute» (Bento, Hero, Stat-Kacheln, Feed) |
| `C:\Projekte\BodylineERP\app\templates\_ui.html` | Makros `icon`, `avatar`, `page_head`, `stat`, `empty`, `invoice_status`, `chf` |
| `C:\Projekte\BodylineERP\app\templates\_icons.html` | SVG-Sprite (24×24, Linie 2, runde Enden) |
| `C:\Projekte\BodylineERP\app\static\js\bodyline.js` | Theme-Umschalter, `blToast`, Befehlspalette mit Live-Suche, klickbare Tabellenzeilen |
| `C:\Projekte\BodylineERP\app\static\js\app.js` | Submit-Handler mit Doppelklick-Schutz (siehe Abschnitt 4.9) |
| `C:\Projekte\BodylineERP\app\templates_config.py` | Filter `chf`, `datum_lang`, `monat` |
| `C:\Projekte\BodylineERP\app\templates\members\list.html` | Liste mit Toolbar, Suche, klickbaren Zeilen, Leerzuständen |
| `C:\Projekte\BodylineERP\app\templates\members\form.html`, `...\members\detail.html` | Formular- und Detailseite |
| `C:\Projekte\BodylineERP\app\templates\login.html` | Anmeldeseite (geteiltes Layout) |
| `C:\Projekte\BodylineERP\docs\design-system.md`, `...\docs\brand-guidelines.md` | Regeln in Textform |

Lies in TechPrax zuerst `CLAUDE.md` und `docs/PROJEKT-WISSEN.md` und danach
`docs/UI-REDESIGN.md` (älteres Redesign-Konzept, das hier teilweise abgelöst wird).

---

## 1. Spielregeln für diesen Umbau (gehen vor)

- **Neuer Branch**: `git fetch && git pull` auf `main`, dann `git switch -c claude/ux-bodyline`.
- **Abweichend von der Dauer-Freigabe in `CLAUDE.md`: nicht committen, nicht pushen, keinen PR
  erstellen und nichts mergen, bevor der Nutzer es ausdrücklich sagt.** Ein Merge auf `main`
  deployt automatisch auf die Produktion (`.github/workflows/deploy.yml`).
- **Alle bestehenden Funktionen bleiben erhalten**: Routen, Endpoints, Formularfelder (`name=`),
  `action`/`method`, IDs und Klassen, die JS nutzt, Jinja-Logik, Kontextvariablen,
  Berechtigungen (`current_user.darf(...)`), Lizenz-Features (`config.LIZENZ_FEATURES`),
  Branchen-Schalter (`branche_*`, `branche_module_aus`, `L(...)`), Werkstatt-Modus,
  Einfach-Modus, Nur-Export-Modus, Treuhand-SSO, Stempeluhr, Farbschema-Wahl, PWA.
- **Daten und Datenbank nicht anfassen**: keine Modelle, keine Migrationen, keine Skripte gegen
  Datenbanken, keine Buchungen. Nur Templates, CSS, JS und reine Darstellungs-Helfer
  (Jinja-Filter/-Globals, Fehlerseiten-Handler).
- Keine Geheimnisse lesen oder ausgeben (`.env`, `instance_config.py`, Keyrings).
- Keine neuen Python-Pakete, kein Build-Schritt. Bootstrap 5.3 und Bootstrap Icons bleiben.
- **Nach jedem Schritt im Browser prüfen** (lokal gestartet mit Test-Datenbank, nie gegen
  Produktion): Dunkel **und** Hell, Breite 375 px, 768 px und 1440 px, nur Tastatur.
  Danach `pytest` laufen lassen. Erst weiter, wenn beides sauber ist.
- Sprache: Schweizer Hochdeutsch, **immer «ss», nie Eszett**.

---

## 2. Ziel und Prinzipien

1. **Keine linke Seitenleiste.** Die 60+ Menüpunkte verschwinden aus dem Dauerblick.
   Navigation läuft über: Dock (die 4–5 häufigsten Ziele), Launcher «Alle Bereiche» (alles,
   gruppiert) und Befehlspalette (Ctrl K oder «/»).
2. **Topbar** (64 px, sticky, Glas-Effekt): Marke links, Such-/Befehlsfeld mittig, rechts
   Live-Element (bei TechPrax: Stempeluhr), Knopf «Neu» als Dropdown, Hell/Dunkel,
   Benutzermenü (Avatar mit Initialen).
3. **Startseite «Heute»**: persönliche Begrüssung mit Datum lang, die wichtigsten Zahlen als
   grosse Stat-Kacheln, darunter Listen mit dem, was heute zu tun ist. Jede Kachel ist ein Link.
4. **Ruhiges dunkles Theme als Standard**, helles Theme gleichwertig. Grafit-Flächen, ein
   einziger energischer Akzent (TechPrax: Gecko-Tangerine). Farben nur über Tokens.
5. **Typografie**: Barlow Condensed (Titel, Zahlen, Labels in Grossbuchstaben), Barlow
   (Fliesstext, Formulare, Tabellen), Zahlen mit `tabular-nums`.
6. **Weniger Rahmen, mehr Hierarchie**: Seitenkopf mit Eyebrow + Titel + Aktionen,
   Tabellen ohne Zebra, Kopfzeilen klein in Grossbuchstaben.
7. **Barrierefrei**: sichtbarer Fokus, 44 px Klickflächen, AA-Kontrast, reduzierte Bewegung.

---

## 3. Design-Tokens

Lege `static/css/techprax.css` an und lade sie in `base.html` **als letzte** CSS-Datei
(nach `design-system.css`, `farbschema.css`, `palette.css`, `motion.css` usw.). Übernimm
Aufbau und Namen aus `bodyline.css`: 1) Primitive, 2) Semantik dunkel/hell,
3) Bootstrap-Umleitung, 4) Komponenten. Kopiere den Abschnitt «Bootstrap auf die Semantik
umleiten» und alle Komponenten-Abschnitte aus `bodyline.css` und ersetze dabei jede
fest codierte Ignite-Farbe (`255, 107, 26` bzw. `234, 88, 12`) durch die Markenwerte unten.

**Markenfarbe TechPrax** (gefunden in `static/css/farbschema.css`, Palette «Gecko (TechPrax)»):
Tangerine `#F47B20`, Sun `#FBB42D`, Lilac `#B7A5D6`, Ink `#1E1418`, Rust `#B4460C`.

```css
/* ---------- 1. Primitive ------------------------------------------------- */
:root {
  --ink-975: #08090B; --ink-950: #0B0D10; --ink-900: #111418; --ink-875: #14171C;
  --ink-850: #181C22; --ink-800: #1C2027; --ink-750: #222731; --ink-700: #262B33;
  --ink-600: #343B46; --ink-500: #4B5563; --ink-400: #7C8696; --ink-350: #9AA3B2;
  --ink-300: #B6BFCC; --ink-200: #D9DEE6; --ink-150: #E2E5EA; --ink-100: #F0F2F5;
  --ink-75:  #F4F5F7; --ink-50:  #F3F5F8;
  /* TechPrax-Akzent (ersetzt --ignite-*) */
  --brand-300: #FBB06B; --brand-400: #F8913F; --brand-500: #F47B20;
  --brand-600: #DD6A12; --brand-700: #B4460C; --brand-800: #9A3B0A;
  --sun-500: #FBB42D; --lilac-500: #B7A5D6; --lilac-700: #6E5C93;
  --pulse-400: #5EE59A; --pulse-500: #2DD47A; --pulse-600: #16A34A;
  --alert-400: #FF7A86; --alert-500: #FF4D5E; --alert-600: #DC2626;
  --amber-500: #FFB020; --amber-600: #D97706;
  --sky-500: #4DA3FF;   --sky-600: #2563EB;
  --font-display: "Barlow Condensed", "Arial Narrow", system-ui, sans-serif;
  --font-body: "Barlow", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  --font-mono: ui-monospace, "Cascadia Mono", "SFMono-Regular", Consolas, monospace;
  --radius-xs: 6px; --radius-sm: 10px; --radius-md: 14px; --radius-lg: 20px;
  --radius-xl: 28px; --radius-pill: 999px;
  --space-1: 4px;  --space-2: 8px;  --space-3: 12px; --space-4: 16px;
  --space-5: 24px; --space-6: 32px; --space-7: 48px; --space-8: 64px;
  --ease-out: cubic-bezier(.2, .8, .2, 1);
  --dur-fast: 150ms; --dur-base: 220ms; --dur-slow: 380ms;
  --topbar-h: 64px; --dock-h: 76px;
}

/* ---------- 2. Semantik: dunkel (Standard) ------------------------------ */
:root, [data-theme="dark"] {
  color-scheme: dark;
  --bg: var(--ink-950);
  --bg-glow-1: rgba(244, 123, 32, .10);
  --bg-glow-2: rgba(183, 165, 214, .06);
  --surface-1: var(--ink-875); --surface-2: var(--ink-800); --surface-3: var(--ink-750);
  --surface-glass: rgba(20, 23, 28, .72); --border: var(--ink-700); --border-strong: var(--ink-600);
  --text: var(--ink-50); --text-muted: var(--ink-350); --text-subtle: var(--ink-400);

  --primary: var(--brand-500);  /* #F47B20 */  --primary-hover: var(--brand-400);
  --primary-press: var(--brand-600); --primary-soft: rgba(244, 123, 32, .14);
  --on-primary: var(--ink-950); /* 7.1:1 auf #F47B20 */

  --success: var(--pulse-500); --success-soft: rgba(45, 212, 122, .14);
  --danger: var(--alert-500);  --danger-soft: rgba(255, 77, 94, .14);
  --warning: var(--amber-500); --warning-soft: rgba(255, 176, 32, .14);
  --info: var(--sky-500);      --info-soft: rgba(77, 163, 255, .14);
  --accent-2: var(--lilac-500);

  --ring: 0 0 0 3px rgba(244, 123, 32, .45);
  --shadow-sm: 0 1px 2px rgba(0, 0, 0, .4); --shadow-md: 0 8px 24px rgba(0, 0, 0, .35);
  --shadow-lg: 0 24px 64px rgba(0, 0, 0, .55);
  --shadow-glow: 0 0 0 1px rgba(244, 123, 32, .35), 0 8px 28px rgba(244, 123, 32, .25);
}

/* ---------- 2b. Semantik: hell ------------------------------------------- */
[data-theme="light"] {
  color-scheme: light;
  --bg: var(--ink-75);
  --bg-glow-1: rgba(180, 70, 12, .07);
  --bg-glow-2: rgba(110, 92, 147, .05);
  --surface-1: #FFFFFF; --surface-2: var(--ink-100); --surface-3: var(--ink-150);
  --surface-glass: rgba(255, 255, 255, .78); --border: var(--ink-150); --border-strong: var(--ink-200);
  --text: var(--ink-900); --text-muted: #5B6472;
  --text-subtle: #5F6876;               /* Bodyline hat #6B7482 = nur 4.3:1, hier 5.2:1 */

  /* Dunkler Akzent, damit weisse Schrift auf Knöpfen AA erfüllt.
     Bodyline: Weiss auf #EA580C = nur 3.6:1. Hier: Weiss auf #B4460C = 5.5:1. */
  --primary: var(--brand-700);  /* #B4460C */  --primary-hover: var(--brand-800);
  --primary-press: var(--brand-800); --primary-soft: rgba(180, 70, 12, .10);
  --on-primary: #FFFFFF;

  --success: var(--pulse-600); --success-soft: rgba(22, 163, 74, .10);
  --danger: var(--alert-600);  --danger-soft: rgba(220, 38, 38, .09);
  --warning: var(--amber-600); --warning-soft: rgba(217, 119, 6, .10);
  --info: var(--sky-600);      --info-soft: rgba(37, 99, 235, .09);
  --accent-2: var(--lilac-700);

  --ring: 0 0 0 3px rgba(180, 70, 12, .35);
  --shadow-sm: 0 1px 2px rgba(17, 20, 24, .06); --shadow-md: 0 8px 24px rgba(17, 20, 24, .08);
  --shadow-lg: 0 24px 64px rgba(17, 20, 24, .16);
  --shadow-glow: 0 0 0 1px rgba(180, 70, 12, .30), 0 8px 24px rgba(180, 70, 12, .18);
}
```

In der Bootstrap-Umleitung (aus `bodyline.css` kopiert) gelten für TechPrax:
dunkel `--bs-primary-rgb: 244, 123, 32;` und `--bs-link-color-rgb: 244, 123, 32;`,
hell (`[data-theme="light"]`) `--bs-primary-rgb: 180, 70, 12;` und
`--bs-link-color-rgb: 180, 70, 12;`. Ebenso `--bs-primary-border-subtle`,
`--bs-focus-ring-color` und `.btn-outline-primary` auf `rgba(244, 123, 32, …)` umstellen.

### 3.1 Brücke zu den bestehenden `--tp-*`-Tokens

TechPrax hat bereits `--tp-*`-Tokens (`static/css/design-system.css`) und darauf aufbauende
CSS-Dateien und Inline-Styles in rund 250 Templates. Damit alles sofort den neuen Look
bekommt, setze in `techprax.css` eine Brücke, die die alten Namen auf die neuen umleitet:

```css
html[data-theme], html[data-theme][data-palette] {
  --tp-bg: var(--surface-1);        --tp-bg-subtle: var(--bg);
  --tp-bg-muted: var(--surface-2);  --tp-bg-strong: var(--surface-3);
  --tp-border: var(--border);       --tp-border-strong: var(--border-strong);
  --tp-text: var(--text);           --tp-text-muted: var(--text-muted);
  --tp-text-subtle: var(--text-subtle);
  --tp-primary: var(--primary);     --tp-primary-hover: var(--primary-hover);
  --tp-primary-subtle: var(--primary-soft); --tp-primary-text: var(--primary);
  --tp-success: var(--success);     --tp-danger: var(--danger);
  --tp-warning: var(--warning);     --tp-info: var(--info);
  --tp-font-sans: var(--font-body); --tp-font-display: var(--font-display);
}
```

Der Selektor `html[data-theme][data-palette]` ist nötig, weil `farbschema.css` mit
`html[data-palette="…"]` spezifischer ist als `:root`.

### 3.2 Farbschemata (Mandanten/Benutzer) erhalten

Die Farbschema-Wahl (`gecko`, `kiwi`, `peach`, `berry`, `klassik`; Standard je Mandant über
`Einstellung FARBSCHEMA`, Fallback `kiwi`; Benutzerwahl in `localStorage 'tp-palette'`)
bleibt funktional bestehen. Neu gilt: **Ein Farbschema setzt nur noch den Akzent**
(`--primary`, `--primary-hover`, `--primary-press`, `--primary-soft`, `--on-primary`,
`--ring`, `--shadow-glow`, `--bs-primary-rgb`, `--bs-link-color-rgb`), je für dunkel und hell,
nie Flächen, Rahmen oder Text. Lege dafür in `techprax.css` je Palette zwei Blöcke an
(`html[data-palette="kiwi"][data-theme="dark"]` / `…[data-theme="light"]`) und prüfe jeden
Wert: `--on-primary` auf `--primary` mindestens 4.5:1, `--primary` als Linktext auf
`--bg` mindestens 4.5:1. Im hellen Theme braucht praktisch jede Palette einen dunkleren Ton
(wie Rust bei Gecko). `gecko` ist die Markenpalette und entspricht den Werten oben.

`static/css/gecko.css` (Tintenrand, harter Versatzschatten, Pillen-Knöpfe, Farbband) passt
nicht zum ruhigen Bodyline-Stil. **Frage den Nutzer**, bevor du sie entfernst oder
abschaltest. Vorschlag: nicht mehr laden, Datei behalten.

Die Branchen-Farben (`theme.primary` aus `branchen/profile.py`, im Inline-`<style>` von
`base.html`) werden heute schon von `design-system.css` überschrieben. Nicht entfernen,
nur dokumentieren und den Nutzer fragen.

### 3.3 Schriften und Theme-Start

- In `base.html` laden wie Bodyline:
  `<link rel="preconnect" href="https://fonts.bunny.net">` und
  `<link rel="stylesheet" href="https://fonts.bunny.net/css?family=barlow:400,500,600,700|barlow-condensed:500,600,700&display=swap">`.
  TechPrax lädt Schriften sonst über `cdn.jsdelivr.net/npm/@fontsource/...`; das geht
  ebenso (`@fontsource/barlow`, `@fontsource/barlow-condensed`). Wähle eine Quelle.
- Inter (`@import` in `design-system.css`, `@fontsource/inter` in `base.html`) und
  Space Grotesk danach nicht mehr laden.
- Theme vor dem ersten Zeichnen setzen (bestehendes Skript im `<head>` behalten,
  Schlüssel `tp-theme` bleibt): **Standard dunkel**, gespeicherte Wahl hat Vorrang.
  `<html lang="de-CH" data-theme="dark">` und `<meta name="color-scheme" content="dark light">`.
- `<meta name="theme-color">` auf `#0B0D10` (dunkel) bzw. `#F4F5F7` (hell) anpassen.

---

## 4. Layout und Komponenten

Jede Komponente: was sie tut, woher du sie kopierst. Klassen-Präfix in TechPrax: `tp-`
statt `bl-` (z. B. `.tp-topbar`, `.tp-dock`, `.tp-tile`). **Achtung:** Prüfe vor dem
Umbenennen, ob ein `tp-`-Name schon belegt ist (`tp-palette-*`, `tp-toast`,
`tp-theme-toggle`, `lp-*` gibt es bereits) und verwende vorhandene Namen weiter.

### 4.1 Topbar
Quelle: `base.html` Abschnitt «Topbar», CSS `.bl-topbar`, `.bl-brand`, `.bl-cmd-trigger`,
`.bl-top-actions`, `.bl-icon-btn`, `.bl-avatar-btn`.
- Links: Gecko-Logo `static/img/gecko-logo-128.webp` (34 px) + Wortmarke «TechPrax ERP»
  in Barlow Condensed (bei Mandanten `config.FIRMA_NAME` beachten, wie heute im Titel).
  Link-Ziel wie heute: Werkstatt-Start, Launchpad oder Dashboard je nach Benutzer.
- Mitte: Knopf mit `data-action="open-palette"` (bestehende Palette `tp-palette.js`),
  Text «Suchen oder Aktion …», `<kbd>Ctrl K</kbd>`, `aria-label`.
- Rechts: Stempeluhr-Dropdown (`#stempelKurz`, unverändert übernehmen), Knopf «Neu» als
  Dropdown (Annahme, Rechnung, Offerte, Kunde, Lead – je mit den heutigen Bedingungen),
  Kasse-Knopf (wenn `darf('pos')`), Hell/Dunkel (`.tp-theme-toggle`), Benutzermenü.
- Benutzermenü (Dropdown, Avatar mit Initialen): Name + Rolle, 2FA, Passwort, Persönliche
  Einstellungen, Farbschema-Auswahl (die bisherigen `.tp-palette-pick`-Einträge),
  Einfach-Modus ein/aus (POST-Formular mit `csrf_token`, wie im heutigen Sidebar-Fuss),
  Abmelden (**POST-Formular mit CSRF**, nicht als Link).

### 4.2 Dock (Hauptnavigation unten)
Quelle: Makro `dock_item` in `base.html`, CSS `.bl-dock`, `.bl-dock-item`, `.bl-dock-sep`.
- Schwebend unten mittig, aktiver Eintrag mit `--primary` und `aria-current="page"`.
- Letzter Eintrag «Alle» öffnet den Launcher (`data-bs-toggle="modal"`), ist aktiv, wenn
  die aktuelle Seite in keinem Dock-Eintrag liegt.
- Mobile (< 768 px): volle Breite, Einträge mit Klasse `optional` ausblenden.
- `.tp-main` braucht unten `calc(var(--dock-h) + 48px)` Abstand.

### 4.3 Launcher «Alle Bereiche»
Quelle: Makro `app_tile` und Modal `#launcher` in `base.html`, CSS `.bl-launcher*`, `.bl-app-tile`.
- Modal mit Gruppen-Überschriften und Kacheln (Icon in getöntem Quadrat, Titel, Unterzeile).
- Tönung je Gruppe über `.is-success/.is-info/.is-warning/.is-danger/.is-violet`.
  TechPrax hat dafür schon `KATEGORIE_FARBE` in `utils/navigation.py`.
- Zähler wie «3 offen» in der Unterzeile (Bodyline: Portal-Anfragen). TechPrax hat dafür
  `launchpad.api_kpi` (JSON) – per `fetch` nachladen, ohne Daten keine Anzeige.

### 4.4 Befehlspalette
Quelle: Modal `#cmdk` + `<script id="cmdk-data">` in `base.html`, Teil «Befehlspalette» in
`bodyline.js`, CSS `.bl-cmdk*`.
- TechPrax hat bereits `static/js/tp-palette.js` mit Live-Suche über `/api/quick-search`.
  **Nicht ersetzen, sondern angleichen**: Optik wie `.bl-cmdk`, zusätzlich «/» als
  Tastenkürzel (nur wenn kein Eingabefeld fokussiert ist), Fusszeile mit Tastenhinweisen,
  Rollen `combobox`/`listbox`/`option` und `aria-selected`, Leerzustand «Nichts gefunden
  für …». Gruppen: Aktionen, Seiten, dann Treffer (Kunden, Aufträge, Rechnungen …).
- Die Seitenliste der Palette und der Launcher sollen aus **einer** Quelle kommen
  (siehe 5.3), nicht dreimal von Hand gepflegt werden.

### 4.5 Seitenkopf, Breadcrumb, Hauptbereich
Quelle: `_ui.html` Makro `page_head`, CSS `.bl-main`, `.bl-crumbs`, `.bl-page-head`,
`.bl-eyebrow`, `.bl-title`, `.bl-subtitle`, `.bl-page-actions`.
- Lege `templates/partials/_ui.html` an (Makros `icon`, `page_head`, `stat`, `empty`,
  `status`, `avatar`). Der bisherige `{% block page_title %}` bleibt als Fallback: wenn eine
  Seite noch keinen `page_head` hat, zeigt `base.html` den alten Titel als `h1.tp-title`.
- Breadcrumb mit «Heute» als Wurzel, aktuelle Seite `active`.
- Skip-Link «Zum Inhalt springen» als erstes Element im `<body>` (`.bl-skip`),
  `<main id="main" tabindex="-1">`.

### 4.6 Kacheln und Zahlen
Quelle: `.bl-bento`, `.bl-tile`, `.bl-tile.is-hero`, `.bl-tile-head`, `.bl-tile-title`,
`.bl-tile-icon`, `.bl-stat-value`, `.bl-stat-label`, `.bl-trend`, `.span-3` … `.span-12`,
`.row-2`; Makro `stat`. Bento = 12er-Raster, ganze Kachel als `<a class="tp-tile">`.

### 4.7 Icons
Bodyline nutzt einen SVG-Sprite (`_icons.html`) über das Makro `ui.icon('name')`.
TechPrax verwendet Bootstrap Icons (`bi-*`) in allen Templates. **Behalte Bootstrap Icons**
und baue das Makro `icon(name, cls, label)` so, dass es `<i class="bi bi-{{ name }} …">`
mit `aria-hidden="true"` ausgibt (mit `label`: `role="img"` + `aria-label`). Grösse und
Abstand wie `.bl-icon` (1.25em). Keine Emojis als Icons.

### 4.8 Tabellen, Listen, Formulare, Knöpfe, Status
Quelle CSS-Abschnitte «Tabellen», «Formulare», «Buttons», «Badges / Chips»,
«Leere Zustände / Suche», Beispiel `members\list.html` und `members\form.html`.
- Tabellen: transparent, Kopfzeile klein, Grossbuchstaben, `letter-spacing: .14em`,
  Zeile ganz klickbar über `<tr data-href="…">` (Handler am Ende von `bodyline.js`;
  Links/Knöpfe in der Zeile haben Vorrang). TechPrax-Erweiterungen in `tp-tabellen.js`
  (Sortieren usw.) bleiben.
- Toolbar über Listen: `.bl-toolbar` mit `.bl-search` (Pillen-Suchfeld mit Icon) und Filtern.
- Formulare: Label über dem Feld, `min-height: 44px`, Fokus = `--ring`, Gruppen mit
  `fieldset/legend`.
- Knöpfe: `.btn` 44 px hoch, `.btn-sm` 36 px, `.btn-ghost` für Nebenaktionen,
  eine Primäraktion pro Bereich.
- Status: `.bl-status` / `.badge` mit `-soft`-Hintergrund (Text + Farbe, nie nur Farbe).
  Makro nach dem Muster `invoice_status` für Rechnungs-, Auftrags- und Offertenstatus.
- Leerzustand: Makro `empty` (grosses getöntes Icon, Titel, Text, optional Aktion).
  Das bestehende `partials/_leer.html` darauf umstellen, Signatur beibehalten.

### 4.9 Rückmeldungen: Toasts, Bestätigungen, Absenden
- Toasts: `tpToast()` und Flash→Toast (`tp-ui.js`, `[data-flash-messages]`) behalten, nur
  optisch an `.bl-toast` angleichen (`--surface-2`, linker Farbrand nach Ton, oben rechts
  unter der Topbar, `aria-live="polite"`).
- **Nach jedem erfolgreichen Speichern mit Redirect einen Erfolgs-Toast zeigen**
  (`flash('… gespeichert.', 'success')` vor dem `redirect`). Prüfe die Routen, deren
  Templates du umbaust, und ergänze fehlende Meldungen (nur `flash`-Zeilen, keine Logik).
- Bestätigungen: `tpConfirm` / `data-tp-confirm` aus `tp-dialog.js` bleiben (Modal im
  neuen Stil).
- **Falle, die Bodyline schon hatte** (`app.js`, inzwischen korrigiert): Ein globaler
  Submit-Handler darf eine abgebrochene Bestätigung nicht übergehen und muss den alten
  Button-Inhalt speichern, bevor er den Spinner einsetzt. Wenn du einen
  Doppelklick-Schutz für Formulare baust: `if (e.defaultPrevented) return;`, ohne Capture
  registrieren (damit `tp-dialog.js` zuerst läuft), `btn.dataset.originalHtml = btn.innerHTML`
  vor dem Ersetzen, Wiederherstellen nach Zeitablauf **und** bei `pageshow`
  (Zurück-Taste). Formulare mit `target="_blank"`, Datei-Downloads und `data-ki`
  (eigener Handler) ausnehmen.

### 4.10 Fehlerseiten
Bodyline zeigt bei 404/500 rohes JSON – das soll TechPrax besser machen. Lege
`templates/fehler/404.html`, `403.html` und `500.html` im neuen Stil an (Makro `empty`,
Knopf «Zur Startseite», Suche öffnen) und registriere `@app.errorhandler(404/403/500)`
in `app.py` neben den bestehenden Handlern (CSRF, 413, 429). Für `/api/`-Pfade weiterhin
JSON liefern. Die 500-Seite darf nicht von Datenbankzugriffen in `base.html` abhängen
(eigenes, schlankes Template ohne Navigation).

### 4.11 Anmeldung, Bewegung, Druck
- Anmeldung wie `login.html` (`.bl-auth`): links Markenfläche (Gecko-Logo, Tangerine-Verlauf),
  rechts Formular. Felder, 2FA und Ratenbegrenzung unverändert.
- `.bl-stagger`, `bl-rise/bl-enter`, «Bewegung reduzieren» und «Druck» (Topbar, Dock,
  Toasts, Knöpfe ausblenden) übernehmen; `static/css/motion.css` auf Doppelungen prüfen.

---

## 5. Anpassung an TechPrax

### 5.1 Stack (so vorgefunden)
- **Flask** (App-Factory `create_app`, Blueprints in `routes/`), Jinja2, Flask-Login,
  Flask-WTF (CSRF), SQLAlchemy. Multi-Tenant: eigene DB je Mandant.
- **Bootstrap 5.3.3** und **Bootstrap Icons 1.11.3** vom CDN (jsdelivr), Vanilla JS,
  kein Build. Rund 250 Templates unter `templates/`.
- Vorhandene UX-Bausteine: `design-system.css` (`--tp-*`, Dunkelmodus),
  `farbschema.css` (Paletten), `tp-ui.js` (Theme, `tpToast`, Flash→Toast),
  `tp-dialog.js` (`tpConfirm`), `tp-palette.js` (Ctrl K, `/api/quick-search`),
  `tp-tabellen.js`, `launchpad.html` + `utils/navigation.py` (`TILES`,
  `KATEGORIE_FARBE`, `sichtbare_tiles`), PWA (`manifest.json`, `sw.js`).
- Übersetzung FastAPI → Flask: Bodylines `request.url.path` entspricht `request.path`
  bzw. besser `request.endpoint`; `templates.env.filters[...]` entspricht
  `@app.template_filter`. Links immer mit `url_for(...)`, nie fest codiert.
- Filter sind schon da: `chf` («CHF 1'234.50»), `chf0`, `geld`, `datum` (dd.mm.yyyy),
  `datum_lang`, `datetime`, `wochentag`. Für Stat-Kacheln (Einheit separat) `chf` um
  einen optionalen Parameter `prefix=True` erweitern, rückwärtskompatibel.

### 5.2 Seiten (Blueprint-Präfixe)
`/` Dashboard, `/launchpad`, `/aufgaben` (inkl. «Heute» = `aufgaben.zentrale`),
`/termine`, `/reparaturen`, `/offerten`, `/werkstatt`, `/rechnungen`, `/debitoren`,
`/raten`, `/pos`, `/kasse`, `/occasionen`, `/auto-abo`, `/mietvertraege`, `/gastro`,
`/einkauf`, `/kreditoren`, `/zahlungen`, `/crm` (crm, firmen, betrieb), `/crm/ki`,
`/projekte`, `/kunden`, `/artikel`, `/pauschalen`, `/hauptbuch`, `/erfolgsrechnung`,
`/mwst`, `/fibu/steuer-export`, `/statistiken`, `/bankabgleich`, `/spesen`,
`/privatausgaben`, `/anlagen`, `/lohn`, `/urlaub`, `/zeiterfassung`, `/stempel`,
`/automatisierung`, `/mandanten`, `/import`, `/benutzer`, `/datenschutz`,
`/datenqualitaet`, `/einstellungen`, `/dokumente`, `/zusammenfuehren`, `/rapporte`.

### 5.3 Navigation: Seitenleiste → Dock und Launcher
Die heutige Seitenleiste steht in `templates/base.html` (Makro `nav_group`, Blöcke
`g_rep`, `g_verkauf`, …). Übernimm **jede Bedingung 1:1**. Am saubersten: alle Einträge in
eine Datenquelle (Erweiterung von `utils/navigation.py` oder ein Partial
`partials/_navigation.html`), aus der Dock, Launcher, Einfach-Modus und Befehlspalette
gerendert werden.

| Heute (Seitenleiste) | Neu |
|---|---|
| Angepinnt: Dashboard, Heute, Meine Aufgaben, Termine, Launchpad | **Dock**: Heute · Aufträge · Rechnungen · Kunden · Kasse (optional) · Alle |
| Reparatur (`L('auftrag')`): Annahme, Liste, Offerten, Garantie | Launcher «Aufträge» |
| Verkauf & Kasse: Rechnungen, Debitoren, Raten, POS, Occasionen, Auto-Abo, Mietverträge/Mitgliedschaften, Tischplan, Küche | Launcher «Verkauf & Kasse» |
| Einkauf & Kreditoren: Einkauf, Kreditoren, Zahlungen | Launcher «Einkauf» |
| CRM & Tickets (14 Einträge) | Launcher «CRM» (Dashboard, Leads, Pipeline, Tickets, Opportunities …) |
| Projekte & Team | Launcher «Projekte & Team» |
| Stammdaten: Kunden, Artikel/Lager, Inventarstamm, Pauschalen | Launcher «Stammdaten» |
| Buchhaltung & Auswertungen (13 Einträge) | Launcher «Buchhaltung» und «Auswertungen» (Statistiken, Erfolgsrechnung, Bilanz) |
| Lohn & Personal, Zeiterfassung, Stempeluhr | Launcher «Personal» |
| Verwaltung: Import, Benutzer, Datenschutz, Datenqualität, Einstellungen, Datensicherung; Automatisierung, Mandanten-Cockpit | Launcher «Verwaltung» (nur Admin bzw. gemäss Recht) |
| Sidebar-Fuss: 2FA, Passwort, Profil, Einfach-Modus, Abmelden | Benutzermenü in der Topbar |
| Topbar: Annahme-Knopf, Kasse-Knopf, Farbschema | «Neu»-Dropdown, Kasse-Knopf, Benutzermenü |

Sonderfälle:
- **Dock je Branche**: «Aufträge» nur bei `branche_auftraege`; Gastro zeigt «Tischplan»
  statt «Aufträge»; Beschriftungen über `L(...)`.
- **Werkstatt-Modus** (`werkstatt_modus`): Dock nur «Meine Aufträge» und «Meine Zeiten»,
  kein Launcher, keine Palette (wie heute).
- **Einfach-Modus** (`current_user.nav_einfach`): Launcher zeigt nur die heutige flache
  Kernliste, darunter «Alle Funktionen anzeigen» (bestehendes POST-Formular).
- **Nur-Export-Modus**, `hide_sidebar` (Launchpad) und Treuhand-SSO-Hinweis beibehalten.
- Das **Launchpad** (`launchpad.index`, Benutzer-Option `launchpad_start`) bleibt als
  Route; optisch wie der Launcher (gleiches Kachel-Makro).
- Seiten mit eigenem Layout (`pos`, `gastro/bon.html`, `reparaturen/label.html`,
  `reparaturen/kundenansicht.html`, Offerten-Genehmigung für Endkunden, `terminal.css`)
  zuerst ansehen und nur angleichen, wenn es nichts bricht.

### 5.4 Startseite «Heute»
Heute gibt es drei Startpunkte: `dashboard.index` (579 Zeilen, Einrichtungs-Checkliste,
KPIs), `aufgaben.zentrale` («Heute», nur mit CRM-Lizenz) und `launchpad.index`. Baue
`dashboard/index.html` nach dem Muster von Bodylines `dashboard.html` um: Hero-Kachel
(Begrüssung, `datum_lang`, 1–2 Primäraktionen wie «Annahme» und «Rechnung»), danach
Stat-Kacheln (offene Aufträge, unbezahlte Rechnungen mit Betrag, fällige Kreditoren,
Termine heute) und Listen (zuletzt bearbeitet, heute fällig). Nutze **nur Daten, die die
Route schon liefert**; fehlt etwas, frage, bevor du Abfragen ergänzt. Die
Einrichtungs-Checkliste bleibt oben. Dock-Eintrag «Heute» zeigt auf die Seite, die heute
als Start gilt.

### 5.5 Texte und Formate
- Personal-UI: «du» oder neutral («Rechnung speichern»), kurz und freundlich.
  Endkunden (Kundenansicht, Offerten-Genehmigung, PDFs, Mails) und Lizenz-Hinweise an
  den Betrieb: «Sie». Bestehende Texte nur dort angleichen, wo du ohnehin umbaust.
- Beträge `CHF 1'234.50` (Filter `chf`), Datum `dd.mm.yyyy` (Filter `datum`),
  lang «Dienstag, 10. November 2026» (`datum_lang`). Zahlen rechtsbündig, `tabular-nums`.
- Kein Eszett (immer «ss»), keine Emojis, Anführungszeichen «…».

---

## 6. Vorgehen in Schritten

Nach **jedem** Schritt: App lokal starten, im Browser prüfen (dunkel/hell, 375/768/1440 px,
nur Tastatur), `pytest` laufen lassen, dem Nutzer kurz berichten. Nicht committen.

**Schritt 0 – Vorbereitung**
- [ ] `git fetch && git pull`, Branch `claude/ux-bodyline`.
- [ ] Bodyline-Dateien aus der Tabelle oben lesen; TechPrax `base.html`, `design-system.css`,
      `farbschema.css`, `tp-ui.js`, `tp-palette.js`, `tp-dialog.js`, `utils/navigation.py` lesen.
- [ ] Liste der Templates mit eigenem Layout erstellen (ohne `extends "base.html"`).

**Schritt 1 – Tokens**
- [ ] `static/css/techprax.css` mit Primitiven, Semantik dunkel/hell, Bootstrap-Umleitung,
      Brücke `--tp-*` (Abschnitt 3).
- [ ] Paletten auf «nur Akzent» umstellen, Kontrast je Palette geprüft.
- [ ] Barlow laden, Inter/Space Grotesk entfernen, Theme-Start dunkel.
- [ ] Prüfen: 5 beliebige bestehende Seiten sehen ohne weitere Änderung stimmig aus.

**Schritt 2 – Rahmen (`base.html`)**
- [ ] Seitenleiste durch Topbar + Dock + Launcher ersetzen, alle Bedingungen übernommen.
- [ ] Benutzermenü mit 2FA, Passwort, Profil, Farbschema, Einfach-Modus, Abmelden (POST).
- [ ] Befehlspalette angeglichen, «/» als Kürzel, eine Datenquelle für Seiten.
- [ ] Skip-Link, `<main id="main">`, Toast-Container, Fehlerseiten 404/403/500.
- [ ] Prüfen: jeder frühere Menüpunkt ist über Dock, Launcher oder Palette erreichbar
      (Liste abhaken, je Rolle Admin/Benutzer/Werkstatt und im Einfach-Modus).

**Schritt 3 – Startseite «Heute»**
- [ ] `partials/_ui.html` mit Makros; `dashboard/index.html` als Bento; Launchpad mit gleichem Kachel-Makro.

**Schritt 4 – Listen und Formulare**
- [ ] Reihenfolge: Kunden, Reparaturen/Aufträge, Rechnungen, Offerten, Artikel, dann der Rest.
- [ ] Je Seite: `page_head`, Toolbar mit Suche, Tabelle mit `data-href`, Leerzustand,
      Formularfelder 44 px, Erfolgs-Toast nach dem Speichern.

**Schritt 5 – Detailseiten**
- [ ] Kopf mit Status-Badge und Aktionen, Inhalte in Kacheln, Verlauf als Feed; danach
      Buchhaltung, Lohn, CRM, Einstellungen.

**Schritt 6 – Aufräumen**: Inline-`<style>` in `base.html` und doppelte alte Regeln nur
entfernen, wo sicher ungenutzt (Brücke `--tp-*` bleibt). Dem Nutzer zusammenfassen: was
geändert, was offen, welche Entscheide nötig.

---

## 7. Abnahme-Checkliste

**Funktion**
- [ ] Jeder frühere Menüpunkt erreichbar, mit denselben Rechten, Lizenzen und Branchen-Regeln.
- [ ] Werkstatt-Modus, Einfach-Modus, Nur-Export-Modus, Treuhand-SSO, Stempeluhr,
      Farbschema-Wahl, Launchpad-Start, PWA funktionieren wie vorher.
- [ ] Alle Formulare speichern wie vorher; CSRF überall vorhanden; Abmelden per POST.
- [ ] `pytest` grün; keine Fehler in der Browser-Konsole.
- [ ] Keine Änderung an Modellen, Migrationen, Daten.

**Gestaltung**
- [ ] Keine Seitenleiste; Topbar, Dock, Launcher, Befehlspalette (Ctrl K und «/») vorhanden.
- [ ] Startseite «Heute» als Bento mit Begrüssung, Datum und klickbaren Stat-Kacheln.
- [ ] Dunkel ist Standard, Hell vollständig; keine fest codierten Farben in umgebauten Templates.
- [ ] Barlow / Barlow Condensed aktiv; Zahlen mit `tabular-nums`.
- [ ] Erfolgs-Toast nach jedem Speichern; echte 404/403/500-Seiten, `/api/` weiterhin JSON.

**Barrierefreiheit**
- [ ] Skip-Link funktioniert; Fokus immer sichtbar (`:focus-visible` mit `--ring`).
- [ ] Alle Bedienelemente mindestens 44 × 44 px (Dock, Icon-Knöpfe, Formularfelder).
- [ ] Jedes Feld hat ein `<label>`; Icon-Knöpfe haben `aria-label`; Icons `aria-hidden`.
- [ ] Dock mit `aria-current="page"`; Launcher und Palette mit Fokusführung, Esc schliesst.
- [ ] Kontrast AA: Text ≥ 4.5:1 in beiden Themes; Weiss auf Primärknopf im hellen Theme
      ≥ 4.5:1 (Rust `#B4460C` = 5.5:1); dunkle Schrift auf Tangerine im dunklen Theme 7.1:1;
      jede Palette einzeln geprüft.
- [ ] Status nie nur über Farbe (immer Text dazu).
- [ ] `prefers-reduced-motion` schaltet Animationen ab.

**Sprache und Formate**
- [ ] Kein Eszett; Personal «du»/neutral, Endkunden «Sie».
- [ ] Beträge `CHF 1'234.50`, Datum `dd.mm.yyyy`.

**Abschluss**
- [ ] Alles auf Branch `claude/ux-bodyline`, **nichts committet, gepusht oder gemergt**,
      bis der Nutzer es ausdrücklich freigibt.
