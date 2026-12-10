"""Trainingsplan im Kundenportal: Katalog, Pläne, Training durchführen, Verlauf.

Alle Funktionen, die Daten eines Kunden lesen oder ändern, bekommen die
member_id des eingeloggten Kunden und filtern danach. Die *_holen-Funktionen
geben None zurück, wenn der Datensatz nicht existiert oder einem anderen
Kunden gehört; der Router macht daraus ein 404.
"""
from __future__ import annotations

import re
from datetime import date, datetime

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models.training import (TrainingEinheit, TrainingPlan, TrainingPlanUebung, TrainingSatz,
                                 TrainingTag, TrainingUebung)

MUSKELGRUPPEN = ["Brust", "Rücken", "Schultern", "Arme", "Beine", "Gesäss", "Rumpf", "Ausdauer", "Mobilität"]
GERAETE = ["Gerät", "Kurzhantel", "Langhantel", "Kabelzug", "Körpergewicht", "Cardio"]

MAX_SAETZE = 10
MAX_PLAENE = 30
MAX_TAGE = 14
MAX_UEBUNGEN_PRO_TAG = 30


class TrainingFehler(ValueError):
    """Ungültige Eingabe; der Text ist für den Kunden bestimmt."""


# ── Übungskatalog ────────────────────────────────────────────────────────────
# (Name, Muskelgruppe, Gerätetyp, Ausführung)
KATALOG: list[tuple[str, str, str, str]] = [
    # Brust
    ("Bankdrücken (Langhantel)", "Brust", "Langhantel",
     "Rücken auf der Bank, Füsse fest am Boden. Stange kontrolliert zur unteren Brust senken und kraftvoll nach oben drücken."),
    ("Bankdrücken (Kurzhantel)", "Brust", "Kurzhantel",
     "Hanteln über der Brust halten, Ellbogen leicht schräg nach aussen senken und wieder zusammen nach oben drücken."),
    ("Schrägbankdrücken (Kurzhantel)", "Brust", "Kurzhantel",
     "Bank auf etwa 30 Grad stellen. Hanteln seitlich der oberen Brust absenken und senkrecht hochdrücken."),
    ("Brustpresse", "Brust", "Gerät",
     "Sitz so einstellen, dass die Griffe auf Brusthöhe sind. Griffe nach vorne drücken, ohne die Ellbogen ganz durchzustrecken."),
    ("Butterfly", "Brust", "Gerät",
     "Arme leicht gebeugt an die Polster oder Griffe. Die Arme vor der Brust zusammenführen und langsam öffnen."),
    ("Kabelzug-Crossover", "Brust", "Kabelzug",
     "Zwischen zwei oberen Rollen stehen, leicht nach vorne lehnen. Griffe in einem Bogen vor dem Körper zusammenziehen."),
    ("Liegestütz", "Brust", "Körpergewicht",
     "Hände etwas breiter als schulterbreit, Körper bildet eine Linie. Brust bis knapp über den Boden senken und hochdrücken."),
    # Rücken
    ("Latzug zur Brust", "Rücken", "Kabelzug",
     "Stange breit greifen, Oberkörper leicht zurücklehnen. Stange zur oberen Brust ziehen, Schulterblätter nach unten führen."),
    ("Rudern am Kabelzug (sitzend)", "Rücken", "Kabelzug",
     "Aufrecht sitzen, Knie leicht gebeugt. Griff zum Bauch ziehen und die Schulterblätter zusammenführen."),
    ("Rudern am Gerät", "Rücken", "Gerät",
     "Brust ans Polster lehnen. Griffe zum Körper ziehen, Ellbogen nah am Körper führen und kontrolliert zurücklassen."),
    ("Rudern vorgebeugt (Langhantel)", "Rücken", "Langhantel",
     "Mit geradem Rücken nach vorne beugen. Stange zum Bauchnabel ziehen und langsam wieder absenken."),
    ("Einarmiges Rudern (Kurzhantel)", "Rücken", "Kurzhantel",
     "Knie und Hand auf der Bank abstützen. Hantel seitlich zur Hüfte ziehen, Rücken bleibt gerade."),
    ("Klimmzug", "Rücken", "Körpergewicht",
     "An der Stange hängen, Schultern aktiv. Körper hochziehen, bis das Kinn über der Stange ist, dann langsam absenken."),
    ("Rückenstrecker", "Rücken", "Körpergewicht",
     "Hüfte am Polster, Oberkörper nach vorne absenken. Mit geradem Rücken bis in die Verlängerung der Beine aufrichten."),
    ("Kreuzheben (Langhantel)", "Rücken", "Langhantel",
     "Stange nah am Schienbein, Rücken gerade. Aus Beinen und Hüfte aufrichten, Stange bleibt nah am Körper."),
    # Schultern
    ("Schulterdrücken (Kurzhantel)", "Schultern", "Kurzhantel",
     "Aufrecht sitzen, Hanteln auf Schulterhöhe. Über den Kopf drücken und kontrolliert zurück auf Schulterhöhe führen."),
    ("Schulterdrücken stehend (Langhantel)", "Schultern", "Langhantel",
     "Stange vor den Schultern, Bauch und Gesäss angespannt. Stange senkrecht über den Kopf drücken."),
    ("Schulterpresse", "Schultern", "Gerät",
     "Griffe auf Schulterhöhe einstellen. Nach oben drücken, ohne ins Hohlkreuz zu fallen."),
    ("Seitheben (Kurzhantel)", "Schultern", "Kurzhantel",
     "Arme leicht gebeugt seitlich bis auf Schulterhöhe anheben und langsam wieder absenken."),
    ("Face Pull", "Schultern", "Kabelzug",
     "Seil auf Kopfhöhe einhängen. Seil zum Gesicht ziehen, Ellbogen hoch und nach aussen führen."),
    ("Reverse Butterfly", "Schultern", "Gerät",
     "Brust ans Polster. Arme leicht gebeugt nach hinten öffnen, bis sie auf Schulterhöhe sind."),
    # Arme
    ("Bizepscurl (Kurzhantel)", "Arme", "Kurzhantel",
     "Ellbogen bleiben am Körper. Hanteln mit nach oben gedrehten Handflächen zur Schulter beugen und langsam senken."),
    ("Bizepscurl (Langhantel)", "Arme", "Langhantel",
     "Stange schulterbreit im Untergriff halten. Ohne Schwung zur Brust beugen und kontrolliert strecken."),
    ("Hammercurl", "Arme", "Kurzhantel",
     "Hanteln mit Daumen nach oben halten. Unterarme beugen, Ellbogen bleiben ruhig am Körper."),
    ("Bizepscurl am Kabel", "Arme", "Kabelzug",
     "Vor der unteren Rolle stehen. Stange zur Brust beugen, Oberarme bleiben ruhig."),
    ("Trizepsdrücken am Kabel", "Arme", "Kabelzug",
     "Seil oder Stange an der oberen Rolle. Ellbogen am Körper fixieren und die Unterarme nach unten strecken."),
    ("French Press (SZ-Stange)", "Arme", "Langhantel",
     "Auf der Bank liegen, Stange über der Brust. Nur die Unterarme Richtung Stirn beugen und wieder strecken."),
    ("Trizepsstrecken über Kopf (Kurzhantel)", "Arme", "Kurzhantel",
     "Hantel mit beiden Händen über dem Kopf. Hinter dem Kopf absenken und nach oben strecken, Ellbogen zeigen nach vorne."),
    ("Dips", "Arme", "Körpergewicht",
     "Am Barren abstützen. Körper durch Beugen der Arme absenken, bis die Oberarme waagrecht sind, dann hochdrücken."),
    # Beine
    ("Kniebeuge (Langhantel)", "Beine", "Langhantel",
     "Stange auf dem oberen Rücken, Füsse schulterbreit. Hüfte nach hinten unten senken, Knie folgen den Fussspitzen."),
    ("Goblet Squat", "Beine", "Kurzhantel",
     "Hantel vor der Brust halten. Tief in die Hocke gehen, Oberkörper aufrecht, und wieder aufstehen."),
    ("Beinpresse", "Beine", "Gerät",
     "Füsse hüftbreit auf der Platte. Platte wegdrücken, ohne die Knie ganz durchzustrecken, und langsam zurück."),
    ("Beinstrecker", "Beine", "Gerät",
     "Knie auf Höhe der Drehachse. Unterschenkel bis zur Streckung anheben und kontrolliert absenken."),
    ("Beinbeuger liegend", "Beine", "Gerät",
     "Bauchlage, Polster über den Fersen. Fersen Richtung Gesäss ziehen und langsam strecken."),
    ("Ausfallschritte (Kurzhantel)", "Beine", "Kurzhantel",
     "Grossen Schritt nach vorne, hinteres Knie Richtung Boden senken. Über das vordere Bein zurückdrücken."),
    ("Rumänisches Kreuzheben (Kurzhantel)", "Beine", "Kurzhantel",
     "Knie leicht gebeugt, Hüfte nach hinten schieben. Hanteln an den Beinen entlang senken, bis die Rückseite der Oberschenkel zieht."),
    ("Wadenheben stehend", "Beine", "Gerät",
     "Fussballen auf der Kante. Fersen so hoch wie möglich heben und unter die Kante absenken."),
    ("Adduktoren-Maschine", "Beine", "Gerät",
     "Polster an der Innenseite der Knie. Beine gegen den Widerstand zusammendrücken und langsam öffnen."),
    # Gesäss
    ("Hip Thrust (Langhantel)", "Gesäss", "Langhantel",
     "Oberer Rücken an der Bank, Stange auf der Hüfte. Hüfte hochdrücken, bis der Körper eine Linie bildet."),
    ("Glute Bridge", "Gesäss", "Körpergewicht",
     "Rückenlage, Füsse aufgestellt. Hüfte anheben, Gesäss oben kurz anspannen und langsam senken."),
    ("Abduktoren-Maschine", "Gesäss", "Gerät",
     "Polster an der Aussenseite der Knie. Beine gegen den Widerstand nach aussen drücken."),
    ("Kickback am Kabel", "Gesäss", "Kabelzug",
     "Fussschlaufe an der unteren Rolle. Bein gestreckt nach hinten führen, ohne ins Hohlkreuz zu gehen."),
    # Rumpf
    ("Unterarmstütz (Plank)", "Rumpf", "Körpergewicht",
     "Auf Unterarmen und Fussspitzen abstützen. Körper gerade halten, Bauch und Gesäss angespannt."),
    ("Seitstütz", "Rumpf", "Körpergewicht",
     "Seitlich auf einem Unterarm abstützen. Hüfte anheben, sodass der Körper eine gerade Linie bildet."),
    ("Crunch", "Rumpf", "Körpergewicht",
     "Rückenlage, Beine aufgestellt. Oberkörper einrollen, bis die Schulterblätter abheben, und langsam zurück."),
    ("Bauchmaschine", "Rumpf", "Gerät",
     "Brust oder Griffe ans Polster. Oberkörper gegen den Widerstand einrollen und kontrolliert aufrichten."),
    ("Beinheben hängend", "Rumpf", "Körpergewicht",
     "An der Stange hängen. Beine kontrolliert nach vorne anheben, ohne zu schwingen."),
    ("Russian Twist", "Rumpf", "Körpergewicht",
     "Sitzend, Oberkörper leicht zurückgelehnt. Oberkörper abwechselnd nach links und rechts drehen."),
    ("Pallof Press", "Rumpf", "Kabelzug",
     "Seitlich zur Rolle stehen, Griff vor der Brust. Arme nach vorne strecken, ohne dass der Oberkörper mitdreht."),
    # Ausdauer
    ("Laufband", "Ausdauer", "Cardio",
     "Mit ruhigem Tempo beginnen und steigern. Aufrecht laufen, Handläufe nur zum Auf- und Absteigen nutzen."),
    ("Crosstrainer", "Ausdauer", "Cardio",
     "Gleichmässig und aufrecht treten, Arme aktiv mitbewegen. Widerstand so wählen, dass Sie noch sprechen können."),
    ("Velo-Ergometer", "Ausdauer", "Cardio",
     "Sattel auf Hüfthöhe einstellen. Mit gleichmässiger Trittfrequenz fahren und den Widerstand langsam erhöhen."),
    ("Rudergerät", "Ausdauer", "Cardio",
     "Zuerst mit den Beinen abstossen, dann den Griff zum Bauch ziehen. In umgekehrter Reihenfolge zurück."),
    ("Stepper", "Ausdauer", "Cardio",
     "Aufrecht stehen und gleichmässig steigen. Möglichst wenig auf den Handgriffen abstützen."),
    # Mobilität
    ("Hüftbeuger-Dehnung", "Mobilität", "Körpergewicht",
     "Im Ausfallschritt das hintere Knie absetzen. Hüfte nach vorne schieben, bis es vorne an der Hüfte zieht."),
    ("Katze-Kuh", "Mobilität", "Körpergewicht",
     "Im Vierfüssler den Rücken abwechselnd rund machen und sanft durchhängen lassen, im Rhythmus der Atmung."),
    ("Brustwirbelsäulen-Rotation", "Mobilität", "Körpergewicht",
     "Seitlich liegend, Knie angewinkelt. Oberen Arm in einem Bogen nach hinten öffnen und dem Blick folgen."),
    ("Faszienrolle Oberschenkel", "Mobilität", "Körpergewicht",
     "Oberschenkel auf die Rolle legen und langsam vor und zurück rollen. An festen Stellen kurz verweilen."),
]

