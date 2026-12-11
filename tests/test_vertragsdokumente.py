"""Tests unterschriebene Verträge: Upload als PDF, Fotos → PDF, Zugriff, Löschen, Backup.

Läuft mit pytest oder ohne:  .venv\\Scripts\\python tests\\test_vertragsdokumente.py
Arbeitet in einem temporären Datenordner – nie mit den echten Datenbanken.
"""
import io
import os
import sys
import tempfile
import zipfile
from datetime import date, timedelta

_TMP = tempfile.mkdtemp(prefix="bl-dok-test-")
for _k in ("BODYLINE_DATA_DIR", "BODYLINE_UPLOADS_DIR", "BODYLINE_BACKUPS_DIR"):
    os.environ[_k] = os.path.join(_TMP, _k.split("_")[1].lower())
    os.makedirs(os.environ[_k], exist_ok=True)
os.environ["BODYLINE_ADMIN_PASSWORT"] = "Test-Buero-Kennwort-7"
os.environ["BODYLINE_EMPFANG_PASSWORT"] = "Test-Theke-Kennwort-7"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import http.cookiejar  # noqa: E402
import socket  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import urllib.error  # noqa: E402
import urllib.parse  # noqa: E402
import urllib.request  # noqa: E402
import uuid  # noqa: E402

import uvicorn  # noqa: E402
from PIL import Image  # noqa: E402

import app.main  # noqa: E402
from app.database import SessionLocal, engine  # noqa: E402
from app.models.contract import ContractType, MemberContract  # noqa: E402
from app.models.dokument import VertragsDokument  # noqa: E402
from app.models.member import Member  # noqa: E402
from app.services import vertragsdokumente as vd  # noqa: E402

assert "bl-dok-test-" in str(engine.url), engine.url
assert vd.DOK_DIR.startswith(_TMP), vd.DOK_DIR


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


def _jpeg(w=1200, h=1600, farbe=(200, 200, 200)):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), farbe).save(buf, "JPEG")
    return buf.getvalue()


def _png_rgba():
    buf = io.BytesIO()
    Image.new("RGBA", (800, 600), (0, 0, 0, 0)).save(buf, "PNG")
    return buf.getvalue()


def _pdf():
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(100, 700, "Vertrag")
    c.showPage()
    c.drawString(100, 700, "Seite 2")
    c.showPage()
    c.save()
    return buf.getvalue()


_C = _client()
_db = SessionLocal()
_M = Member(vorname="Test", nachname="Kundin", kundennummer="T1")
_M2 = Member(vorname="Andere", nachname="Person", kundennummer="T2")
_db.add_all([_M, _M2])
_db.flush()
_T = ContractType(name="Jahresabo", price=600, duration_months=12)
_db.add(_T)
_db.flush()
_V = MemberContract(member_id=_M.id, contract_type_id=_T.id, start_date=date.today(),
                    end_date=date.today() + timedelta(days=364))
_V2 = MemberContract(member_id=_M2.id, contract_type_id=_T.id, start_date=date.today())
_db.add_all([_V, _V2])
_db.commit()
MID, VID, V2ID = _M.id, _V.id, _V2.id


def _docs(member_id=None):
    s = SessionLocal()
    try:
        q = s.query(VertragsDokument)
        if member_id:
            q = q.filter(VertragsDokument.member_id == member_id)
        return q.order_by(VertragsDokument.id).all()
    finally:
        s.close()


# ── Service ──────────────────────────────────────────────────────────────────
def test_pdf_wird_uebernommen():
    daten = _pdf()
    erg = vd.erstelle_pdf([("scan.pdf", daten)])
    assert erg.daten == daten
    assert erg.seiten == 2


def test_fotos_werden_zu_pdf_mit_einer_seite_pro_foto():
    erg = vd.erstelle_pdf([("a.jpg", _jpeg()), ("b.png", _png_rgba()), ("c.jpg", _jpeg(3000, 2000))])
    assert erg.daten.startswith(b"%PDF-")
    assert erg.seiten == 3
    assert vd.pdf_seiten(erg.daten) == 3


def test_ungueltige_dateien():
    for dateien, teil in [
        ([], "auswählen"),
        ([("x.txt", b"hallo welt")], "weder ein PDF"),
        ([("x.heic", b"\x00\x00\x00 ftypheic")], "HEIC"),
        ([("a.pdf", _pdf()), ("b.jpg", _jpeg())], "nicht gemischt"),
        ([("kaputt.pdf", b"%PDF-1.4 abgeschnitten")], "vollständig"),
    ]:
        try:
            vd.erstelle_pdf(dateien)
        except vd.DokumentFehler as e:
            assert teil in str(e), (teil, str(e))
        else:
            raise AssertionError(f"kein Fehler für {teil}")


def test_pfad_bleibt_im_ordner():
    try:
        vd.pfad("../../etc/passwd")
    except vd.DokumentFehler:
        pass
    else:
        raise AssertionError("Pfad ausserhalb akzeptiert")


