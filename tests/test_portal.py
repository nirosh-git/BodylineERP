"""Tests Kundenportal: Login ohne Passwort, Gerätesitzung, QR-Ausweis am Kiosk,
Profil/Daten ergänzen, Einladung vom Empfang, Bestellungen (freie Menge),
Abo-Änderungen, Zugriffsschutz, PWA-Dateien.

Läuft mit pytest oder ohne:  .venv\\Scripts\\python tests\\test_portal.py
Arbeitet in einem temporären Datenordner – nie mit den echten Datenbanken.
E-Mails werden nicht versendet, sondern im Test abgefangen.
"""
import http.cookiejar
import os
import re
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date, datetime, timedelta

_TMP = tempfile.mkdtemp(prefix="bl-portal-test-")
for _k in ("BODYLINE_DATA_DIR", "BODYLINE_UPLOADS_DIR", "BODYLINE_BACKUPS_DIR"):
    os.environ[_k] = os.path.join(_TMP, _k.split("_")[1].lower())
    os.makedirs(os.environ[_k], exist_ok=True)
os.environ["SMTP_HOST"] = ""
os.environ["BODYLINE_ADMIN_PASSWORT"] = "Test-Buero-Kennwort-7"
os.environ["BODYLINE_EMPFANG_PASSWORT"] = "Test-Theke-Kennwort-7"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import uvicorn  # noqa: E402

import app.main  # noqa: E402
from app import config  # noqa: E402
from app.database import SessionLocal, engine  # noqa: E402
from app.models.checkin import CheckIn  # noqa: E402
from app.models.contract import ContractType, MemberContract  # noqa: E402
from app.models.invoice import Invoice  # noqa: E402
from app.models.member import Member  # noqa: E402
from app.models.portal import PortalAenderung, PortalAnfrage, PortalSitzung, PortalToken  # noqa: E402
from app.services import mailversand  # noqa: E402
from app.services import portal_auth as pa  # noqa: E402

assert "bl-portal-test-" in str(engine.url), engine.url

POST_MAILS = []