VORLAGE_NAME = "Ganzkörper Einsteiger"
VORLAGE_ZIEL = "Grundkraft aufbauen, 2× pro Woche"
VORLAGE: list[tuple[str, list[tuple[str, int, str, int]]]] = [
    # (Tag, [(Übung, Sätze, Wiederholungen, Pause s)])
    ("Tag A", [
        ("Crosstrainer", 1, "10 Min", 0),
        ("Beinpresse", 3, "10–12", 90),
        ("Brustpresse", 3, "10–12", 90),
        ("Latzug zur Brust", 3, "10–12", 90),
        ("Schulterpresse", 2, "10–12", 90),
        ("Unterarmstütz (Plank)", 3, "30 s", 45),
    ]),
    ("Tag B", [
        ("Velo-Ergometer", 1, "10 Min", 0),
        ("Goblet Squat", 3, "10–12", 90),
        ("Rudern am Kabelzug (sitzend)", 3, "10–12", 90),
        ("Bankdrücken (Kurzhantel)", 3, "10–12", 90),
        ("Glute Bridge", 3, "12–15", 60),
        ("Crunch", 3, "15", 45),
    ]),
]


def katalog_sicherstellen(db: Session) -> int:
    """Legt fehlende Katalog-Übungen an (idempotent). Gibt die Anzahl neuer Übungen zurück."""
    vorhanden = {n for (n,) in db.query(TrainingUebung.name).filter(TrainingUebung.member_id.is_(None))}
    neu = 0
    for name, gruppe, geraet, anleitung in KATALOG:
        if name not in vorhanden:
            db.add(TrainingUebung(member_id=None, name=name, muskelgruppe=gruppe, geraet=geraet, anleitung=anleitung))
            neu += 1
    if neu:
        db.commit()
    return neu


