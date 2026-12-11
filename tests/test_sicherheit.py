"""Tests Sicherheit: CSRF-Schutz (Token + Herkunft), Schutz-Header,
Login-Sperre nach Fehlversuchen, Passwortregeln, Standard-Passwörter.

Läuft mit pytest oder ohne:  .venv\\Scripts\\python tests\\test_sicherheit.py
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

_TMP = tempfile.mkdtemp(prefix="bl-sicherheit-test-")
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

assert "bl-sicherheit-test-" in str(engine.url), engine.url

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


# ── CSRF ─────────────────────────────────────────────────────────────────────
def test_jedes_post_formular_hat_token():
    fehlt = []
    form_re = re.compile(r"<form\b[^>]*?\bmethod\s*=\s*[\"']post[\"'][^>]*>(.{0,40})", re.I | re.S)
    for f in glob.glob(os.path.join(_PROJ, "app", "templates", "**", "*.html"), recursive=True):
        for m in form_re.finditer(open(f, encoding="utf-8").read()):
            if not m.group(1).lstrip().startswith("{{ csrf_feld() }}"):
                fehlt.append(os.path.relpath(f, _PROJ))
    assert not fehlt, fehlt


def test_post_ohne_oder_mit_falschem_token_abgewiesen():
    c = _login()
    for headers in ({"X-CSRF-Token": ""}, {"X-CSRF-Token": "falsch"}):
        roh = _Client(auto_csrf=False)
        roh.jar = c.jar
        roh.opener = c.opener
        r = roh.post("/members/new", data={"vorname": "Csrf", "nachname": "Angriff"}, headers=headers)
        assert r.status_code == 403, r.status_code
    # Formular ohne Feld und ohne Header → HTML-Seite mit Hinweis
    roh = _Client(auto_csrf=False)
    roh.jar, roh.opener = c.jar, c.opener
    r = roh.post("/members/new", data={"vorname": "Csrf", "nachname": "Angriff"})
    assert r.status_code == 403 and "Bitte noch einmal versuchen" in r.text
    s = _s()
    try:
        assert s.query(Member).filter(Member.vorname == "Csrf").count() == 0
    finally:
        s.close()


def test_token_aus_formularfeld_funktioniert_auch_multipart():
    c = _login()
    roh = _Client(auto_csrf=False)
    roh.jar, roh.opener = c.jar, c.opener
    seite = roh.get("/members/new")
    assert seite.status_code == 200
    tok = _feld_token(seite.text)
    assert tok == token_fuer(c.cookie(CSRF_COOKIE))
    r = roh.post("/members/new", data={"csrf_token": tok, "vorname": "Feld", "nachname": "Token"}, multipart=True)
    assert r.status_code in (302, 303), (r.status_code, r.text[:300])
    s = _s()
    try:
        assert s.query(Member).filter(Member.vorname == "Feld", Member.nachname == "Token").count() == 1
    finally:
        s.close()


def test_login_formular_braucht_token():
    roh = _Client(auto_csrf=False)
    r = roh.post("/auth/login", data={"username": "empfang", "password": THEKE_PW})
    assert r.status_code == 403
    tok = _feld_token(roh.get("/auth/login").text)
    r = roh.post("/auth/login", data={"csrf_token": tok, "username": "empfang", "password": THEKE_PW})
    assert r.status_code == 302 and r.headers["location"] == "/dashboard"


def test_fremde_herkunft_trotz_token_abgewiesen():
    c = _login()
    daten = {"vorname": "Fremd", "nachname": "Seite"}
    assert c.post("/members/new", data=daten, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert c.post("/members/new", data=daten, headers={"Origin": "https://boese.example"}).status_code == 403
    assert c.post("/members/new", data=daten, headers={"Origin": "null"}).status_code == 403
    assert c.post("/members/new", data=daten, headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    # Eigene Seite → erlaubt
    r = c.post("/members/new", data=daten, headers={"Sec-Fetch-Site": "same-origin", "Origin": _BASE})
    assert r.status_code in (302, 303), r.status_code
    r = c.post("/members/new", data={"vorname": "Eigen", "nachname": "Origin"}, headers={"Origin": _BASE})
    assert r.status_code in (302, 303), r.status_code


def test_vertrauenswuerdige_adresse_aus_config():
    c = _login()
    alt = config.CSRF_TRUSTED_ORIGINS
    config.CSRF_TRUSTED_ORIGINS = ["https://erp.bodyline.example"]
    try:
        r = c.post("/members/new", data={"vorname": "Proxy", "nachname": "Ok"},
                   headers={"Sec-Fetch-Site": "same-site", "Origin": "https://erp.bodyline.example"})
        assert r.status_code in (302, 303), r.status_code
    finally:
        config.CSRF_TRUSTED_ORIGINS = alt


def test_fetch_bekommt_json_fehler_und_kiosk_scan_mit_header():
    c = _Client()
    r = c.post("/checkin/scan", data={"barcode": "gibtsnicht"}, headers={"X-CSRF-Token": "falsch"})
    assert r.status_code == 403 and r.headers["content-type"].startswith("application/json")
    assert '"ok":false' in r.text.replace(" ", "")
    r = c.post("/checkin/scan", data={"barcode": "gibtsnicht"})
    assert r.status_code == 401        # gültiges Token, aber kein freigeschaltetes Gerät
    c = _login()
    r = c.post("/checkin/scan", data={"barcode": "gibtsnicht"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")
    # Kiosk-Seite liefert das Token im meta-Tag
    seite = c.get("/checkin/terminal").text
    m = re.search(r'<meta name="csrf-token" content="([^"]+)"', seite)
    assert m and m.group(1) == token_fuer(c.cookie(CSRF_COOKIE))


def test_portal_formulare_geschuetzt():
    roh = _Client(auto_csrf=False)
    seite = roh.get("/portal/login")
    assert seite.status_code == 200
    assert roh.post("/portal/login", data={"email": "x@example.org"}).status_code == 403
    r = roh.post("/portal/login", data={"email": "x@example.org", "csrf_token": _feld_token(seite.text)})
    assert r.status_code != 403, r.status_code


def test_schutz_header_und_cookie():
    c = _Client()
    r = c.get("/auth/login")
    assert r.headers["x-frame-options"] == "SAMEORIGIN"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "same-origin"
    sc = r.headers["set-cookie"]
    assert sc.startswith(CSRF_COOKIE + "=") and "HttpOnly" in sc and "SameSite=Lax" in sc
    erstes = c.cookie(CSRF_COOKIE)
    c.get("/auth/login")
    assert c.cookie(CSRF_COOKIE) == erstes, "Cookie muss gleich bleiben"
    # Statische Dateien setzen kein Cookie
    assert "set-cookie" not in _Client().get("/static/css/bodyline.css").headers


# ── Login-Sperre ─────────────────────────────────────────────────────────────
def test_sperre_nach_fehlversuchen_und_freigabe():
    _versuche_loeschen()
    _benutzer("sperrtest", "Sperr-Kennwort-1234")
    c = _Client()
    for _ in range(auth.MAX_FEHL_BENUTZER_IP):
        r = c.post("/auth/login", data={"username": "sperrtest", "password": "falsch-falsch"})
        assert r.status_code == 401 and "stimmt nicht" in r.text
    r = c.post("/auth/login", data={"username": "sperrtest", "password": "Sperr-Kennwort-1234"})
    assert r.status_code == 429 and "Zu viele Fehlversuche" in r.text
    # anderer Benutzer vom gleichen Gerät ist nicht gesperrt
    assert c.post("/auth/login", data={"username": "empfang", "password": THEKE_PW}).status_code == 302
    # 16 Minuten später wieder frei
    s = _s()
    try:
        for v in s.query(LoginVersuch).filter(LoginVersuch.username == "sperrtest"):
            v.zeit = v.zeit - timedelta(minutes=16)
        s.commit()
    finally:
        s.close()
    assert c.post("/auth/login", data={"username": "sperrtest", "password": "Sperr-Kennwort-1234"}).status_code == 302


def test_erfolg_setzt_zaehler_zurueck_und_ip_sperre():
    _versuche_loeschen()
    _benutzer("zaehler", "Zaehler-Kennwort-99")
    c = _Client()
    for _ in range(auth.MAX_FEHL_BENUTZER_IP - 1):
        c.post("/auth/login", data={"username": "zaehler", "password": "nein-nein-nein"})
    assert c.post("/auth/login", data={"username": "zaehler", "password": "Zaehler-Kennwort-99"}).status_code == 302
    for _ in range(auth.MAX_FEHL_BENUTZER_IP - 1):
        c.post("/auth/login", data={"username": "zaehler", "password": "nein-nein-nein"})
    assert c.post("/auth/login", data={"username": "zaehler", "password": "Zaehler-Kennwort-99"}).status_code == 302
    # Viele verschiedene Benutzernamen vom gleichen Gerät → ganze IP gesperrt
    _versuche_loeschen()
    for i in range(auth.MAX_FEHL_IP):
        c.post("/auth/login", data={"username": f"rate{i}", "password": "x"})
    assert c.post("/auth/login", data={"username": "zaehler", "password": "Zaehler-Kennwort-99"}).status_code == 429
    _versuche_loeschen()


def test_unbekannter_benutzer_gleiche_meldung():
    _versuche_loeschen()
    a = _Client().post("/auth/login", data={"username": "gibtsnicht", "password": "irgendwas-langes"})
    b = _Client().post("/auth/login", data={"username": "empfang", "password": "irgendwas-langes"})
    assert a.status_code == b.status_code == 401
    assert "Benutzername oder Passwort stimmt nicht." in a.text and "Benutzername oder Passwort stimmt nicht." in b.text
    _versuche_loeschen()


# ── Passwörter ───────────────────────────────────────────────────────────────
def test_passwort_regeln():
    m = auth.passwort_mangel
    assert m("kurz") and m("admin123") and m("Passwort123") and m("1234567890")
    assert m("aaaaaaaaaaaa") and m("meinname-ist-lang", "meinname")
    assert m("Bodyline123!") and m("qwertzuiop")
    assert m("Blauer-Hund-am-See-7") is None


def test_schwaches_passwort_erzwingt_wechsel_und_beendet_alte_sitzungen():
    _versuche_loeschen()
    _benutzer("schwach", "1234567890", rolle=1)
    alt = _login("schwach", "1234567890")  # zweites Gerät, bleibt bis zum Wechsel angemeldet
    c = _Client()
    r = c.post("/auth/login", data={"username": "schwach", "password": "1234567890"})
    assert r.status_code == 302 and r.headers["location"] == "/system/password"
    for url in ("/dashboard", "/members/", "/checkin/present"):
        r = c.get(url)
        assert r.status_code in (302, 303) and r.headers["location"] == "/system/password", (url, r.status_code)
    seite = c.get("/system/password")
    assert seite.status_code == 200 and "eigenes Passwort festlegen" in seite.text
    # zu schwach / gleich wie alt / falsches altes
    r = c.post("/system/password", data={"old_password": "1234567890", "new_password": "passwort123",
                                         "confirm_password": "passwort123"})
    assert r.status_code == 400 and "zu bekannt" in r.text
    r = c.post("/system/password", data={"old_password": "falsch", "new_password": "Blauer-Hund-am-See-7",
                                         "confirm_password": "Blauer-Hund-am-See-7"})
    assert r.status_code == 400 and "aktuelle Passwort stimmt nicht" in r.text
    r = c.post("/system/password", data={"old_password": "1234567890", "new_password": "Blauer-Hund-am-See-7",
                                         "confirm_password": "Blauer-Hund-am-See-7"})
    assert r.status_code == 200 and "Passwort wurde geändert" in r.text
    assert c.get("/dashboard").status_code == 200, "neue Sitzung nach dem Wechsel"
    s = _s()
    try:
        assert s.query(User).filter(User.username == "schwach").one().muss_passwort_aendern is False
    finally:
        s.close()
    r = alt.get("/dashboard")
    assert r.status_code == 302 and r.headers["location"] == "/auth/login", "alte Sitzung muss beendet sein"


def test_standard_passwort_nur_lokal():
    _versuche_loeschen()
    _benutzer("altkonto", "admin123", rolle=2)
    alt = config.NUR_LOKAL
    config.NUR_LOKAL = False
    try:
        r = _Client().post("/auth/login", data={"username": "altkonto", "password": "admin123"})
        assert r.status_code == 403 and "Standard-Passwort" in r.text
    finally:
        config.NUR_LOKAL = alt
    r = _Client().post("/auth/login", data={"username": "altkonto", "password": "admin123"})
    assert r.status_code == 302 and r.headers["location"] == "/system/password"
    _versuche_loeschen()


def test_start_markiert_und_ersetzt_standard_passwoerter():
    _benutzer("kasse", "empfang123", rolle=1)
    _benutzer("admin", "admin123", rolle=2)
    app.main._benutzer_sicherstellen()
    s = _s()
    try:
        assert s.query(User).filter(User.username == "kasse").one().muss_passwort_aendern is True
        admin = s.query(User).filter(User.username == "admin").one()
        # BODYLINE_ADMIN_PASSWORT ist gesetzt → Standard-Passwort ersetzt
        assert auth.verify_password(ADMIN_PW, admin.password_hash) and not admin.muss_passwort_aendern
    finally:
        s.close()


def test_buero_setzt_passwort_mit_regeln_und_wechselpflicht():
    _versuche_loeschen()
    buero = _login("admin", ADMIN_PW)
    r = buero.post("/system/users/new", data={"username": "neu1", "password": "kurz", "role": "1"})
    assert r.status_code == 400 and "mindestens 10 Zeichen" in r.text
    r = buero.post("/system/users/new", data={"username": "neu1", "password": "Gruene-Wiese-2026", "role": "1"})
    assert r.status_code == 302
    s = _s()
    try:
        u = s.query(User).filter(User.username == "neu1").one()
        assert u.muss_passwort_aendern is True
        uid = u.id
    finally:
        s.close()
    r = _Client().post("/auth/login", data={"username": "neu1", "password": "Gruene-Wiese-2026"})
    assert r.headers["location"] == "/system/password"
    r = buero.post(f"/system/users/{uid}/edit", data={"username": "neu1", "password": "123", "role": "1"})
    assert r.status_code == 400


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