def _mail_abfangen(an, betreff, text, html=None):
    POST_MAILS.append({"an": an, "betreff": betreff, "text": text})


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

    def __init__(self):
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), _KeinRedirect)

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

    def _req(self, method, url, data=None, files=None):
        headers, body = {}, None
        if files is not None:
            grenze = uuid.uuid4().hex
            teile = []
            for k, v in (data or {}).items():
                teile.append(f'--{grenze}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
            for feld, (name, inhalt, typ) in files:
                teile.append(f'--{grenze}\r\nContent-Disposition: form-data; name="{feld}"; filename="{name}"\r\n'
                             f'Content-Type: {typ}\r\n\r\n'.encode() + inhalt + b"\r\n")
            body = b"".join(teile) + f"--{grenze}--\r\n".encode()
            headers["Content-Type"] = f"multipart/form-data; boundary={grenze}"
        elif data is not None:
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

    def get(self, url, **_):
        return self._req("GET", url)

    def post(self, url, data=None, files=None, **_):
        return self._req("POST", url, data if data is not None or files is not None else {}, files)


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


def _client(user="empfang", pw="Test-Theke-Kennwort-7"):
    c = _Client()
    r = c.post("/auth/login", data={"username": user, "password": pw})
    assert r.status_code in (302, 303), (r.status_code, r.text[:300])
    return c



def _anon():
    return _Client()


_db = SessionLocal()
_A = Member(vorname="Anna", nachname="Muster", kundennummer="P1", email="anna@example.org", plz="3550", ort="Langnau")
_B = Member(vorname="Beat", nachname="Fremd", kundennummer="P2", email="beat@example.org")
_F1 = Member(vorname="Eva", nachname="Familie", kundennummer="P3", email="familie@example.org")
_F2 = Member(vorname="Max", nachname="Familie", kundennummer="P4", email=" Familie@Example.org ")
_db.add_all([_A, _B, _F1, _F2])
_db.flush()
_ABO = ContractType(name="Jahresabo Fitness", price=780, duration_months=12, im_portal=True, tarif595_art="fitness")
_KARTE = ContractType(name="Stempelkarte frei", price=0, duration_months=12, is_abo=False, is_punktekarte=True,
                      punkte_total=10, im_portal=True, menge_frei=True, preis_pro_einheit=12, menge_min=5, menge_max=30)
_GEHEIM = ContractType(name="Nicht im Portal", price=50, duration_months=1, im_portal=False)
_db.add_all([_ABO, _KARTE, _GEHEIM])
_db.flush()
_VA = MemberContract(member_id=_A.id, contract_type_id=_ABO.id, start_date=date.today() - timedelta(days=30),
                     end_date=date.today() + timedelta(days=300))
_db.add(_VA)
_INV_A = Invoice(member_id=_A.id, invoice_nr="2026-9001", date=date.today(), due_date=date.today() + timedelta(days=30),
                 items=[{"description": "Jahresabo", "quantity": 1, "unit_price": 780, "vat_rate": 8.1, "total": 780}],
                 subtotal=721.55, vat_amount=58.45, total=780, status="sent")
_INV_B = Invoice(member_id=_B.id, invoice_nr="2026-9002", date=date.today(), items=[], total=10, status="sent")
_INV_ENTWURF = Invoice(member_id=_A.id, invoice_nr="2026-9003", date=date.today(), items=[], total=5, status="draft")
_db.add_all([_INV_A, _INV_B, _INV_ENTWURF])
_db.commit()
AID, BID, F1, F2, VA = _A.id, _B.id, _F1.id, _F2.id, _VA.id
ABO, KARTE, GEHEIM = _ABO.id, _KARTE.id, _GEHEIM.id
INV_A, INV_B, INV_E = _INV_A.id, _INV_B.id, _INV_ENTWURF.id


def _mit_mail(fn):
    def wrapper():
        alt_host, alt_senden = config.SMTP_HOST, mailversand.senden
        config.SMTP_HOST, mailversand.senden = "smtp.test", _mail_abfangen
        POST_MAILS.clear()
        try:
            fn()
        finally:
            config.SMTP_HOST, mailversand.senden = alt_host, alt_senden
    wrapper.__name__ = fn.__name__
    return wrapper


def _login_code(email):
    c = _anon()
    r = c.post("/portal/login", data={"email": email})
    assert r.status_code == 303 and r.headers["location"].startswith("/portal/code"), (r.status_code, r.text[:200])
    mail = POST_MAILS[-1]
    code = re.search(r"\b(\d{6})\b", mail["text"]).group(1)
    link = re.search(r"(/portal/l/[A-Za-z0-9_-]+)", mail["text"]).group(1)
    return c, code, link


def _eingeloggt(member_id):
    s = SessionLocal()
    try:
        roh = pa.sitzung_starten(s, member_id, "Test iPhone Safari")
    finally:
        s.close()
    c = _anon()
    ck = http.cookiejar.Cookie(0, pa.COOKIE, roh, None, False, "127.0.0.1", False, False, "/portal", True,
                               False, None, False, None, None, {})
    for h in c.opener.handlers:
        if isinstance(h, urllib.request.HTTPCookieProcessor):
            h.cookiejar.set_cookie(ck)
    return c


# ── Anmeldung ────────────────────────────────────────────────────────────────
def test_ohne_smtp_hinweis_auf_qr_am_empfang():
    r = _anon().post("/portal/login", data={"email": "anna@example.org"})
    assert r.status_code == 200 and "QR-Code" in r.text


@_mit_mail
def test_login_mit_code():
    c, code, _ = _login_code("ANNA@example.org ")
    assert POST_MAILS[-1]["an"] == "anna@example.org"
    falsch = "000000" if code != "000000" else "111111"
    r = c.post("/portal/code", data={"email": "anna@example.org", "code": falsch})
    assert r.status_code == 400 and "stimmt nicht" in r.text
    r = c.post("/portal/code", data={"email": "anna@example.org", "code": code})
    assert r.status_code == 303 and r.headers["location"] == "/portal/"
    assert "bl_portal=" in r.headers.get("set-cookie", "") and "HttpOnly" in r.headers["set-cookie"]
    r = c.get("/portal/")
    assert r.status_code == 200 and "Anna" in r.text
    # Code ist verbraucht
    r = _anon().post("/portal/code", data={"email": "anna@example.org", "code": code})
    assert r.status_code == 400


@_mit_mail
def test_unbekannte_adresse_gleiche_antwort_ohne_mail():
    r = _anon().post("/portal/login", data={"email": "niemand@example.org"})
    assert r.status_code == 303 and r.headers["location"].startswith("/portal/code")
    assert POST_MAILS == []


@_mit_mail
def test_magic_link_bestaetigen_und_einmalig():
    c, _, link = _login_code("anna@example.org")
    r = c.get(link)
    assert r.status_code == 200 and "Weiter" in r.text      # GET verbraucht nichts (Mail-Scanner)
    r = c.post(link)
    assert r.status_code == 303
    assert c.get("/portal/ausweis").status_code == 200
    assert _anon().post(link).status_code == 410


@_mit_mail
def test_zu_viele_falsche_codes_sperren():
    c, code, _ = _login_code("beat@example.org")
    falsch = "000000" if code != "000000" else "111111"
    for _ in range(pa.MAX_CODE_VERSUCHE):
        c.post("/portal/code", data={"email": "beat@example.org", "code": falsch})
    r = c.post("/portal/code", data={"email": "beat@example.org", "code": code})
    assert r.status_code == 400 and "Zu viele" in r.text


@_mit_mail
def test_familie_mit_gleicher_email_waehlt_person():
    c, code, _ = _login_code("familie@example.org")
    assert POST_MAILS[-1]["text"].count("/portal/l/") == 2
    r = c.post("/portal/code", data={"email": "familie@example.org", "code": code})
    assert r.status_code == 200 and "Eva Familie" in r.text and "Max Familie" in r.text
    wahl = re.search(r'name="wahl" value="([^"]+)"', r.text).group(1)
    tid = re.findall(r'name="token_id" value="(\d+)"', r.text)[1]
    r = c.post("/portal/wahl", data={"wahl": wahl, "token_id": tid})
    assert r.status_code == 303
    assert "Max" in c.get("/portal/").text


@_mit_mail
def test_anfragen_begrenzt():
    for _ in range(pa.MAX_ANFRAGEN_EMAIL_STUNDE):
        _anon().post("/portal/login", data={"email": "familie@example.org"})
    r = _anon().post("/portal/login", data={"email": "familie@example.org"})
    assert r.status_code == 429


def test_ohne_login_umleitung():
    for url in ("/portal/", "/portal/ausweis", "/portal/dokumente", "/portal/profil", f"/portal/rechnungen/{INV_A}.pdf"):
        r = _anon().get(url)
        assert r.status_code == 303 and r.headers["location"] == "/portal/login", url


def test_abmelden_beendet_sitzung():
    c = _eingeloggt(AID)
    assert c.get("/portal/").status_code == 200
    assert c.post("/portal/logout").status_code == 303
    assert c.get("/portal/").status_code == 303


# ── Inhalte und Zugriffsschutz ───────────────────────────────────────────────
def test_seiten_und_dokumente():
    c = _eingeloggt(AID)
    for url in ("/portal/", "/portal/ausweis", "/portal/dokumente", "/portal/profil", "/portal/besuche",
                "/portal/angebote", "/portal/anfragen", f"/portal/abo/{VA}/aenderung", f"/portal/bestellen/{ABO}"):
        r = c.get(url)
        assert r.status_code == 200, (url, r.status_code, r.text[:300])
    html = c.get("/portal/dokumente").text
    assert "2026-9001" in html and "2026-9002" not in html and "2026-9003" not in html
    r = c.get(f"/portal/rechnungen/{INV_A}.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and "no-store" in r.headers["cache-control"]
    assert c.get(f"/portal/rechnungen/{INV_B}.pdf").status_code == 404
    assert c.get(f"/portal/rechnungen/{INV_E}.pdf").status_code == 404
    assert c.get(f"/portal/abo/{VA}/aenderung").status_code == 200
    assert _eingeloggt(BID).get(f"/portal/abo/{VA}/aenderung").status_code == 404
    assert c.get(f"/portal/bestellen/{GEHEIM}").status_code == 404
    assert "Nicht im Portal" not in c.get("/portal/angebote").text


def test_rechnungs_pdfs_nicht_mehr_oeffentlich():
    from app.services.pdf_service import PDF_DIR
    assert "static" not in os.path.normpath(PDF_DIR).split(os.sep)
    assert _anon().get("/static/pdfs/rechnung_2026-9001.pdf").status_code == 404


def test_pwa_dateien():
    c = _anon()
    r = c.get("/portal/manifest.webmanifest")
    assert r.status_code == 200 and '"display": "standalone"' in r.text
    r = c.get("/portal/sw.js")
    assert r.status_code == 200 and "addEventListener" in r.text
    assert c.get("/static/portal/icon-512.png").status_code == 200


# ── QR-Ausweis am Kiosk ──────────────────────────────────────────────────────
def test_qr_ausweis_checkin_und_ersetzen():
    import json
    s = SessionLocal()
    m = s.get(Member, AID)
    qr = pa.qr_inhalt(m)
    s.close()
    assert pa.qr_lesen(qr) is not None and pa.qr_lesen(qr[:-1] + ("A" if qr[-1] != "A" else "B")) is None
    assert pa.qr_lesen(qr.replace(".", "-").lower()) is not None   # Scanner-Tastaturlayout
    kiosk = _client()   # Gerät freischalten: danach Kiosk ohne Mitarbeiter-Anmeldung
    assert kiosk.post("/checkin/geraet/freischalten", data={"name": "Test"}).status_code == 303
    r = kiosk.post("/checkin/scan", data={"barcode": qr})
    d = json.loads(r.text)
    # Rechnung erst in 30 Tagen fällig → grün, eingecheckt
    assert d["member_id"] == AID and d["action"] == "checkin" and d["status"] == "green", d
    r = kiosk.post("/checkin/scan", data={"barcode": qr})
    assert json.loads(r.text)["action"] == "bereits"     # Doppelscan checkt nicht gleich aus
    alt, config.KIOSK_DOPPELSCAN_SEK = config.KIOSK_DOPPELSCAN_SEK, 0
    try:
        r = kiosk.post("/checkin/scan", data={"barcode": qr})
        assert json.loads(r.text)["action"] == "checkout"
    finally:
        config.KIOSK_DOPPELSCAN_SEK = alt
    staff = _client()
    assert staff.post(f"/members/{AID}/portal/qr-ersetzen").status_code == 303
    d = json.loads(kiosk.post("/checkin/scan", data={"barcode": qr}).text)
    assert d["status"] == "red" and "ersetzt" in d["message"]
    d = json.loads(kiosk.post("/checkin/scan", data={"barcode": "BL1.1.1.FALSCH"}).text)
    assert d["status"] == "red"
    assert "<svg" in _eingeloggt(AID).get("/portal/ausweis").text


# ── Profil / Einladung ───────────────────────────────────────────────────────
def test_profil_daten_ergaenzen_und_protokoll():
    c = _eingeloggt(AID)
    r = c.post("/portal/profil", data={"krankenkasse": "Helsana", "versicherten_nr": "12345",
                                       "ahv_nr": "756.1234.5678.00", "geburtsdatum": "1985-04-02"})
    assert r.status_code == 400 and "AHV" in r.text
    r = c.post("/portal/profil", data={"anrede": "Frau", "strasse": "Dorfstrasse", "hausnr": "5", "plz": "3550",
                                       "ort": "Langnau", "krankenkasse": "Helsana", "versicherten_nr": "12345",
                                       "ahv_nr": "7561234567897", "geburtsdatum": "1985-04-02", "geschlecht": "female"})
    assert r.status_code == 303, r.text[:500]
    s = SessionLocal()
    m = s.get(Member, AID)
    assert m.krankenkasse == "Helsana" and m.krankenkasse_gln and m.ahv_nr == "756.1234.5678.97"
    assert m.geburtsdatum == date(1985, 4, 2) and m.email == "anna@example.org"
    felder = {a.feld for a in s.query(PortalAenderung).filter(PortalAenderung.member_id == AID)}
    s.close()
    assert {"krankenkasse", "versicherten_nr", "ahv_nr", "geburtsdatum"} <= felder
    staff = _client()
    assert "Vom Kunden geändert" in staff.get(f"/members/{AID}").text


def test_einladung_vom_empfang():
    staff = _client()
    r = staff.post(f"/members/{BID}/portal/einladen")
    assert r.status_code == 200 and "/portal/l/" in r.text and "<svg" in r.text
    link = re.search(r'value="https?://[^"]+(/portal/l/[^"]+)"', r.text).group(1)
    c = _anon()
    assert "Krankenkasse" in c.get(link).text
    r = c.post(link)
    assert r.status_code == 303 and r.headers["location"] == "/portal/profil?ergaenzen=1"
    assert c.get("/portal/profil?ergaenzen=1").status_code == 200
    r = staff.post(f"/members/{BID}/portal/qr")
    assert r.status_code == 200 and "10 Minuten" in r.text
    assert _anon().post(f"/members/{BID}/portal/einladen").status_code == 303   # ohne Login


@_mit_mail
def test_einladung_per_email():
    staff = _client()
    r = staff.post(f"/members/{BID}/portal/einladen")
    assert r.status_code == 200 and "gesendet" in r.text
    assert POST_MAILS[-1]["an"] == "beat@example.org" and "/portal/l/" in POST_MAILS[-1]["text"]


# ── Bestellung und Änderungen ────────────────────────────────────────────────
def test_bestellung_freie_menge_und_uebernahme():
    c = _eingeloggt(AID)
    r = c.post(f"/portal/bestellen/{KARTE}", data={"menge": "3", "zahlungsart": "rechnung"})
    assert r.status_code == 400 and "zwischen 5 und 30" in r.text
    r = c.post(f"/portal/bestellen/{KARTE}", data={"menge": "12", "zahlungsart": "empfang", "nachricht": "Danke"})
    assert r.status_code == 303
    s = SessionLocal()
    a = s.query(PortalAnfrage).filter(PortalAnfrage.member_id == AID, PortalAnfrage.typ == "bestellung").order_by(PortalAnfrage.id.desc()).first()
    assert a.menge == 12 and a.preis == 144.0 and a.status == "offen"
    aid = a.id
    s.close()
    staff = _client()
    assert "Stempelkarte frei" in staff.get("/portal-anfragen").text
    r = staff.get(f"/contracts/new?anfrage_id={aid}")
    assert r.status_code == 200 and f'name="anfrage_id" value="{aid}"' in r.text
    r = staff.post("/contracts/new", data={"member_id": str(AID), "contract_type_id": str(KARTE),
                                           "start_date": date.today().isoformat(), "menge": "12", "anfrage_id": str(aid)})
    assert r.status_code == 200, r.text[:300]
    s = SessionLocal()
    v = s.query(MemberContract).filter(MemberContract.member_id == AID, MemberContract.contract_type_id == KARTE).first()
    assert v.menge == 12 and v.preis == 144.0 and v.punkte_verbleibend == 12 and v.punkte_gesamt == 12
    a = s.get(PortalAnfrage, aid)
    assert a.status == "erledigt" and a.ergebnis_contract_id == v.id
    s.close()
    assert "Erledigt" in c.get("/portal/anfragen").text


def test_timestop_anfrage_uebernehmen():
    c = _eingeloggt(AID)
    von, bis = date.today() + timedelta(days=3), date.today() + timedelta(days=20)
    r = c.post(f"/portal/abo/{VA}/aenderung", data={"art": "timestop", "von": von.isoformat(), "bis": bis.isoformat(),
                                                    "nachricht": "Ferien"})
    assert r.status_code == 303
    s = SessionLocal()
    aid = s.query(PortalAnfrage).filter(PortalAnfrage.art == "timestop").order_by(PortalAnfrage.id.desc()).first().id
    s.close()
    staff = _client()
    assert staff.post(f"/portal-anfragen/{aid}/timestop").status_code == 303
    s = SessionLocal()
    v = s.get(MemberContract, VA)
    assert v.paused_from == von and v.paused_to == bis
    assert s.get(PortalAnfrage, aid).status == "erledigt"
    s.close()
    r = c.post(f"/portal/abo/{VA}/aenderung", data={"art": "timestop", "von": bis.isoformat(), "bis": von.isoformat()})
    assert r.status_code == 400


def test_kuendigung_ablehnen_braucht_begruendung_und_zurueckziehen():
    c = _eingeloggt(AID)
    c.post(f"/portal/abo/{VA}/aenderung", data={"art": "kuendigung", "von": (date.today() + timedelta(days=60)).isoformat()})
    c.post(f"/portal/abo/{VA}/aenderung", data={"art": "sonstiges", "nachricht": "Frage zum Abo"})
    s = SessionLocal()
    k = s.query(PortalAnfrage).filter(PortalAnfrage.art == "kuendigung").order_by(PortalAnfrage.id.desc()).first().id
    o = s.query(PortalAnfrage).filter(PortalAnfrage.art == "sonstiges").order_by(PortalAnfrage.id.desc()).first().id
    s.close()
    staff = _client()
    assert staff.post(f"/portal-anfragen/{k}/ablehnen", data={"antwort": ""}).status_code == 400
    assert staff.post(f"/portal-anfragen/{k}/ablehnen", data={"antwort": "Frist: 3 Monate"}).status_code == 303
    assert c.post(f"/portal/anfragen/{o}/zurueckziehen").status_code == 303
    assert _eingeloggt(BID).post(f"/portal/anfragen/{o}/zurueckziehen").status_code == 404
    assert "Frist: 3 Monate" in c.get("/portal/anfragen").text


def test_vertragsart_formular_speichert_portalfelder():
    staff = _client("admin", "Test-Buero-Kennwort-7")
    r = staff.post("/contracts/types/new", data={
        "name": "10er Kurs Yoga", "price": "200", "duration_months": "6", "time_from": "00:00", "time_to": "23:59",
        "vat_rate": "8.1", "kategorie": "kurs", "im_portal": "on", "punkte_total": "10"})
    assert r.status_code in (302, 303), r.text[:300]
    s = SessionLocal()
    t = s.query(ContractType).filter(ContractType.name == "10er Kurs Yoga").first()
    assert t.kategorie == "kurs" and t.im_portal and t.art == "kurs" and not t.menge_frei
    s.close()
    assert "10er Kurs Yoga" in _eingeloggt(AID).get("/portal/angebote").text


if __name__ == "__main__":
    tests = [(n, f) for n, f in list(globals().items()) if n.startswith("test_") and callable(f)]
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