def _sortierschluessel(u: TrainingUebung):
    g = MUSKELGRUPPEN.index(u.muskelgruppe) if u.muskelgruppe in MUSKELGRUPPEN else len(MUSKELGRUPPEN)
    return (g, u.name.lower())


def uebungen_fuer(db: Session, member_id: int) -> list[TrainingUebung]:
    """Katalog plus eigene Übungen des Kunden, nach Muskelgruppe und Name sortiert."""
    rows = db.query(TrainingUebung).filter(
        or_(TrainingUebung.member_id.is_(None), TrainingUebung.member_id == member_id)).all()
    return sorted(rows, key=_sortierschluessel)


def uebung_holen(db: Session, member_id: int, uebung_id: int) -> TrainingUebung | None:
    return db.query(TrainingUebung).filter(
        TrainingUebung.id == uebung_id,
        or_(TrainingUebung.member_id.is_(None), TrainingUebung.member_id == member_id)).first()


def eigene_uebung_anlegen(db: Session, member_id: int, name: str, muskelgruppe: str, geraet: str,
                          anleitung: str = "") -> TrainingUebung:
    name = _text(name, 100)
    if not name:
        raise TrainingFehler("Bitte geben Sie einen Namen für die Übung ein.")
    if muskelgruppe not in MUSKELGRUPPEN:
        raise TrainingFehler("Bitte wählen Sie eine Muskelgruppe.")
    if geraet not in GERAETE:
        raise TrainingFehler("Bitte wählen Sie einen Gerätetyp.")
    anzahl = db.query(func.count(TrainingUebung.id)).filter(TrainingUebung.member_id == member_id).scalar() or 0
    if anzahl >= 200:
        raise TrainingFehler("Sie haben bereits sehr viele eigene Übungen angelegt.")
    u = TrainingUebung(member_id=member_id, name=name, muskelgruppe=muskelgruppe, geraet=geraet,
                       anleitung=_text(anleitung, 500) or None)
    db.add(u)
    db.flush()
    return u