# ── Routen ───────────────────────────────────────────────────────────────────
def test_upload_fotos_zum_vertrag_und_anzeige():
    vorher = len(_docs(MID))
    r = _C.post(f"/members/{MID}/dokumente",
                data={"contract_id": str(VID), "bezeichnung": "Abovertrag",
                      "unterschrieben_am": date.today().isoformat(), "ziel": "member"},
                files=[("dateien", ("s1.jpg", _jpeg(), "image/jpeg")),
                       ("dateien", ("s2.jpg", _jpeg(), "image/jpeg"))])
    assert r.status_code == 303
    assert "dok=ok" in r.headers["location"], r.headers["location"]
    docs = _docs(MID)
    assert len(docs) == vorher + 1
    d = docs[-1]
    assert d.contract_id == VID and d.seiten == 2 and d.hochgeladen_von == "empfang"
    assert d.original_name == "2 Fotos"
    assert os.path.isfile(vd.pfad(d.datei))
    assert not vd.pfad(d.datei).startswith(os.environ["BODYLINE_UPLOADS_DIR"])

    r = _C.get(f"/dokumente/{d.id}.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF-")
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("inline")
    assert "no-store" in r.headers["cache-control"]
    r = _C.get(f"/dokumente/{d.id}.pdf?download=1")
    assert r.headers["content-disposition"].startswith("attachment")
    assert "Vertrag_T1_Kundin_Test" in r.headers["content-disposition"]

    for url in (f"/members/{MID}", f"/contracts/{VID}"):
        html = _C.get(url).text
        assert f"/dokumente/{d.id}.pdf" in html, url
        assert "Als PDF ablegen" in html


def test_upload_pdf_vom_vertrag_aus():
    r = _C.post(f"/members/{MID}/dokumente",
                data={"contract_id": str(VID), "bezeichnung": "Kündigung", "ziel": "contract"},
                files=[("dateien", ("scan.pdf", _pdf(), "application/pdf"))])
    assert r.status_code == 303
    assert r.headers["location"].startswith(f"/contracts/{VID}?dok=ok")
    d = _docs(MID)[-1]
    assert d.bezeichnung == "Kündigung" and d.seiten == 2 and d.unterschrieben_am is None


def test_fremder_vertrag_und_zukunftsdatum_werden_abgelehnt():
    vorher = len(_docs())
    r = _C.post(f"/members/{MID}/dokumente", data={"contract_id": str(V2ID)},
                files=[("dateien", ("s.jpg", _jpeg(), "image/jpeg"))])
    assert "dok=fehler" in r.headers["location"]
    morgen = (date.today() + timedelta(days=1)).isoformat()
    r = _C.post(f"/members/{MID}/dokumente", data={"unterschrieben_am": morgen},
                files=[("dateien", ("s.jpg", _jpeg(), "image/jpeg"))])
    assert "dok=fehler" in r.headers["location"]
    r = _C.post(f"/members/{MID}/dokumente", data={},
                files=[("dateien", ("x.txt", b"kein bild", "text/plain"))])
    assert "dok=fehler" in r.headers["location"]
    assert len(_docs()) == vorher


def test_ohne_login_kein_zugriff():
    d = _docs(MID)[-1]
    anon = _Client()
    r = anon.get(f"/dokumente/{d.id}.pdf")
    assert r.status_code == 303 and "/auth/login" in r.headers["location"]
    r = anon.post(f"/members/{MID}/dokumente",
                  files=[("dateien", ("s.jpg", _jpeg(), "image/jpeg"))])
    assert r.status_code == 303 and "/auth/login" in r.headers["location"]


def test_loeschen_nur_buero_und_datei_bleibt():
    d = _docs(MID)[-1]
    r = _C.post(f"/dokumente/{d.id}/loeschen", data={"ziel": "member"})
    assert r.status_code == 403
    buero = _client("admin", "Test-Buero-Kennwort-7")
    r = buero.post(f"/dokumente/{d.id}/loeschen", data={"ziel": "member"})
    assert r.status_code == 303
    neu = [x for x in _docs(MID) if x.id == d.id][0]
    assert neu.geloescht_am is not None and neu.geloescht_von == "admin"
    assert os.path.isfile(vd.pfad(neu.datei))
    assert _C.get(f"/dokumente/{d.id}.pdf").status_code == 404
    assert f"/dokumente/{d.id}.pdf" not in _C.get(f"/members/{MID}").text


def test_backup_enthaelt_dokumente():
    buero = _client("admin", "Test-Buero-Kennwort-7")
    r = buero.post("/system/backup")
    assert r.status_code == 200
    namen = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    erwartet = {f"dokumente/vertraege/{d.datei}" for d in _docs(MID)}
    assert erwartet and erwartet <= set(namen), (erwartet, namen)


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items(), key=lambda x: 0) if n.startswith("test_")]
    fehler = 0
    for name, fn in tests:
        try:
            fn()
            print(f"ok    {name}")
        except Exception as e:  # noqa: BLE001
            fehler += 1
            print(f"FEHLER {name}: {e!r}")
    print(f"\n{len(tests) - fehler}/{len(tests)} bestanden")
    sys.exit(1 if fehler else 0)
