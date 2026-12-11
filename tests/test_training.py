"""Tests Trainingsplan im Kundenportal: Katalog, Pläne, Training, Verlauf, Zugriff.

Läuft mit pytest oder ohne:  .venv\\Scripts\\python tests\\test_training.py
Arbeitet in einem temporären Datenordner – nie mit den echten Datenbanken.
"""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta

_TMP = tempfile.mkdtemp(prefix="bl-training-test-")
for _k in ("BODYLINE_DATA_DIR", "BODYLINE_UPLOADS_DIR", "BODYLINE_BACKUPS_DIR"):
    os.environ[_k] = os.path.join(_TMP, _k.split("_")[1].lower())
    os.makedirs(os.environ[_k], exist_ok=True)
os.environ["BODYLINE_ADMIN_PASSWORT"] = "Test-Buero-Kennwort-7"
os.environ["BODYLINE_EMPFANG_PASSWORT"] = "Test-Theke-Kennwort-7"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import http.cookiejar  # noqa: E402
import re  # noqa: E402
import socket  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import urllib.error  # noqa: E402
import urllib.parse  # noqa: E402
import urllib.request  # noqa: E402

import uvicorn  # noqa: E402

import app.main  # noqa: E402
import app.models.training  # noqa: E402,F401  (Tabellen registrieren, falls main sie noch nicht importiert)
from app.database import SessionLocal, engine  # noqa: E402
from app.models.member import Member  # noqa: E402
from app.models.training import (TrainingEinheit, TrainingPlan, TrainingPlanUebung, TrainingTag,  # noqa: E402
                                 TrainingUebung)
from app.routers import portal_training, training_staff  # noqa: E402
from app.services import training as tr  # noqa: E402
from app.services.portal_auth import COOKIE, sitzung_starten  # noqa: E402

assert "bl-training-test-" in str(engine.url), engine.url

# Router einhängen, solange main.py sie noch nicht registriert
_pfade = {getattr(r, "path", "") for r in app.main.app.routes}
if "/portal/training" not in _pfade:
    app.main.app.include_router(portal_training.router)
if "/members/{member_id}/training" not in _pfade:
    app.main.app.include_router(training_staff.router)


class _Antwort:
    def __init__(self, status, headers, content):
        self.status_code, self.headers, self.content = status, {k.lower(): v for k, v in headers.items()}, content

    @property
    def text(self):
        return self.content.decode("utf-8", "replace")


class _KeinRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


class _Client:
    """Kleiner HTTP-Client (ohne httpx) gegen den Testserver, folgt keinen Redirects."""

    def __init__(self, portal_cookie=None):
        self.portal_cookie = portal_cookie
        jar = http.cookiejar.CookieJar()
        if portal_cookie:
            # in den Cookie-Speicher legen (ein eigener Cookie-Header würde das CSRF-Cookie verdrängen)
            jar.set_cookie(http.cookiejar.Cookie(0, COOKIE, portal_cookie, None, False, "127.0.0.1", False, False,
                                                 "/", True, False, None, False, None, None, {}))
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), _KeinRedirect)

    def _csrf(self):
        """CSRF-Token wie im Browser: Cookie holen, Token als Header mitsenden."""
        from app.security import CSRF_COOKIE, token_fuer
        for _ in range(2):
            for h in self.opener.handlers:
                if isinstance(h, urllib.request.HTTPCookieProcessor):
                    for ck in h.cookiejar:
                        if ck.name == CSRF_COOKIE:
                            return {"X-CSRF-Token": token_fuer(ck.value)}
            self._req("GET", "/auth/login")
        raise AssertionError("kein CSRF-Cookie")

    def _req(self, method, url, data=None):
        headers, body = {}, None
        if data is not None:
            body = urllib.parse.urlencode(data).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if method != "GET":
            headers.update(self._csrf())
        req = urllib.request.Request(_BASE + url, data=body, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=60) as r:
                return _Antwort(r.status, dict(r.headers), r.read())
        except urllib.error.HTTPError as e:
            return _Antwort(e.code, dict(e.headers), e.read())

    def get(self, url):
        return self._req("GET", url)

    def post(self, url, data=None):
        return self._req("POST", url, data or {})