# ── Hilfen ───────────────────────────────────────────────────────────────────
def _text(wert, laenge: int) -> str:
    return " ".join((wert or "").split())[:laenge]


def zahl(wert) -> float | None:
    """«62,5» / «62.5» / «» → 62.5 / 62.5 / None. Negative oder unsinnige Werte → None."""
    if wert is None:
        return None
    s = str(wert).strip().replace(",", ".").replace("'", "")
    if not s:
        return None
    try:
        z = float(s)
    except ValueError:
        return None
    if z != z or z < 0 or z > 2000:   # NaN, negativ, unsinnig
        return None
    return round(z, 2)


def ganzzahl(wert, minimum: int = 0, maximum: int = 10_000) -> int | None:
    z = zahl(wert)
    if z is None:
        return None
    return max(minimum, min(maximum, int(round(z))))


def erste_zahl(text: str | None) -> int | None:
    """«8–12» → 8, «30 s» → 30, «» → None."""
    m = re.search(r"\d+", text or "")
    return int(m.group()) if m else None


def kg_text(wert) -> str:
    """62.5 → «62.5», 60.0 → «60», None → «»."""
    if wert is None:
        return ""
    return f"{wert:.2f}".rstrip("0").rstrip(".")


# ── Zugriff (immer nach member_id gefiltert) ─────────────────────────────────
def plaene(db: Session, member_id: int) -> list[TrainingPlan]:
    return db.query(TrainingPlan).filter(TrainingPlan.member_id == member_id).order_by(
        TrainingPlan.aktiv.desc(), TrainingPlan.erstellt_am.desc(), TrainingPlan.id.desc()).all()


def plan_holen(db: Session, member_id: int, plan_id: int) -> TrainingPlan | None:
    return db.query(TrainingPlan).filter(TrainingPlan.id == plan_id, TrainingPlan.member_id == member_id).first()


def tag_holen(db: Session, member_id: int, tag_id: int) -> TrainingTag | None:
    return db.query(TrainingTag).join(TrainingPlan).filter(
        TrainingTag.id == tag_id, TrainingPlan.member_id == member_id).first()


def eintrag_holen(db: Session, member_id: int, eintrag_id: int) -> TrainingPlanUebung | None:
    return db.query(TrainingPlanUebung).join(TrainingTag).join(TrainingPlan).filter(
        TrainingPlanUebung.id == eintrag_id, TrainingPlan.member_id == member_id).first()


def einheit_holen(db: Session, member_id: int, einheit_id: int) -> TrainingEinheit | None:
    return db.query(TrainingEinheit).filter(
        TrainingEinheit.id == einheit_id, TrainingEinheit.member_id == member_id).first()


