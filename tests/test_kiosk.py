"""Tests Kiosk: Zugang nur angemeldet oder auf freigeschaltetem Gerät, Fotos
geschützt, Ampel nur mit fälligen Rechnungen, Doppelscan, roter Scan, Empfang.

Läuft mit pytest oder ohne:  .venv\\Scripts\\python tests\\test_kiosk.py
Arbeitet in einem temporären Datenordner – nie mit den echten Datenbanken.
"""
import glob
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
from datetime import datetime, timedelta

_TMP = tempfile.mkdtemp(prefix="bl-kiosk-test-")
for _k in ("BODYLINE_DATA_DIR", "BODYLINE_UPLOADS_DIR", "BODYLINE_BACKUPS_DIR"):
    os.environ[_k] = os.path.join(_TMP, _k.split("_")[1].lower())
    os.makedirs(os.environ[_k], exist_ok=True)
os.environ["SMTP_HOST"] = ""
os.environ["BODYLINE_ADMIN_PASSWORT"] = "Test-Buero-Kennwort-7"
os.environ["BODYLINE_EMPFANG_PASSWORT"] = "Test-Theke-Kennwort-7"
_PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _PROJ)

import uvicorn  # noqa: E402

import app.main  # noqa: E402
from app import auth, config  # noqa: E402
from app.database import SessionLocal, engine  # noqa: E402
from app.models.member import Member  # noqa: E402
from app.models.user import LoginVersuch, User  # noqa: E402
from app.security import CSRF_COOKIE, token_fuer  # noqa: E402

assert "bl-kiosk-test-" in str(engine.url), engine.url

ADMIN_PW = "Test-Buero-Kennwort-7"
THEKE_PW = "Test-Theke-Kennwort-7"


class _Antwort:
    def __init__(self, status, headers, content):
        self.status_code, self.content = status, content
        self.headers = {k.lower(): v for k, v in headers.items()}

    @property
    def text(self):
        return self.content.decode("utf-8", "replace")


class _KeinRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


