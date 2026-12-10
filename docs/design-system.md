# Bodyline Design-System – Komponenten-Anleitung

Gilt für alle Templates unter `app/templates/`. Marke und Ton: `docs/brand-guidelines.md`.
CSS: `app/static/css/bodyline.css` (Tokens + Bootstrap-Overrides). Icons: `app/templates/_icons.html`.
Makros: `app/templates/_ui.html`. Referenz-Umsetzung: `app/templates/dashboard.html`.

## Grundregeln
- **Keine Emojis** und keine HTML-Entities wie `&#x1F465;` als Icons. Immer `{{ ui.icon('name') }}`.
- **Keine fest codierten Farben** (`#hex`, `style="color:..."`, `bg-white`, `text-dark`). Nur Tokens (`var(--primary)`, `var(--surface-2)` …) bzw. Bootstrap-Klassen, die bereits umgeleitet sind (`btn-primary`, `badge bg-success`, `text-muted`, `alert-danger` …).
- Dunkles Theme ist Standard, helles muss ebenfalls funktionieren – darum nur Tokens.
- Jede Seite: `{% extends "base.html" %}` und `{% import "_ui.html" as ui %}` direkt darunter.
- **Formulare, Feldnamen (`name=`), IDs, die JS nutzt, `action`/`method`, URLs, Jinja-Logik und Kontextvariablen nicht ändern.** Nur Markup/Gestaltung. Die Routen in `app/routers/` werden nicht angefasst.
- Sprache: Schweizer Hochdeutsch, kein „ß“ (immer „ss“), kurz, freundlich, Du-Form nur im Kiosk; im Personal-UI neutral.
- Beträge: Filter `| chf` → „CHF 1'234.50“, `| chf(false)` ohne Präfix. Datum lang: `| datum_lang`, Monat: `| monat`. Kurz weiterhin `strftime('%d.%m.%Y')`.

## Seitenaufbau
```jinja
{% extends "base.html" %}
{% import "_ui.html" as ui %}
{% block title %}Mitglieder – Bodyline{% endblock %}
{% block breadcrumb %}<li class="breadcrumb-item active">Mitglieder</li>{% endblock %}
{% block content %}
{% call ui.page_head('Mitglieder', eyebrow='Studio', subtitle='123 aktive Mitglieder', eyebrow_icon='users') %}
  <a href="/members/new" class="btn btn-primary">{{ ui.icon('user-plus') }} Neues Mitglied</a>
{% endcall %}
... Inhalt ...
{% endblock %}
```
- Kein eigenes `<h2>`-Seitentitel-Markup mehr – `ui.page_head` nutzen (ohne Aktionen: `{{ ui.page_head('Titel', eyebrow='…') }}`).
- Breadcrumb: Eltern als `<li class="breadcrumb-item"><a href="/members/">Mitglieder</a></li>`, aktuelle Seite `active`. „Heute“ als Wurzel setzt base.html automatisch.