def aktiver_plan(db: Session, member_id: int) -> TrainingPlan | None:
    return db.query(TrainingPlan).filter(TrainingPlan.member_id == member_id,
                                         TrainingPlan.aktiv == True).first()  # noqa: E712


# ── Pläne ────────────────────────────────────────────────────────────────────
def plan_anlegen(db: Session, member_id: int, name: str, ziel: str = "", *, mit_tag: bool = True) -> TrainingPlan:
    name = _text(name, 80)
    if not name:
        raise TrainingFehler("Bitte geben Sie einen Namen für den Plan ein.")
    anzahl = db.query(func.count(TrainingPlan.id)).filter(TrainingPlan.member_id == member_id).scalar() or 0
    if anzahl >= MAX_PLAENE:
        raise TrainingFehler(f"Sie können höchstens {MAX_PLAENE} Pläne anlegen.")
    plan = TrainingPlan(member_id=member_id, name=name, ziel=_text(ziel, 200) or None, aktiv=(anzahl == 0))
    db.add(plan)
    db.flush()
    if mit_tag:
        db.add(TrainingTag(plan_id=plan.id, name="Tag A", position=0))
        db.flush()
    return plan


def plan_bearbeiten(plan: TrainingPlan, name: str, ziel: str) -> None:
    name = _text(name, 80)
    if not name:
        raise TrainingFehler("Bitte geben Sie einen Namen für den Plan ein.")
    plan.name = name
    plan.ziel = _text(ziel, 200) or None


def plan_aktivieren(db: Session, plan: TrainingPlan) -> None:
    db.query(TrainingPlan).filter(TrainingPlan.member_id == plan.member_id, TrainingPlan.id != plan.id).update(
        {TrainingPlan.aktiv: False}, synchronize_session="fetch")
    plan.aktiv = True


def plan_duplizieren(db: Session, plan: TrainingPlan) -> TrainingPlan:
    kopie = plan_anlegen(db, plan.member_id, f"{plan.name} (Kopie)"[:80], plan.ziel or "", mit_tag=False)
    kopie.aktiv = False
    for tag in plan.tage:
        t = TrainingTag(plan_id=kopie.id, name=tag.name, position=tag.position)
        db.add(t)
        db.flush()
        for e in tag.eintraege:
            db.add(TrainingPlanUebung(tag_id=t.id, uebung_id=e.uebung_id, position=e.position, saetze=e.saetze,
                                      wiederholungen=e.wiederholungen, gewicht_kg=e.gewicht_kg,
                                      pause_s=e.pause_s, notiz=e.notiz,
                                      **{f: getattr(e, f) for f in TrainingPlanUebung.GERAETE_FELDER}))
    db.flush()
    return kopie


def plan_loeschen(db: Session, plan: TrainingPlan) -> None:
    """Löscht den Plan samt Tagen und Übungen. Absolvierte Trainings bleiben im Verlauf."""
    war_aktiv, member_id = plan.aktiv, plan.member_id
    db.delete(plan)
    db.flush()
    if war_aktiv:
        nachfolger = db.query(TrainingPlan).filter(TrainingPlan.member_id == member_id).order_by(
            TrainingPlan.erstellt_am.desc(), TrainingPlan.id.desc()).first()
        if nachfolger:
            nachfolger.aktiv = True


def vorlage_uebernehmen(db: Session, member_id: int) -> TrainingPlan:
    katalog_sicherstellen(db)
    katalog = {u.name: u for u in db.query(TrainingUebung).filter(TrainingUebung.member_id.is_(None))}
    plan = plan_anlegen(db, member_id, VORLAGE_NAME, VORLAGE_ZIEL, mit_tag=False)
    for pos, (tagname, uebungen) in enumerate(VORLAGE):
        tag = TrainingTag(plan_id=plan.id, name=tagname, position=pos)
        db.add(tag)
        db.flush()
        for i, (uname, saetze, wdh, pause) in enumerate(uebungen):
            u = katalog.get(uname)
            if u:
                db.add(TrainingPlanUebung(tag_id=tag.id, uebung_id=u.id, position=i, saetze=saetze,
                                          wiederholungen=wdh, pause_s=pause))
    db.flush()
    return plan


# ── Tage ─────────────────────────────────────────────────────────────────────
def tag_hinzufuegen(db: Session, plan: TrainingPlan, name: str = "") -> TrainingTag:
    if len(plan.tage) >= MAX_TAGE:
        raise TrainingFehler(f"Ein Plan kann höchstens {MAX_TAGE} Trainingstage haben.")
    name = _text(name, 60)
    if not name:
        vergeben = {t.name for t in plan.tage}
        name = next((f"Tag {chr(65 + i)}" for i in range(26) if f"Tag {chr(65 + i)}" not in vergeben),
                    f"Tag {len(plan.tage) + 1}")
    pos = max([t.position for t in plan.tage] + [-1]) + 1
    tag = TrainingTag(plan_id=plan.id, name=name, position=pos)
    db.add(tag)
    db.flush()
    db.refresh(plan)
    return tag