class _Client:
    """HTTP-Client ohne httpx. auto_csrf=False: Token nur, wenn der Test es mitgibt."""

    def __init__(self, auto_csrf=True):
        self.auto_csrf = auto_csrf
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), _KeinRedirect)

    def cookie(self, name):
        return next((c.value for c in self.jar if c.name == name), None)

    def token(self):
        if not self.cookie(CSRF_COOKIE):
            self.get("/auth/login")
        return token_fuer(self.cookie(CSRF_COOKIE))

    def req(self, method, url, data=None, headers=None, multipart=False):
        h, body = dict(headers or {}), None
        if data is not None and multipart:
            grenze = uuid.uuid4().hex
            body = b"".join(f'--{grenze}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                            for k, v in data.items()) + f"--{grenze}--\r\n".encode()
            h["Content-Type"] = f"multipart/form-data; boundary={grenze}"
        elif data is not None:
            body = urllib.parse.urlencode(data).encode()
            h["Content-Type"] = "application/x-www-form-urlencoded"
        if method != "GET" and self.auto_csrf and "X-CSRF-Token" not in h:
            h["X-CSRF-Token"] = self.token()
        r = urllib.request.Request(_BASE + url, data=body, headers=h, method=method)
        try:
            with self.opener.open(r, timeout=60) as resp:
                return _Antwort(resp.status, dict(resp.headers), resp.read())
        except urllib.error.HTTPError as e:
            return _Antwort(e.code, dict(e.headers), e.read())

    def get(self, url, **kw):
        return self.req("GET", url, **kw)

    def post(self, url, data=None, **kw):
        return self.req("POST", url, data if data is not None else {}, **kw)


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


def _s():
    return SessionLocal()


def _login(user="empfang", pw=THEKE_PW):
    c = _Client()
    r = c.post("/auth/login", data={"username": user, "password": pw})
    assert r.status_code == 302, (r.status_code, r.text[:300])
    return c


def _feld_token(html):
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert m, "kein csrf_token-Feld"
    return m.group(1)


def _benutzer(name, pw, rolle=1, muss=False):
    s = _s()
    try:
        u = s.query(User).filter(User.username == name).first() or User(username=name, role=rolle)
        u.password_hash, u.is_active, u.muss_passwort_aendern = auth.hash_password(pw), True, muss
        s.add(u)
        s.commit()
    finally:
        s.close()


def _versuche_loeschen():
    s = _s()
    try:
        s.query(LoginVersuch).delete()
        s.commit()
    finally:
        s.close()




import json  # noqa: E402
from datetime import date  # noqa: E402

from app.models.checkin import CheckIn  # noqa: E402
from app.models.contract import ContractType, MemberContract  # noqa: E402
from app.models.invoice import Invoice  # noqa: E402
from app.models.user import KioskGeraet  # noqa: E402
from app.services import portal_auth as pa  # noqa: E402

_ZAEHLER = [0]


def _mitglied(rechnung=None, punktekarte=False, vertrag=True, vorname="Anna", nachname="Muster"):
    """Mitglied mit gültigem Vertrag; rechnung = dict(total, paid, due, status)."""
    _ZAEHLER[0] += 1
    s = _s()
    try:
        m = Member(vorname=vorname, nachname=nachname, kundennummer=f"K{_ZAEHLER[0]:04d}")
        s.add(m)
        s.flush()
        if vertrag:
            ct = ContractType(name=f"Typ {_ZAEHLER[0]}", price=100, duration_months=12,
                              is_punktekarte=punktekarte, punkte_total=10 if punktekarte else None)
            s.add(ct)
            s.flush()
            s.add(MemberContract(member_id=m.id, contract_type_id=ct.id,
                                 start_date=date.today() - timedelta(days=10),
                                 end_date=date.today() + timedelta(days=300),
                                 punkte_verbleibend=10 if punktekarte else None))
        if rechnung:
            s.add(Invoice(member_id=m.id, invoice_nr=f"T-{_ZAEHLER[0]}", date=date.today(), items=[],
                          total=rechnung["total"], paid_amount=rechnung.get("paid", 0.0),
                          due_date=rechnung.get("due"), status=rechnung.get("status", "sent")))
        s.commit()
        return m.id, m.kundennummer
    finally:
        s.close()


def _kiosk_geraet():
    c = _login()
    r = c.post("/checkin/geraet/freischalten", data={"name": "Eingang Test"})
    assert r.status_code == 303 and r.headers["location"] == "/checkin/terminal"
    assert c.cookie("bl_kiosk") and not c.cookie(auth.SESSION_COOKIE)   # Mitarbeiter abgemeldet
    return c


def _scan(c, code):
    r = c.post("/checkin/scan", data={"barcode": code})
    assert r.status_code == 200, (r.status_code, r.text[:200])
    return json.loads(r.text)


def _offene_checkins(mid):
    s = _s()
    try:
        return s.query(CheckIn).filter(CheckIn.member_id == mid, CheckIn.checkout_time.is_(None)).all()
    finally:
        s.close()


# ── Zugang ───────────────────────────────────────────────────────────────────
def test_ohne_anmeldung_kein_kiosk_und_keine_daten():
    c = _Client()
    r = c.get("/checkin/terminal")
    assert r.status_code == 401 and "nicht freigeschaltet" in r.text and "barcode-input" not in r.text
    for url in ("/checkin/present-list-api", "/checkin/present-count"):
        assert c.get(url).status_code == 401, url
    assert c.post("/checkin/scan", data={"barcode": "K0001"}).status_code == 401
    assert c.post("/checkin/scan-by-name", data={"member_id": "1"}).status_code in (404, 405)
    assert c.get("/members/api/search?q=Muster").status_code == 303     # → Login


def test_geraet_freischalten_und_sperren():
    mid, knr = _mitglied()
    k = _kiosk_geraet()
    seite = k.get("/checkin/terminal")
    assert seite.status_code == 200 and "barcode-input" in seite.text and "Gerät freischalten" not in seite.text
    assert _scan(k, knr)["status"] == "green"
    # Das Kiosk-Gerät kommt nicht ins ERP
    assert k.get("/dashboard").status_code == 302
    assert k.get("/members/api/search?q=Muster").status_code == 303
    # Büro sperrt das Gerät → Kiosk aus
    b = _login("admin", ADMIN_PW)
    s = _s()
    gid = s.query(KioskGeraet).filter(KioskGeraet.name == "Eingang Test", KioskGeraet.aktiv == True)\
        .order_by(KioskGeraet.id.desc()).first().id  # noqa: E712
    s.close()
    assert "Eingang Test" in b.get("/system/").text
    assert _login().post(f"/checkin/geraet/{gid}/sperren").status_code == 403    # Empfang darf nicht
    assert b.post(f"/checkin/geraet/{gid}/sperren").status_code == 303
    assert k.post("/checkin/scan", data={"barcode": knr}).status_code == 401
    assert k.get("/checkin/terminal").status_code == 401


def test_angemeldeter_empfang_sieht_freischalt_hinweis():
    seite = _login().get("/checkin/terminal").text
    assert "Gerät freischalten" in seite and "Zur App" in seite
    assert "Halten Sie Ihren Ausweis" in seite and "deinen Ausweis" not in seite


def test_terminal_konto_landet_am_kiosk():
    _benutzer("kiosk1", "Kiosk-Konto-Kennwort-9", rolle=0)
    c = _Client()
    r = c.post("/auth/login", data={"username": "kiosk1", "password": "Kiosk-Konto-Kennwort-9"})
    assert r.status_code == 302 and r.headers["location"] == "/checkin/terminal"
    r = c.get("/dashboard")
    assert r.status_code == 302 and r.headers["location"] == "/checkin/terminal"
    seite = c.get("/checkin/terminal").text
    assert "Zur App" not in seite and "Gerät freischalten" in seite
    mid, knr = _mitglied()
    assert _scan(c, knr)["action"] == "checkin"


# ── Fotos ────────────────────────────────────────────────────────────────────
def test_fotos_nur_mit_zugang():
    ordner = os.path.join(config.UPLOADS_DIR, "photos")
    os.makedirs(ordner, exist_ok=True)
    with open(os.path.join(ordner, "abc123.jpg"), "wb") as f:
        f.write(b"\xff\xd8\xff\xe0FOTO")
    assert _Client().get("/uploads/photos/abc123.jpg").status_code == 401
    r = _login().get("/uploads/photos/abc123.jpg")
    assert r.status_code == 200 and r.content.endswith(b"FOTO") and "private" in r.headers["cache-control"]
    assert _kiosk_geraet().get("/uploads/photos/abc123.jpg").status_code == 200
    assert _login().get("/uploads/photos/..%2F..%2Fdata%2F.secret_key").status_code == 404
    assert _login().get("/uploads/documents/x.pdf").status_code == 404
    # Kunde im Portal: nur das eigene Foto
    s = _s()
    m = Member(vorname="Foto", nachname="Kunde", kundennummer="FOTO1", photo_path="uploads/photos/abc123.jpg")
    s.add(m)
    s.commit()
    roh = pa.sitzung_starten(s, m.id, "Test")
    s.close()
    k = _Client()
    k.jar.set_cookie(http.cookiejar.Cookie(0, pa.COOKIE, roh, None, False, "127.0.0.1", False, False, "/portal",
                                           True, False, None, False, None, None, {}))
    assert k.get("/uploads/photos/abc123.jpg").status_code == 401
    r = k.get("/portal/foto")
    assert r.status_code == 200 and r.content.endswith(b"FOTO")
    assert 'src="/portal/foto"' in k.get("/portal/").text


# ── Ampel und Scans ──────────────────────────────────────────────────────────
def test_nur_faellige_rechnungen_sperren():
    k = _kiosk_geraet()
    heute = date.today()
    # Rate erst in 30 Tagen fällig → grün
    mid, knr = _mitglied({"total": 100, "due": heute + timedelta(days=30)})
    d = _scan(k, knr)
    assert d["status"] == "green" and d["action"] == "checkin", d
    # Fälligkeit vorbei → rot, kein Betrag auf dem Bildschirm, kein Check-in
    mid, knr = _mitglied({"total": 1234.5, "due": heute - timedelta(days=1)})
    d = _scan(k, knr)
    assert d["status"] == "red" and d["action"] == "abgewiesen" and d["offene_rechnung"], d
    assert "Offene Rechnung" in d["messages"] and not any("CHF" in m or "1234" in m for m in d["messages"])
    assert "open_amount" not in d and _offene_checkins(mid) == []
    # Fällig heute → noch grün
    mid, knr = _mitglied({"total": 50, "due": heute})
    assert _scan(k, knr)["status"] == "green"
    # Gemahnt (overdue) sperrt immer, ohne Datum ebenso
    mid, knr = _mitglied({"total": 50, "due": heute + timedelta(days=5), "status": "overdue"})
    assert _scan(k, knr)["status"] == "red"
    mid, knr = _mitglied({"total": 50, "due": None})
    assert _scan(k, knr)["status"] == "red"
    # Float-Rest (1.37 + 48.73 = 50.0999…) sperrt niemanden
    mid, knr = _mitglied({"total": 50.10, "paid": 1.37 + 48.73, "due": heute - timedelta(days=3),
                          "status": "partial"})
    assert _scan(k, knr)["status"] == "green"


def test_roter_scan_zieht_keinen_punkt_ab():
    k = _kiosk_geraet()
    mid, knr = _mitglied({"total": 20, "due": date.today() - timedelta(days=2)}, punktekarte=True)
    d = _scan(k, knr)
    assert d["status"] == "red" and d["action"] == "abgewiesen"
    s = _s()
    v = s.query(MemberContract).filter(MemberContract.member_id == mid).one()
    assert v.punkte_verbleibend == 10
    s.close()
    # grüne Punktekarte: genau ein Punkt
    mid, knr = _mitglied(punktekarte=True)
    d = _scan(k, knr)
    assert d["status"] == "green" and d["punkte_verbleibend"] == 9 and "9 Eintritte verbleibend" in d["messages"]


def test_doppelscan_und_auschecken():
    k = _kiosk_geraet()
    mid, knr = _mitglied()
    assert _scan(k, knr)["action"] == "checkin"
    d = _scan(k, knr)
    assert d["action"] == "bereits" and d["status"] == "green" and len(_offene_checkins(mid)) == 1
    alt, config.KIOSK_DOPPELSCAN_SEK = config.KIOSK_DOPPELSCAN_SEK, 0
    try:
        d = _scan(k, knr)
        assert d["action"] == "checkout" and d["status"] == "green" and _offene_checkins(mid) == []
    finally:
        config.KIOSK_DOPPELSCAN_SEK = alt


def test_keine_nackte_id_aber_gedruckter_barcode():
    k = _kiosk_geraet()
    mid, knr = _mitglied()
    assert _scan(k, str(mid))["message"] == "Mitglied nicht gefunden"
    d = _scan(k, f"BL{mid:06d}")
    assert d["member_id"] == mid and d["action"] == "checkin"


def test_anwesenheitsliste_nur_kurzname():
    k = _kiosk_geraet()
    mid, knr = _mitglied(vorname="Zora", nachname="Zwicky")
    _scan(k, knr)
    liste = json.loads(k.get("/checkin/present-list-api").text)
    eintrag = next(e for e in liste if e["name"].startswith("Zora"))
    assert eintrag == {"name": "Zora Z.", "duration": eintrag["duration"]}
    assert not any("Zwicky" in e["name"] for e in liste)


# ── Empfang ──────────────────────────────────────────────────────────────────
def test_empfang_checkt_manuell_ein_auch_bei_rot():
    mid, knr = _mitglied({"total": 80, "due": date.today() - timedelta(days=9)})
    e = _login()
    seite = e.get(f"/members/{mid}").text
    assert f'action="/checkin/manuell/{mid}"' in seite and "trotzdem einchecken" in seite
    r = e.post(f"/checkin/manuell/{mid}")
    assert r.status_code == 303 and r.headers["location"] == f"/members/{mid}?checkin=ein"
    offen = _offene_checkins(mid)
    assert len(offen) == 1 and offen[0].method == "empfang" and "trotz rot" in offen[0].notes
    assert "Eingecheckt." in e.get(f"/members/{mid}?checkin=ein").text
    assert "Auschecken" in e.get(f"/members/{mid}").text
    r = e.post(f"/checkin/manuell/{mid}")
    assert r.headers["location"].endswith("checkin=aus") and _offene_checkins(mid) == []
    # Kiosk-Gerät darf das nicht
    assert _kiosk_geraet().post(f"/checkin/manuell/{mid}").status_code == 303   # → Login


def test_dashboard_zaehlt_nur_faellige():
    seite = _login().get("/dashboard").text
    assert "fällige Rechnung" in seite


if __name__ == "__main__":
    tests = [(n, f) for n, f in list(globals().items()) if n.startswith("test_") and callable(f)]
    ok = 0
    for name, fn in tests:
        try:
            fn()
            print(f"ok    {name}")
            ok += 1
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            print(f"FEHLER {name}: {e!r}")
    print(f"\n{ok}/{len(tests)} bestanden")
    sys.exit(0 if ok == len(tests) else 1)
