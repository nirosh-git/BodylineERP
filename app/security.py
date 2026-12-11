"""Schutz gegen gefälschte Formular-Absendungen (CSRF) und Clickjacking.

Zwei Schichten, beide für jede POST/PUT/PATCH/DELETE-Anfrage (ERP und Portal):

1. Herkunft: Der Browser meldet mit «Sec-Fetch-Site» bzw. «Origin», von welcher
   Seite ein Formular kommt. Fremde Seiten werden abgewiesen.
2. Token: Jeder Browser bekommt ein zufälliges Geheimnis im Cookie «bl_csrf»
   (httponly). Jedes Formular trägt das daraus abgeleitete Token im versteckten
   Feld «csrf_token» ({{ csrf_feld() }}), fetch()-Aufrufe im Header
   «X-CSRF-Token» (Wert aus <meta name="csrf-token">). Eine fremde Seite kennt
   das Geheimnis nicht und kann das Token deshalb nicht mitschicken.

Das Token hängt nur vom Cookie ab, nicht von der Anmeldung: so funktionieren
auch Login-Formular, Kiosk und offline gespeicherte Portal-Seiten.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from contextvars import ContextVar
from http.cookies import SimpleCookie
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse
from jinja2 import pass_context
from markupsafe import Markup, escape
from starlette.datastructures import MutableHeaders

from app import config

CSRF_COOKIE = "bl_csrf"
CSRF_FELD = "csrf_token"
CSRF_HEADER = "x-csrf-token"
COOKIE_MAX_AGE = 400 * 24 * 3600  # Höchstwert der Browser; wird bei jeder Seite erneuert

SICHERE_METHODEN = {"GET", "HEAD", "OPTIONS", "TRACE"}
_GEHEIMNIS_RE = re.compile(r"^[A-Za-z0-9_-]{32,96}$")
_aktuelles_token: ContextVar[str] = ContextVar("bl_csrf_token", default="")


class CsrfFehler(Exception):
    def __init__(self, grund: str):
        super().__init__(grund)
        self.grund = grund


def _gueltig(geheim: str | None) -> bool:
    return bool(geheim) and bool(_GEHEIMNIS_RE.match(geheim))


def token_fuer(geheim: str) -> str:
    mac = hmac.new(config.SECRET_KEY.encode(), f"csrf:{geheim}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).rstrip(b"=").decode()


# ── Jinja ────────────────────────────────────────────────────────────────────
@pass_context
def csrf_token(ctx=None) -> str:
    req = ctx.get("request") if ctx is not None else None
    tok = getattr(getattr(req, "state", None), "csrf_token", None) if req is not None else None
    return tok or _aktuelles_token.get()


@pass_context
def csrf_feld(ctx=None) -> Markup:
    return Markup(f'<input type="hidden" name="{CSRF_FELD}" value="{escape(csrf_token(ctx))}">')


# ── Middleware: Cookie vergeben, Token bereitstellen, Schutz-Header ──────────
def _cookie_aus_scope(scope) -> str | None:
    for name, wert in scope.get("headers", []):
        if name == b"cookie":
            try:
                c = SimpleCookie()
                c.load(wert.decode("latin-1"))
            except Exception:
                return None
            if CSRF_COOKIE in c:
                return c[CSRF_COOKIE].value
    return None


class SicherheitsMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        geheim = _cookie_aus_scope(scope)
        neu = not _gueltig(geheim)
        if neu:
            geheim = secrets.token_urlsafe(32)
        token = token_fuer(geheim)
        scope.setdefault("state", {})["csrf_token"] = token
        merker = _aktuelles_token.set(token)
        statisch = scope.get("path", "").startswith(("/static/", "/uploads/"))

        async def senden(message):
            if message["type"] == "http.response.start":
                h = MutableHeaders(scope=message)
                html = h.get("content-type", "").startswith("text/html")
                if not statisch and (neu or html):
                    sec = "; Secure" if config.COOKIE_SECURE else ""
                    h.append("set-cookie", f"{CSRF_COOKIE}={geheim}; Path=/; Max-Age={COOKIE_MAX_AGE}; "
                                           f"HttpOnly; SameSite=Lax{sec}")
                if "x-frame-options" not in h:
                    h["x-frame-options"] = "SAMEORIGIN"
                if "x-content-type-options" not in h:
                    h["x-content-type-options"] = "nosniff"
                if "referrer-policy" not in h:
                    h["referrer-policy"] = "same-origin"
            await send(message)

        try:
            await self.app(scope, receive, senden)
        finally:
            _aktuelles_token.reset(merker)


# ── Prüfung (globale FastAPI-Abhängigkeit) ───────────────────────────────────
def _host(url: str) -> str:
    try:
        return (urlsplit(url).netloc or "").lower()
    except ValueError:
        return ""


def _eigene_hosts(request: Request) -> set[str]:
    hosts = {(request.headers.get("host") or "").lower()}
    for fwd in (request.headers.get("x-forwarded-host") or "").split(","):
        hosts.add(fwd.strip().lower())
    if config.PORTAL_URL:
        hosts.add(_host(config.PORTAL_URL))
    for o in config.CSRF_TRUSTED_ORIGINS:
        hosts.add(_host(o) if "://" in o else o.lower())
    hosts.discard("")
    return hosts


def herkunft_ok(request: Request) -> bool:
    """Sec-Fetch-Site/Origin: kommt die Anfrage von einer unserer Seiten?"""
    sfs = (request.headers.get("sec-fetch-site") or "").lower()
    if sfs in ("same-origin", "none"):
        return True
    if sfs == "cross-site":
        return False
    origin = request.headers.get("origin")
    if origin:
        return origin != "null" and _host(origin) in _eigene_hosts(request)
    # Weder Origin noch Sec-Fetch-Site (kein Browser oder sehr alter Browser):
    # das Token unten entscheidet. «same-site» ohne Origin → abweisen.
    return not sfs


async def csrf_pruefen(request: Request) -> None:
    if request.method in SICHERE_METHODEN:
        return
    if not herkunft_ok(request):
        raise CsrfFehler("herkunft")
    geheim = request.cookies.get(CSRF_COOKIE)
    if not _gueltig(geheim):
        raise CsrfFehler("cookie")
    gesendet = request.headers.get(CSRF_HEADER)
    if not gesendet:
        typ = request.headers.get("content-type", "")
        if typ.startswith(("application/x-www-form-urlencoded", "multipart/form-data")):
            # FastAPI hat das Formular für den Endpunkt meist schon gelesen
            # (Starlette merkt es sich) – hier entsteht kein zweites Parsen.
            form = await request.form()
            wert = form.get(CSRF_FELD)
            gesendet = wert if isinstance(wert, str) else None
    if not gesendet or not hmac.compare_digest(gesendet, token_fuer(geheim)):
        raise CsrfFehler("token")


_SEITE = """<!DOCTYPE html>
<html lang="de-CH" data-bs-theme="dark"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sicherheitsprüfung – Bodyline</title>
<link href="/static/css/bootstrap.min.css" rel="stylesheet">
<link href="/static/css/bodyline.css" rel="stylesheet"></head>
<body class="d-flex align-items-center justify-content-center" style="min-height:100vh">
<main class="bl-tile" style="max-width:30rem;margin:1rem">
<h1 class="h4 mb-3">Bitte noch einmal versuchen</h1>
<p>Das Formular konnte aus Sicherheitsgründen nicht verarbeitet werden. Meist war
die Seite sehr lange offen oder es wurde von einer anderen Webseite aus abgeschickt.</p>
<p class="mb-4">Laden Sie die Seite neu und schicken Sie das Formular noch einmal ab.
Ihre Eingaben wurden nicht gespeichert.</p>
<a class="btn btn-primary" href="__ZURUECK__">Zurück zur Seite</a>
</main></body></html>"""


async def csrf_fehler_antwort(request: Request, exc: CsrfFehler):
    will_json = (CSRF_HEADER in request.headers
                 or "application/json" in request.headers.get("accept", "")
                 or request.headers.get("sec-fetch-mode") == "cors")
    if will_json:
        return JSONResponse({"ok": False, "meldung": "Sicherheitsprüfung fehlgeschlagen – bitte Seite neu laden."},
                            status_code=403)
    ziel = request.headers.get("referer") or ""
    if _host(ziel) not in _eigene_hosts(request):
        ziel = "/portal" if request.url.path.startswith("/portal") else "/"
    return HTMLResponse(_SEITE.replace("__ZURUECK__", str(escape(ziel))), status_code=403)