def tag_umbenennen(tag: TrainingTag, name: str) -> None:
    name = _text(name, 60)
    if not name:
        raise TrainingFehler("Bitte geben Sie einen Namen für den Trainingstag ein.")
    tag.name = name


def tag_loeschen(db: Session, tag: TrainingTag) -> None:
    db.delete(tag)
    db.flush()


# ── Übungen im Plan ──────────────────────────────────────────────────────────
def eintrag_hinzufuegen(db: Session, tag: TrainingTag, uebung: TrainingUebung) -> TrainingPlanUebung:
    if len(tag.eintraege) >= MAX_UEBUNGEN_PRO_TAG:
        raise TrainingFehler(f"Ein Trainingstag kann höchstens {MAX_UEBUNGEN_PRO_TAG} Übungen haben.")
    pos = max([e.position for e in tag.eintraege] + [-1]) + 1
    if uebung.ist_cardio:
        e = TrainingPlanUebung(tag_id=tag.id, uebung_id=uebung.id, position=pos, saetze=1,
                               wiederholungen="10 Min", pause_s=0)
    elif uebung.muskelgruppe == "Mobilität":
        e = TrainingPlanUebung(tag_id=tag.id, uebung_id=uebung.id, position=pos, saetze=2,
                               wiederholungen="30 s", pause_s=15)
    else:
        e = TrainingPlanUebung(tag_id=tag.id, uebung_id=uebung.id, position=pos, saetze=3,
                               wiederholungen="8–12", pause_s=90)
    # Gerät, Einstellungen und Gewicht vom letzten Plan übernehmen, in dem die Übung vorkam
    frueher = db.query(TrainingPlanUebung).join(TrainingTag).join(TrainingPlan).filter(
        TrainingPlan.member_id == tag.plan.member_id, TrainingPlanUebung.uebung_id == uebung.id).order_by(
        TrainingPlanUebung.id.desc()).first()
    if frueher:
        for f in TrainingPlanUebung.GERAETE_FELDER:
            setattr(e, f, getattr(frueher, f))
        e.gewicht_kg = frueher.gewicht_kg
    db.add(e)
    db.flush()
    db.refresh(tag)
    return e


STUFE_MIN, STUFE_MAX = 1, 10


def stufe(wert) -> int | None:
    """Einstellung A–D: «4» → 4, leer → None. Ausserhalb 1–10 → Fehler."""
    s = str(wert or "").strip()
    if not s or s in ("–", "-"):
        return None
    if not s.isdigit() or not STUFE_MIN <= int(s) <= STUFE_MAX:
        raise TrainingFehler(f"Einstellungen A–D gehen von Stufe {STUFE_MIN} bis {STUFE_MAX}.")
    return int(s)


def eintrag_aktualisieren(e: TrainingPlanUebung, saetze, wiederholungen, gewicht, pause, notiz,
                          geraet_name=None, geraet_nr=None, einstellungen: dict | None = None) -> None:
    werte = {k: stufe((einstellungen or {}).get(k)) for k in TrainingPlanUebung.EINSTELLUNGEN}  # zuerst prüfen
    e.saetze = ganzzahl(saetze, 1, MAX_SAETZE) or 1
    e.wiederholungen = _text(wiederholungen, 20) or None
    e.gewicht_kg = zahl(gewicht)
    e.pause_s = ganzzahl(pause, 0, 900)
    e.notiz = _text(notiz, 300) or None
    e.geraet_name = _text(geraet_name, 60) or None
    e.geraet_nr = _text(geraet_nr, 20) or None
    for k, v in werte.items():
        setattr(e, f"einst_{k}", v)


def reihenfolge_setzen(db: Session, tag: TrainingTag, ids: list[int]) -> None:
    """Neue Reihenfolge eines Tages. ids muss genau die Übungen dieses Tages enthalten."""
    eintraege = {e.id: e for e in tag.eintraege}
    if len(ids) != len(eintraege) or set(ids) != set(eintraege):
        raise TrainingFehler("Die Reihenfolge passt nicht mehr zum Plan. Bitte laden Sie die Seite neu.")
    for pos, i in enumerate(ids):
        eintraege[i].position = pos
    db.flush()
    db.expire(tag, ["eintraege"])


def eintrag_zu_tag(db: Session, e: TrainingPlanUebung, ziel: TrainingTag) -> None:
    """Übung an das Ende eines anderen Trainingstags desselben Plans verschieben."""
    alt = e.tag
    if ziel.id == alt.id:
        return
    if ziel.plan_id != alt.plan_id:
        raise TrainingFehler("Übungen lassen sich nur innerhalb desselben Plans verschieben.")
    if len(ziel.eintraege) >= MAX_UEBUNGEN_PRO_TAG:
        raise TrainingFehler(f"«{ziel.name}» hat schon {MAX_UEBUNGEN_PRO_TAG} Übungen.")
    e.position = max([x.position for x in ziel.eintraege] + [-1]) + 1
    e.tag_id = ziel.id
    db.flush()
    db.expire(alt, ["eintraege"])
    db.expire(ziel, ["eintraege"])
    db.expire(e, ["tag"])
    for pos, x in enumerate(alt.eintraege):
        x.position = pos
    db.flush()