## Bausteine
| Zweck | Markup |
|---|---|
| Kachel/Karte | `<section class="bl-tile">…</section>` oder Bootstrap `.card` (bereits umgestylt) |
| Kachelkopf | `<div class="bl-tile-head"><h2 class="bl-tile-title">Titel</h2> …Aktion…</div>` |
| Raster | `<div class="bl-bento bl-stagger">` + Kinder `span-3/4/5/6/7/8/12`, `row-2` |
| Kennzahl | `{{ ui.stat(wert, 'Label', 'icon', 'success'|'danger'|'warning'|'info'|'violet'|'', 'CHF') }}` |
| Icon im Kreis | `<span class="bl-tile-icon is-success">{{ ui.icon('check') }}</span>` |
| Status-Punkt | `<span class="bl-status is-success">Aktiv</span>` (is-success/danger/warning/info/muted) |
| Rechnungsstatus | `{{ ui.invoice_status(inv.status) }}` |
| Badge | `<span class="badge bg-warning">…</span>` (wird automatisch soft eingefärbt) |
| Filter-Chips | `<a class="bl-chip active" href="?status=active">Aktiv</a>` |
| Suche | `<div class="bl-search">{{ ui.icon('search') }}<input class="form-control" …></div>` |
| Werkzeugleiste | `<div class="bl-toolbar"> Suche + Chips + Buttons </div>` |
| Person mit Avatar | `<a class="bl-person" href="…">{{ ui.avatar(member, 'sm') }}<span class="bl-person-name">{{ member.full_name }}</span></a>` – Avatar zeigt Foto oder Initialen; Grössen `sm`, `''`, `lg`, `xl` |
| Leerer Zustand | `{{ ui.empty('Keine Rechnungen', 'Erstelle die erste Rechnung.', 'receipt') }}` oder mit `{% call %}` für Button |
| Liste | `<ul class="bl-feed"><li>…</li></ul>` (Zeilen mit Trennlinie) |
| Tabelle | `<div class="bl-tile p-0"><div class="table-responsive"><table class="table table-hover align-middle">…` – `thead` ohne `table-light/dark` |
| Ghost-Button | `btn btn-ghost` (Icon-Aktionen in Tabellen: `btn btn-ghost btn-sm`) |
| Icon-Button | `<a class="bl-icon-btn" aria-label="Bearbeiten">{{ ui.icon('edit') }}</a>` (immer `aria-label`) |
| Tabs | Bootstrap `.nav-tabs` oder als Segment `.nav-pills` |

Buttons: Primäraktion je Seite genau einmal `btn-primary`; Sekundär `btn-outline-secondary`; Gefahr `btn-outline-danger`. Icons links vom Text.

## Icons (`ui.icon('…')`)
home, scan, users, user, user-plus, contract, layers, register, receipt, wallet, chart, trend, activity, list, package, calculator, vault, settings, barcode, search, plus, logout, sun, moon, grid, x, check, check-circle, x-circle, alert, info, clock, calendar, cake, pause, mail, phone, pin, download, upload, printer, edit, trash, arrow-left, arrow-right, chevron-down, chevron-right, filter, camera, card, cash, phone-pay, key, database, qr, bank, bell, send, refresh, external, flame, dumbbell, door, gift, sparkles.
Grössen: `ui.icon('x', 'bl-icon-sm' | 'bl-icon-lg' | 'bl-icon-xl')`. Fehlt ein Icon, ein naheliegendes vorhandenes nehmen – keine neuen Symbole in `_icons.html` ergänzen, ohne es zu melden.

## Formulare
- Abschnitte als `bl-tile` mit `bl-tile-head` statt `card-header bg-primary`.
- Raster mit Bootstrap `row g-3`, Labels `form-label` über dem Feld (nie nur Placeholder).
- Aktionsleiste am Ende: `<div class="d-flex gap-2 justify-content-end">` Abbrechen (`btn-outline-secondary`) + Speichern (`btn-primary`).

## JS in Templates
- Bestehendes JS behalten. Werte, die per `innerHTML` eingesetzt werden und von Nutzern stammen (Namen, Texte), escapen.
- Emojis in JS-Strings ebenfalls durch SVG ersetzen: `<svg class="bl-icon"><use href="#i-check"/></svg>`.
- Toast statt `alert()`, wo sinnvoll: `blToast('Gespeichert', 'success')`.

## Nicht tun
- Kein Inline-`<style>` mit Farben; wenn eine seiteneigene Regel nötig ist, Tokens verwenden.
- Keine externen Bibliotheken/CDNs hinzufügen.
- `base.html`, `_ui.html`, `_icons.html`, `bodyline.css` nicht ändern (zentral gepflegt). Fehlende gemeinsame Klassen im Abschlussbericht melden.

## Nachträge
- Avatar 160px: `ui.avatar(m, 'xxl')`. Notizblock: `<div class="bl-note">…</div>`.
- Tabelle bündig in Kachel mit Kopf: `<section class="bl-tile is-flush"><div class="bl-tile-head">…</div><div class="table-responsive">…`.
- Klickbare Zeile: `<tr data-href="/members/{{ m.id }}">` – das Skript liegt zentral in `bodyline.js`.