def _starte_server():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(uvicorn.Config(app.main.app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(200):
        if server.started:
            return f"http://127.0.0.1:{port}"
        time.sleep(0.05)
    raise RuntimeError("Testserver startet nicht")


_BASE = _starte_server()

_db = SessionLocal()
tr.katalog_sicherstellen(_db)
_A = Member(vorname="Anna", nachname="Aktiv", kundennummer="TR1", email="anna@example.test")
_B = Member(vorname="Bruno", nachname="Fremd", kundennummer="TR2", email="bruno@example.test")
_db.add_all([_A, _B])
_db.commit()
AID, BID = _A.id, _B.id
_ROH_A = sitzung_starten(_db, AID, "Mozilla/5.0 (iPhone) Safari")
_ROH_B = sitzung_starten(_db, BID, "Mozilla/5.0 (Android) Chrome")
_db.close()

KUNDE_A = _Client(_ROH_A)
KUNDE_B = _Client(_ROH_B)


def _s():
    return SessionLocal()


def _uebung_id(name):
    s = _s()
    try:
        return s.query(TrainingUebung).filter(TrainingUebung.name == name, TrainingUebung.member_id.is_(None)).one().id
    finally:
        s.close()


def _plan_id_aus(r):
    m = re.search(r"/portal/training/plan/(\d+)", r.headers.get("location", ""))
    assert m, r.headers
    return int(m.group(1))


def _keine_fehlerseite(r):
    assert "Traceback" not in r.text and "Internal Server Error" not in r.text, r.text[:500]


def _staff():
    c = _Client()
    r = c.post("/auth/login", data={"username": "empfang", "password": "Test-Theke-Kennwort-7"})
    assert r.status_code in (302, 303), (r.status_code, r.text[:300])
    return c


# ── Service ──────────────────────────────────────────────────────────────────
def test_katalog_idempotent():
    s = _s()
    try:
        vorher = s.query(TrainingUebung).filter(TrainingUebung.member_id.is_(None)).count()
        assert vorher == len(tr.KATALOG) >= 45
        assert tr.katalog_sicherstellen(s) == 0
        assert tr.katalog_sicherstellen(s) == 0
        assert s.query(TrainingUebung).filter(TrainingUebung.member_id.is_(None)).count() == vorher
        namen = [k[0] for k in tr.KATALOG]
        assert len(namen) == len(set(namen))
        for name, gruppe, geraet, anleitung in tr.KATALOG:
            assert gruppe in tr.MUSKELGRUPPEN and geraet in tr.GERAETE, name
            assert anleitung and "ß" not in anleitung + name, name
        assert {g for _, g, _, _ in tr.KATALOG} == set(tr.MUSKELGRUPPEN)
    finally:
        s.close()


def test_eigene_uebung_nur_fuer_besitzer_sichtbar():
    s = _s()
    try:
        u = tr.eigene_uebung_anlegen(s, AID, "  Meine   Spezialübung ", "Rumpf", "Körpergewicht", "")
        s.commit()
        assert u.name == "Meine Spezialübung"
        assert u.id in {x.id for x in tr.uebungen_fuer(s, AID)}
        assert u.id not in {x.id for x in tr.uebungen_fuer(s, BID)}
        assert tr.uebung_holen(s, BID, u.id) is None
        try:
            tr.eigene_uebung_anlegen(s, AID, "X", "Bauch", "Gerät")
            raise AssertionError("ungültige Muskelgruppe akzeptiert")
        except tr.TrainingFehler:
            s.rollback()
    finally:
        s.close()


def test_hilfsfunktionen():
    assert tr.zahl("62,5") == 62.5 and tr.zahl("") is None and tr.zahl("-3") is None and tr.zahl("abc") is None
    assert tr.erste_zahl("8–12") == 8 and tr.erste_zahl("30 s") == 30 and tr.erste_zahl("") is None
    assert tr.kg_text(60.0) == "60" and tr.kg_text(62.5) == "62.5" and tr.kg_text(None) == ""
    assert tr.sparkline([1]) is None
    sp = tr.sparkline([40, 45, 50])
    assert sp and len(sp["punkte"].split()) == 3 and sp["min"] == 40 and sp["max"] == 50


# ── Plan über die Oberfläche ─────────────────────────────────────────────────
def test_plan_tag_uebung_verschieben_entfernen():
    r = KUNDE_A.post("/portal/training/plaene", data={"name": "Kraft <b>1</b>", "ziel": "Muskelaufbau"})
    assert r.status_code == 303, r.status_code
    pid = _plan_id_aus(r)
    s = _s()
    plan = s.get(TrainingPlan, pid)
    assert plan.member_id == AID and plan.aktiv and [t.name for t in plan.tage] == ["Tag A"]
    tag_a = plan.tage[0].id
    s.close()

    # Escaping des Plan-Namens
    seite = KUNDE_A.get(f"/portal/training/plan/{pid}")
    assert seite.status_code == 200
    assert "Kraft &lt;b&gt;1&lt;/b&gt;" in seite.text and "Kraft <b>1</b>" not in seite.text

    # Tag hinzufügen + umbenennen
    assert KUNDE_A.post(f"/portal/training/plan/{pid}/tage").status_code == 303
    s = _s()
    tage = s.get(TrainingPlan, pid).tage
    assert [t.name for t in tage] == ["Tag A", "Tag B"]
    tag_b = tage[1].id
    s.close()
    assert KUNDE_A.post(f"/portal/training/tag/{tag_b}/umbenennen", data={"name": "Beine"}).status_code == 303

    # Drei Übungen hinzufügen
    ids = [_uebung_id(n) for n in ("Bankdrücken (Langhantel)", "Latzug zur Brust", "Crunch")]
    for uid in ids:
        r = KUNDE_A.post(f"/portal/training/tag/{tag_a}/uebungen", data={"uebung_id": uid})
        assert r.status_code == 303 and "#e-" in r.headers["location"]

    def reihenfolge():
        s2 = _s()
        try:
            return [e.uebung_id for e in s2.get(TrainingTag, tag_a).eintraege], \
                   [e.id for e in s2.get(TrainingTag, tag_a).eintraege]
        finally:
            s2.close()

    uebungen, eintraege = reihenfolge()
    assert uebungen == ids
    # Letzte nach oben, erste nach unten
    assert KUNDE_A.post(f"/portal/training/eintrag/{eintraege[2]}/hoch").status_code == 303
    assert reihenfolge()[0] == [ids[0], ids[2], ids[1]]
    assert KUNDE_A.post(f"/portal/training/eintrag/{eintraege[0]}/runter").status_code == 303
    assert reihenfolge()[0] == [ids[2], ids[0], ids[1]]
    # Oberste weiter nach oben: bleibt
    assert KUNDE_A.post(f"/portal/training/eintrag/{eintraege[2]}/hoch").status_code == 303
    assert reihenfolge()[0] == [ids[2], ids[0], ids[1]]

    # Werte speichern
    r = KUNDE_A.post(f"/portal/training/eintrag/{eintraege[0]}/speichern",
                     data={"saetze": "4", "wiederholungen": "6–8", "gewicht": "62,5", "pause": "120", "notiz": "Bank 3"})
    assert r.status_code == 303
    s = _s()
    e = s.get(TrainingPlanUebung, eintraege[0])
    assert (e.saetze, e.wiederholungen, e.gewicht_kg, e.pause_s, e.notiz) == (4, "6–8", 62.5, 120, "Bank 3")
    s.close()

    # Entfernen
    assert KUNDE_A.post(f"/portal/training/eintrag/{eintraege[2]}/loeschen").status_code == 303
    assert reihenfolge()[0] == [ids[0], ids[1]]

    # Tag entfernen
    assert KUNDE_A.post(f"/portal/training/tag/{tag_b}/loeschen").status_code == 303
    s = _s()
    assert [t.name for t in s.get(TrainingPlan, pid).tage] == ["Tag A"]
    s.close()

    # Eigene Übung direkt in den Tag
    r = KUNDE_A.post(f"/portal/training/tag/{tag_a}/eigene-uebung",
                     data={"name": "Kettlebell Swing", "muskelgruppe": "Gesäss", "geraet": "Kurzhantel"})
    assert r.status_code == 303
    assert reihenfolge()[0][-1] not in ids


def test_plan_umbenennen_duplizieren_aktiv_loeschen():
    r = KUNDE_A.post("/portal/training/vorlage")
    assert r.status_code == 303
    pid = _plan_id_aus(r)
    s = _s()
    plan = s.get(TrainingPlan, pid)
    assert plan.name == tr.VORLAGE_NAME and [t.name for t in plan.tage] == ["Tag A", "Tag B"]
    assert all(len(t.eintraege) >= 5 for t in plan.tage)
    s.close()

    assert KUNDE_A.post(f"/portal/training/plan/{pid}/bearbeiten", data={"name": "Ganzkörper", "ziel": ""}).status_code == 303
    r = KUNDE_A.post(f"/portal/training/plan/{pid}/duplizieren")
    kopie = _plan_id_aus(r)
    assert kopie != pid
    s = _s()
    k = s.get(TrainingPlan, kopie)
    assert k.name == "Ganzkörper (Kopie)" and not k.aktiv
    assert [len(t.eintraege) for t in k.tage] == [len(t.eintraege) for t in s.get(TrainingPlan, pid).tage]
    s.close()

    assert KUNDE_A.post(f"/portal/training/plan/{kopie}/aktiv").status_code == 303
    s = _s()
    aktive = s.query(TrainingPlan).filter(TrainingPlan.member_id == AID, TrainingPlan.aktiv == True).all()  # noqa: E712
    assert [p.id for p in aktive] == [kopie]
    s.close()

    assert KUNDE_A.post(f"/portal/training/plan/{kopie}/loeschen").status_code == 303
    s = _s()
    assert s.get(TrainingPlan, kopie) is None
    assert s.query(TrainingPlan).filter(TrainingPlan.member_id == AID, TrainingPlan.aktiv == True).count() == 1  # noqa: E712
    s.close()
    # Für die weiteren Tests: Vorlage-Plan aktiv
    assert KUNDE_A.post(f"/portal/training/plan/{pid}/aktiv").status_code == 303


# ── Training durchführen ─────────────────────────────────────────────────────
def _vorlage_plan():
    s = _s()
    try:
        p = s.query(TrainingPlan).filter(TrainingPlan.member_id == AID, TrainingPlan.aktiv == True).one()  # noqa: E712
        return p.id, [(t.id, t.name, [(e.id, e.uebung_id, e.saetze) for e in t.eintraege]) for t in p.tage]
    finally:
        s.close()


def test_training_abschliessen_und_vorbelegung():
    pid, tage = _vorlage_plan()
    tag_id, tag_name, eintraege = tage[0]
    seite = KUNDE_A.get(f"/portal/training/tag/{tag_id}/start")
    assert seite.status_code == 200
    _keine_fehlerseite(seite)
    assert "Training abschliessen" in seite.text
    e1, u1, _ = eintraege[1]   # Beinpresse, 3 Sätze
    e2, u2, _ = eintraege[2]   # Brustpresse
    # Vorbelegung aus dem Plan: Wiederholungen 10 (aus «10–12»), Gewicht leer
    assert f'name="w_{e1}_1"' in seite.text
    assert re.search(rf'name="w_{e1}_1"[^>]*value="10"', seite.text)

    beginn = (datetime.now() - timedelta(minutes=47)).replace(microsecond=0).isoformat()
    daten = {"beginn": beginn, "uebernehmen": "1",
             f"g_{e1}_1": "80", f"w_{e1}_1": "12", f"ok_{e1}_1": "1",
             f"g_{e1}_2": "90", f"w_{e1}_2": "10", f"ok_{e1}_2": "1",
             f"g_{e1}_3": "95,5", f"w_{e1}_3": "8", f"ok_{e1}_3": "1",
             f"g_{e2}_1": "40", f"w_{e2}_1": "10",            # nicht abgehakt → nicht gespeichert
             f"g_{e2}_2": "45", f"w_{e2}_2": "9", f"ok_{e2}_2": "1"}
    r = KUNDE_A.post(f"/portal/training/tag/{tag_id}/abschliessen", data=daten)
    assert r.status_code == 303, r.text[:300]
    m = re.search(r"/portal/training/einheit/(\d+)", r.headers["location"])
    assert m
    eid = int(m.group(1))

    s = _s()
    einheit = s.get(TrainingEinheit, eid)
    assert einheit.member_id == AID and einheit.tag_name == tag_name and einheit.datum == date.today()
    assert 46 <= einheit.dauer_min <= 48
    saetze = [(x.uebung_id, x.satz_nr, x.gewicht_kg, x.wiederholungen) for x in einheit.saetze]
    assert saetze == [(u1, 1, 80, 12), (u1, 2, 90, 10), (u1, 3, 95.5, 8), (u2, 1, 45, 9)], saetze
    # Gewicht übernommen
    assert s.get(TrainingPlanUebung, e1).gewicht_kg == 95.5
    assert s.get(TrainingPlanUebung, e2).gewicht_kg == 45
    s.close()

    # Einheit-Seite
    r = KUNDE_A.get(f"/portal/training/einheit/{eid}")
    assert r.status_code == 200 and "95.5 kg" in r.text
    _keine_fehlerseite(r)

    # Nächstes Mal: Vorbelegung vom letzten Mal
    s = _s()
    v = tr.vorbelegung(s, AID, s.get(TrainingTag, tag_id))
    s.close()
    beinpresse = next(x for x in v if x["eintrag"].id == e1)
    assert beinpresse["quelle"] == "letztes"
    assert [(x["gewicht"], x["wdh"]) for x in beinpresse["saetze"]] == [(80, 12), (90, 10), (95.5, 8)]
    brust = next(x for x in v if x["eintrag"].id == e2)
    # nur ein Satz gespeichert → alle Sätze mit dessen Werten
    assert [(x["gewicht"], x["wdh"]) for x in brust["saetze"]] == [(45, 9)] * 3
    seite = KUNDE_A.get(f"/portal/training/tag/{tag_id}/start")
    assert re.search(rf'name="g_{e1}_3"[^>]*value="95.5"', seite.text)
    assert "Vorbelegt vom letzten Mal" in seite.text

    # Ohne Häkchen: alle Sätze mit Werten zählen; ganz leer → Fehler
    r = KUNDE_A.post(f"/portal/training/tag/{tag_id}/abschliessen", data={"beginn": "kaputt"})
    assert r.status_code == 303 and r.headers["location"].endswith(f"/tag/{tag_id}/start")
    r = KUNDE_A.post(f"/portal/training/tag/{tag_id}/abschliessen", data={f"g_{e1}_1": "100", f"w_{e1}_1": "5"})
    assert r.status_code == 303 and "/einheit/" in r.headers["location"]
    s = _s()
    neu = s.query(TrainingEinheit).filter(TrainingEinheit.member_id == AID).order_by(TrainingEinheit.id.desc()).first()
    assert [(x.gewicht_kg, x.wiederholungen) for x in neu.saetze] == [(100, 5)] and neu.dauer_min is None
    s.close()

    # Verlauf + Übungsverlauf mit Sparkline
    r = KUNDE_A.get("/portal/training/verlauf")
    assert r.status_code == 200 and "Beinpresse" in r.text
    r = KUNDE_A.get(f"/portal/training/uebung/{u1}")
    assert r.status_code == 200 and "<polyline" in r.text and "100 kg" in r.text
    _keine_fehlerseite(r)


def test_zusammenfassung():
    s = _s()
    try:
        z = tr.zusammenfassung(s, AID)
        assert set(z) == {"anzahl_plaene", "aktiver_plan", "naechster_tag", "trainings_diesen_monat", "letztes_training"}
        assert z["anzahl_plaene"] == 2
        assert z["aktiver_plan"] == "Ganzkörper"
        assert z["naechster_tag"] == "Tag B"          # zuletzt Tag A trainiert
        assert z["trainings_diesen_monat"] == 2
        assert z["letztes_training"] == date.today()

        leer = tr.zusammenfassung(s, BID)
        assert leer == {"anzahl_plaene": 0, "aktiver_plan": None, "naechster_tag": None,
                        "trainings_diesen_monat": 0, "letztes_training": None}

        # Nach dem letzten Tag geht es wieder mit dem ersten los
        p = tr.aktiver_plan(s, AID)
        letzter = p.tage[-1]
        s.add(TrainingEinheit(member_id=AID, plan_id=p.id, tag_id=letzter.id, plan_name=p.name,
                              tag_name=letzter.name, datum=date.today()))
        s.commit()
        assert tr.zusammenfassung(s, AID)["naechster_tag"] == p.tage[0].name
        # Einheit aus dem Vormonat zählt nicht für diesen Monat
        vormonat = date.today().replace(day=1) - timedelta(days=1)
        s.add(TrainingEinheit(member_id=AID, tag_name="Alt", datum=vormonat))
        s.commit()
        assert tr.zusammenfassung(s, AID)["trainings_diesen_monat"] == 3
    finally:
        s.close()


# ── Zugriff ──────────────────────────────────────────────────────────────────
def test_geraet_einstellungen_reihenfolge_und_tagwechsel():
    r = KUNDE_A.post("/portal/training/plaene", data={"name": "Geräte-Plan"})
    pid = _plan_id_aus(r)
    KUNDE_A.post(f"/portal/training/plan/{pid}/tage")
    s = _s()
    tag_a, tag_b = [t.id for t in s.get(TrainingPlan, pid).tage]
    s.close()
    ids = [_uebung_id(n) for n in ("Beinpresse", "Beinstrecker", "Beinbeuger liegend")]
    for uid in ids:
        assert KUNDE_A.post(f"/portal/training/tag/{tag_a}/uebungen", data={"uebung_id": uid}).status_code == 303
    s = _s()
    e1, e2, e3 = [e.id for e in s.get(TrainingTag, tag_a).eintraege]
    s.close()

    # Gerät, Nummer, Einstellungen A–D, Gewicht in kg
    r = KUNDE_A.post(f"/portal/training/eintrag/{e1}/speichern", data={
        "saetze": "3", "wiederholungen": "10", "gewicht": "82,5", "pause": "90",
        "geraet_name": "Beinpresse <Technogym>", "geraet_nr": "12", "einst_a": "1", "einst_b": "4", "einst_c": "", "einst_d": "10"})
    assert r.status_code == 303
    s = _s()
    e = s.get(TrainingPlanUebung, e1)
    assert (e.geraet_name, e.geraet_nr, e.einst_a, e.einst_b, e.einst_c, e.einst_d, e.gewicht_kg) == \
        ("Beinpresse <Technogym>", "12", 1, 4, None, 10, 82.5)
    assert e.einstellungen == [("A", 1), ("B", 4), ("D", 10)]
    s.close()
    # Stufe ausserhalb 1–10 → Fehler, nichts geändert
    r = KUNDE_A.post(f"/portal/training/eintrag/{e1}/speichern", data={"saetze": "5", "einst_a": "11"})
    assert r.status_code == 303
    assert KUNDE_A.get(f"/portal/training/plan/{pid}").text.count("Stufe 1 bis 10") >= 1
    s = _s()
    assert s.get(TrainingPlanUebung, e1).saetze == 3 and s.get(TrainingPlanUebung, e1).einst_a == 1
    s.close()
    seite = KUNDE_A.get(f"/portal/training/plan/{pid}").text
    assert "Nr. 12" in seite and "Beinpresse &lt;Technogym&gt;" in seite and "<b>B</b>&thinsp;4" in seite
    _keine_fehlerseite(KUNDE_A.get(f"/portal/training/tag/{tag_a}/start"))
    assert "Nr. 12" in KUNDE_A.get(f"/portal/training/tag/{tag_a}/start").text
    assert "Nr. 12" in _staff().get(f"/members/{AID}/training").text

    # Gleiche Übung in einem anderen Plan: Gerät und Einstellungen werden übernommen
    KUNDE_A.post(f"/portal/training/tag/{tag_b}/uebungen", data={"uebung_id": ids[0]})
    s = _s()
    neu = s.get(TrainingTag, tag_b).eintraege[-1]
    assert (neu.geraet_nr, neu.einst_b, neu.gewicht_kg) == ("12", 4, 82.5)
    neu_id = neu.id
    s.close()
    KUNDE_A.post(f"/portal/training/eintrag/{neu_id}/loeschen")

    # Duplizieren kopiert die Gerätedaten
    r = KUNDE_A.post(f"/portal/training/plan/{pid}/duplizieren")
    s = _s()
    kopie = s.get(TrainingPlan, _plan_id_aus(r))
    assert kopie.tage[0].eintraege[0].einst_d == 10
    s.close()

    # Reihenfolge per Ziehen (fetch)
    r = KUNDE_A.post(f"/portal/training/tag/{tag_a}/reihenfolge", data={"ids": f"{e3},{e1},{e2}"})
    assert r.status_code == 200 and '"ok":true' in r.text.replace(" ", "")
    s = _s()
    assert [e.id for e in s.get(TrainingTag, tag_a).eintraege] == [e3, e1, e2]
    s.close()
    assert KUNDE_A.post(f"/portal/training/tag/{tag_a}/reihenfolge", data={"ids": f"{e3},{e1}"}).status_code == 409
    assert KUNDE_A.post(f"/portal/training/tag/{tag_a}/reihenfolge", data={"ids": "x"}).status_code == 409
    assert KUNDE_B.post(f"/portal/training/tag/{tag_a}/reihenfolge", data={"ids": f"{e1},{e2},{e3}"}).status_code == 404
    s = _s()
    assert [e.id for e in s.get(TrainingTag, tag_a).eintraege] == [e3, e1, e2]
    s.close()

    # Auf anderen Tag verschieben
    r = KUNDE_A.post(f"/portal/training/eintrag/{e1}/tag", data={"tag_id": tag_b})
    assert r.status_code == 303
    s = _s()
    assert [e.id for e in s.get(TrainingTag, tag_a).eintraege] == [e3, e2]
    assert [e.position for e in s.get(TrainingTag, tag_a).eintraege] == [0, 1]
    assert s.get(TrainingTag, tag_b).eintraege[-1].id == e1
    fremder_tag = s.query(TrainingTag).join(TrainingPlan).filter(TrainingPlan.id == kopie.id).first().id
    s.close()
    # Nicht in einen anderen Plan
    KUNDE_A.post(f"/portal/training/eintrag/{e1}/tag", data={"tag_id": fremder_tag})
    s = _s()
    assert s.get(TrainingPlanUebung, e1).tag_id == tag_b
    s.close()


def test_fremder_kunde_bekommt_404():
    pid, tage = _vorlage_plan()
    tag_id, _, eintraege = tage[0]
    s = _s()
    einheit_id = s.query(TrainingEinheit.id).filter(TrainingEinheit.member_id == AID).first()[0]
    eigene = s.query(TrainingUebung.id).filter(TrainingUebung.member_id == AID).first()[0]
    s.close()
    for url in (f"/portal/training/plan/{pid}", f"/portal/training/tag/{tag_id}/start",
                f"/portal/training/tag/{tag_id}/uebungen", f"/portal/training/einheit/{einheit_id}",
                f"/portal/training/uebung/{eigene}", "/portal/training/plan/999999"):
        assert KUNDE_B.get(url).status_code == 404, url
    for url, daten in ((f"/portal/training/plan/{pid}/loeschen", {}),
                       (f"/portal/training/plan/{pid}/bearbeiten", {"name": "gehackt"}),
                       (f"/portal/training/plan/{pid}/aktiv", {}),
                       (f"/portal/training/plan/{pid}/duplizieren", {}),
                       (f"/portal/training/plan/{pid}/tage", {}),
                       (f"/portal/training/tag/{tag_id}/umbenennen", {"name": "x"}),
                       (f"/portal/training/tag/{tag_id}/loeschen", {}),
                       (f"/portal/training/tag/{tag_id}/uebungen", {"uebung_id": eintraege[0][1]}),
                       (f"/portal/training/tag/{tag_id}/abschliessen", {}),
                       (f"/portal/training/eintrag/{eintraege[0][0]}/speichern", {"saetze": "9"}),
                       (f"/portal/training/eintrag/{eintraege[0][0]}/hoch", {}),
                       (f"/portal/training/eintrag/{eintraege[0][0]}/loeschen", {}),
                       (f"/portal/training/einheit/{einheit_id}/loeschen", {})):
        assert KUNDE_B.post(url, daten).status_code == 404, url
    # B darf A's eigene Übung nicht in einen eigenen Plan holen
    r = KUNDE_B.post("/portal/training/plaene", data={"name": "B-Plan"})
    bpid = _plan_id_aus(r)
    s = _s()
    btag = s.get(TrainingPlan, bpid).tage[0].id
    s.close()
    assert KUNDE_B.post(f"/portal/training/tag/{btag}/uebungen", data={"uebung_id": eigene}).status_code == 404
    # nichts verändert
    s = _s()
    plan = s.get(TrainingPlan, pid)
    assert plan is not None and plan.name == "Ganzkörper" and plan.aktiv
    assert s.get(TrainingPlanUebung, eintraege[0][0]).saetze != 9
    assert s.get(TrainingEinheit, einheit_id) is not None
    s.close()


def test_ohne_login_redirect():
    anonym = _Client()
    for url in ("/portal/training", "/portal/training/verlauf", "/portal/training/plan/1"):
        r = anonym.get(url)
        assert r.status_code == 303 and r.headers["location"] == "/portal/login", (url, r.status_code)
    r = anonym.post("/portal/training/plaene", {"name": "x"})
    assert r.status_code == 303 and r.headers["location"] == "/portal/login"
    # ungültiges Cookie
    r = _Client("ungueltig").get("/portal/training")
    assert r.status_code == 303 and r.headers["location"] == "/portal/login"


def test_mitarbeiterseite():
    staff = _staff()
    r = staff.get(f"/members/{AID}/training")
    assert r.status_code == 200, r.status_code
    _keine_fehlerseite(r)
    assert "Ganzkörper" in r.text and "Beinpresse" in r.text and "Letzte Trainings" in r.text
    assert "Kraft &lt;b&gt;1&lt;/b&gt;" in r.text
    assert staff.get(f"/members/{BID}/training").status_code == 200
    assert staff.get("/members/999999/training").status_code == 404
    r = _Client().get(f"/members/{AID}/training")
    assert r.status_code in (302, 303) and "/auth/login" in r.headers["location"]
    # Portal-Kunde hat keinen Zugriff auf die Mitarbeiterseite
    r = KUNDE_A.get(f"/members/{AID}/training")
    assert r.status_code in (302, 303, 401, 403)


def test_alle_seiten_erreichbar():
    """Funktionstest: alle Seiten über den Testserver, Status 200, keine Tracebacks."""
    pid, tage = _vorlage_plan()
    s = _s()
    einheit_id = s.query(TrainingEinheit.id).filter(TrainingEinheit.member_id == AID,
                                                    TrainingEinheit.saetze.any()).first()[0]
    s.close()
    urls = ["/portal/training", "/portal/training/", "/portal/training/verlauf", f"/portal/training/plan/{pid}",
            f"/portal/training/einheit/{einheit_id}", f"/portal/training/uebung/{_uebung_id('Kniebeuge (Langhantel)')}"]
    for tag_id, _, eintraege in tage:
        urls += [f"/portal/training/tag/{tag_id}/start", f"/portal/training/tag/{tag_id}/uebungen"]
        urls += [f"/portal/training/uebung/{u}" for _, u, _ in eintraege]
    for url in urls:
        r = KUNDE_A.get(url)
        assert r.status_code == 200, (url, r.status_code)
        _keine_fehlerseite(r)
        assert "ß" not in r.text, url
        assert 'aria-current="page"' in r.text and "/portal/training" in r.text
    # Leerer Zustand bei einem neuen Kunden mit Handlungsaufforderung
    s = _s()
    neu = Member(vorname="Neu", nachname="Kunde", kundennummer="TR3")
    s.add(neu)
    s.commit()
    roh = sitzung_starten(s, neu.id, "Test")
    s.close()
    c = _Client(roh)
    for url, text in (("/portal/training", "Ersten Plan erstellen"), ("/portal/training/verlauf", "Noch keine Trainings")):
        r = c.get(url)
        assert r.status_code == 200 and text in r.text, url
    # Rückmeldung nach dem Speichern wird einmal angezeigt
    r = c.post("/portal/training/plaene", {"name": ""})
    assert r.status_code == 303
    # Cookie manuell weitergeben (Client folgt keinen Redirects)
    msg = re.search(r"bl_training_msg=([^;]+)", r.headers.get("set-cookie", ""))
    assert msg
    c.portal_cookie = f"{roh}; bl_training_msg={msg.group(1)}"
    r = c.get("/portal/training")
    assert "Bitte geben Sie einen Namen" in r.text


if __name__ == "__main__":
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_")]
    fehler = 0
    for name, fn in tests:
        try:
            fn()
            print(f"ok    {name}")
        except Exception as e:  # noqa: BLE001
            import traceback
            fehler += 1
            print(f"FEHLER {name}: {e!r}")
            traceback.print_exc()
    print(f"\n{len(tests) - fehler}/{len(tests)} bestanden")
    sys.exit(1 if fehler else 0)