def eintrag_verschieben(db: Session, e: TrainingPlanUebung, richtung: int) -> bool:
    """richtung −1 = nach oben, +1 = nach unten. Gibt False zurück, wenn es nicht weitergeht."""
    tag = e.tag
    liste = list(tag.eintraege)
    for i, x in enumerate(liste):   # Positionen normalisieren
        x.position = i
    i = liste.index(e)
    j = i + (1 if richtung > 0 else -1)
    if j < 0 or j >= len(liste):
        return False
    liste[i].position, liste[j].position = j, i
    db.flush()
    db.expire(tag, ["eintraege"])
    return True


def eintrag_loeschen(db: Session, e: TrainingPlanUebung) -> None:
    tag = e.tag
    db.delete(e)
    db.flush()
    db.expire(tag, ["eintraege"])


# ── Training durchführen ─────────────────────────────────────────────────────
def letzte_saetze(db: Session, member_id: int, uebung_id: int) -> tuple[date | None, list[TrainingSatz]]:
    """Sätze der letzten Einheit, in der diese Übung vorkam."""
    letzte = db.query(TrainingEinheit.id, TrainingEinheit.datum).join(TrainingSatz).filter(
        TrainingEinheit.member_id == member_id, TrainingSatz.uebung_id == uebung_id).order_by(
        TrainingEinheit.datum.desc(), TrainingEinheit.id.desc()).first()
    if not letzte:
        return None, []
    saetze = db.query(TrainingSatz).filter(TrainingSatz.einheit_id == letzte.id,
                                           TrainingSatz.uebung_id == uebung_id).order_by(
        TrainingSatz.satz_nr, TrainingSatz.id).all()
    return letzte.datum, saetze


def vorbelegung(db: Session, member_id: int, tag: TrainingTag) -> list[dict]:
    """Pro Übung des Tages die Satz-Vorschläge: Werte vom letzten Mal, sonst aus dem Plan."""
    ergebnis = []
    for e in tag.eintraege:
        datum, letzte = letzte_saetze(db, member_id, e.uebung_id)
        plan_wdh = erste_zahl(e.wiederholungen)
        saetze = []
        for nr in range(1, max(1, min(e.saetze or 1, MAX_SAETZE)) + 1):
            if letzte:
                s = letzte[nr - 1] if nr <= len(letzte) else letzte[-1]
                saetze.append({"nr": nr, "gewicht": s.gewicht_kg, "wdh": s.wiederholungen})
            else:
                saetze.append({"nr": nr, "gewicht": e.gewicht_kg, "wdh": plan_wdh})
        ergebnis.append({"eintrag": e, "uebung": e.uebung, "saetze": saetze,
                         "quelle": "letztes" if letzte else "plan", "letztes_datum": datum})
    return ergebnis


def training_abschliessen(db: Session, member_id: int, tag: TrainingTag, eingaben: dict[int, list[dict]],
                          beginn: datetime | None = None, uebernehmen: bool = False,
                          jetzt: datetime | None = None) -> TrainingEinheit:
    """Speichert eine Einheit.

    eingaben: {eintrag_id: [{"gewicht": float|None, "wdh": int|None, "erledigt": bool}, …]}
    Gespeichert werden die abgehakten Sätze. Hat der Kunde gar nichts abgehakt,
    zählen alle Sätze mit eingetragenen Werten (er hat die Häkchen dann nicht benutzt).
    """
    jetzt = jetzt or datetime.now()
    eintraege = list(tag.eintraege)
    if not any(s.get("erledigt") for e in eintraege for s in eingaben.get(e.id, [])):
        for e in eintraege:
            for s in eingaben.get(e.id, []):
                s["erledigt"] = bool(s.get("wdh") or s.get("gewicht"))
    dauer = None
    if beginn and beginn <= jetzt:
        dauer = max(1, min(600, round((jetzt - beginn).total_seconds() / 60)))
    else:
        beginn = None
    einheit = TrainingEinheit(member_id=member_id, plan_id=tag.plan_id, tag_id=tag.id, plan_name=tag.plan.name,
                              tag_name=tag.name, datum=jetzt.date(), beginn=beginn, ende=jetzt, dauer_min=dauer)
    anzahl = 0
    for reihenfolge, e in enumerate(eintraege):
        erledigt = [s for s in eingaben.get(e.id, []) if s.get("erledigt")]
        for nr, s in enumerate(erledigt, start=1):
            einheit.saetze.append(TrainingSatz(uebung_id=e.uebung_id, uebung_name=e.uebung.name,
                                               reihenfolge=reihenfolge, satz_nr=nr,
                                               gewicht_kg=s.get("gewicht"), wiederholungen=s.get("wdh")))
            anzahl += 1
        if uebernehmen:
            gewichte = [s["gewicht"] for s in erledigt if s.get("gewicht")]
            if gewichte:
                e.gewicht_kg = max(gewichte)
    if not anzahl:
        raise TrainingFehler("Bitte tragen Sie mindestens einen Satz ein.")
    db.add(einheit)
    db.flush()
    return einheit


# ── Verlauf ──────────────────────────────────────────────────────────────────
def einheiten(db: Session, member_id: int, limit: int | None = None) -> list[TrainingEinheit]:
    q = db.query(TrainingEinheit).filter(TrainingEinheit.member_id == member_id).order_by(
        TrainingEinheit.datum.desc(), TrainingEinheit.id.desc())
    return q.limit(limit).all() if limit else q.all()


def trainierte_uebungen(db: Session, member_id: int) -> list[dict]:
    """Übungen, die der Kunde schon trainiert hat, mit Anzahl Einheiten und letztem Datum."""
    rows = db.query(TrainingSatz.uebung_id, func.max(TrainingSatz.uebung_name),
                    func.count(func.distinct(TrainingSatz.einheit_id)), func.max(TrainingEinheit.datum)).join(
        TrainingEinheit).filter(TrainingEinheit.member_id == member_id, TrainingSatz.uebung_id.isnot(None)).group_by(
        TrainingSatz.uebung_id).order_by(func.max(TrainingEinheit.datum).desc(),
                                         func.max(TrainingSatz.uebung_name)).all()
    return [{"uebung_id": u, "name": n, "anzahl": a, "letztes": d} for u, n, a, d in rows]


def uebung_verlauf(db: Session, member_id: int, uebung_id: int) -> list[dict]:
    """Pro Einheit (chronologisch) das beste Gewicht und die Wiederholungen dazu."""
    rows = db.query(TrainingEinheit.id, TrainingEinheit.datum, TrainingSatz.gewicht_kg,
                    TrainingSatz.wiederholungen).join(TrainingSatz).filter(
        TrainingEinheit.member_id == member_id, TrainingSatz.uebung_id == uebung_id).order_by(
        TrainingEinheit.datum, TrainingEinheit.id, TrainingSatz.satz_nr).all()
    proeinheit: dict[int, dict] = {}
    for eid, datum, gewicht, wdh in rows:
        p = proeinheit.setdefault(eid, {"einheit_id": eid, "datum": datum, "gewicht": None, "wdh": None, "saetze": 0})
        p["saetze"] += 1
        g, w = gewicht or 0, wdh or 0
        if (g, w) > ((p["gewicht"] or 0), (p["wdh"] or 0)):
            p["gewicht"], p["wdh"] = gewicht, wdh
    return list(proeinheit.values())


def sparkline(werte: list[float | None], breite: int = 280, hoehe: int = 56, rand: int = 4) -> dict | None:
    """Punkte für eine kleine Inline-SVG-Linie. Gibt None zurück, wenn es weniger als zwei Werte gibt."""
    werte = [w for w in werte if w is not None]
    if len(werte) < 2:
        return None
    lo, hi = min(werte), max(werte)
    spanne = (hi - lo) or 1
    n = len(werte)
    punkte = []
    for i, w in enumerate(werte):
        x = rand + i * (breite - 2 * rand) / (n - 1)
        y = hoehe - rand - ((w - lo) / spanne) * (hoehe - 2 * rand) if hi != lo else hoehe / 2
        punkte.append((round(x, 1), round(y, 1)))
    return {"breite": breite, "hoehe": hoehe, "punkte": " ".join(f"{x},{y}" for x, y in punkte),
            "letzter": punkte[-1], "min": lo, "max": hi}


# ── Startseite ───────────────────────────────────────────────────────────────
def naechster_tag(db: Session, member_id: int, plan: TrainingPlan | None) -> TrainingTag | None:
    if not plan or not plan.tage:
        return None
    tage = list(plan.tage)
    ids = [t.id for t in tage]
    letzte = db.query(TrainingEinheit.tag_id).filter(
        TrainingEinheit.member_id == member_id, TrainingEinheit.tag_id.in_(ids)).order_by(
        TrainingEinheit.datum.desc(), TrainingEinheit.id.desc()).first()
    if not letzte:
        return tage[0]
    return tage[(ids.index(letzte.tag_id) + 1) % len(tage)]


def zusammenfassung(db: Session, member_id: int, heute: date | None = None) -> dict:
    heute = heute or date.today()
    plan = aktiver_plan(db, member_id)
    tag = naechster_tag(db, member_id, plan)
    anzahl = db.query(func.count(TrainingPlan.id)).filter(TrainingPlan.member_id == member_id).scalar() or 0
    monat = db.query(func.count(TrainingEinheit.id)).filter(
        TrainingEinheit.member_id == member_id, TrainingEinheit.datum >= heute.replace(day=1),
        TrainingEinheit.datum <= heute).scalar() or 0
    letztes = db.query(func.max(TrainingEinheit.datum)).filter(TrainingEinheit.member_id == member_id).scalar()
    return {
        "anzahl_plaene": anzahl,
        "aktiver_plan": plan.name if plan else None,
        "naechster_tag": tag.name if tag else None,
        "trainings_diesen_monat": monat,
        "letztes_training": letztes,
    }
