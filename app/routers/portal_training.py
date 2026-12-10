"""Kundenportal: Trainingsplan (Pläne, Training durchführen, Verlauf).

Jede Abfrage ist auf die member_id des eingeloggten Kunden beschränkt; fremde
oder unbekannte IDs ergeben 404. Änderungen nur per POST, danach 303-Redirect.
Rückmeldungen («Gespeichert», Fehlertexte) laufen über ein kurzlebiges Cookie,
damit keine Texte aus der URL angezeigt werden.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.member import Member
from app.services import training as tr
from app.services.portal_auth import require_kunde
from app.templates_config import get_templates

router = APIRouter(prefix="/portal/training", tags=["portal-training"])
templates = get_templates()

BASIS = "/portal/training"
MELDUNG_COOKIE = "bl_training_msg"


# ── Hilfen ───────────────────────────────────────────────────────────────────
def _404():
    raise HTTPException(status_code=404, detail="Nicht gefunden")


def _weiter(url: str, meldung: str | None = None, ok: bool = True) -> RedirectResponse:
    r = RedirectResponse(url=url, status_code=303)
    if meldung:
        r.set_cookie(MELDUNG_COOKIE, quote(f"{'ok' if ok else 'err'}|{meldung}"), max_age=120,
                     httponly=True, samesite="lax", path=BASIS)
    return r


def _seite(request: Request, name: str, member: Member, **ctx) -> HTMLResponse:
    meldung = None
    roh = request.cookies.get(MELDUNG_COOKIE)
    if roh and len(roh) < 2000:
        art, _, text = unquote(roh).partition("|")
        if text:
            meldung = {"ok": art == "ok", "text": text[:300]}
    ctx.update(request=request, member=member, tab="training", meldung=meldung, kg=tr.kg_text,
               muskelgruppen=tr.MUSKELGRUPPEN, geraete=tr.GERAETE)
    resp = templates.TemplateResponse(name, ctx)
    if roh:
        resp.delete_cookie(MELDUNG_COOKIE, path=BASIS)
    return resp


def _plan(db, member, plan_id):
    p = tr.plan_holen(db, member.id, plan_id)
    return p or _404()


def _tag(db, member, tag_id):
    t = tr.tag_holen(db, member.id, tag_id)
    return t or _404()


def _eintrag(db, member, eintrag_id):
    e = tr.eintrag_holen(db, member.id, eintrag_id)
    return e or _404()


def _plan_url(plan_id: int, anker: str = "") -> str:
    return f"{BASIS}/plan/{plan_id}" + (f"#{anker}" if anker else "")


# ── Übersicht ────────────────────────────────────────────────────────────────
@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse, include_in_schema=False)
def uebersicht(request: Request, db: Session = Depends(get_db), member: Member = Depends(require_kunde)):
    plaene = tr.plaene(db, member.id)
    aktiv = next((p for p in plaene if p.aktiv), None)
    return _seite(request, "portal/training/index.html", member,
                  plaene=plaene, aktiv=aktiv, naechster=tr.naechster_tag(db, member.id, aktiv),
                  info=tr.zusammenfassung(db, member.id), letzte=tr.einheiten(db, member.id, 3),
                  vorlage_name=tr.VORLAGE_NAME, vorlage=tr.VORLAGE)


@router.post("/plaene")
def plan_neu(name: str = Form(""), ziel: str = Form(""), db: Session = Depends(get_db),
             member: Member = Depends(require_kunde)):
    try:
        plan = tr.plan_anlegen(db, member.id, name, ziel)
    except tr.TrainingFehler as e:
        db.rollback()
        return _weiter(BASIS, str(e), ok=False)
    db.commit()
    return _weiter(_plan_url(plan.id), "Plan erstellt. Fügen Sie jetzt Übungen hinzu.")


@router.post("/vorlage")
def vorlage(db: Session = Depends(get_db), member: Member = Depends(require_kunde)):
    try:
        plan = tr.vorlage_uebernehmen(db, member.id)
    except tr.TrainingFehler as e:
        db.rollback()
        return _weiter(BASIS, str(e), ok=False)
    db.commit()
    return _weiter(_plan_url(plan.id), f"Vorlage «{tr.VORLAGE_NAME}» übernommen. Sie können sie anpassen.")


# ── Plan ─────────────────────────────────────────────────────────────────────
@router.get("/plan/{plan_id}", response_class=HTMLResponse)
def plan_ansehen(plan_id: int, request: Request, db: Session = Depends(get_db),
                 member: Member = Depends(require_kunde)):
    plan = _plan(db, member, plan_id)
    return _seite(request, "portal/training/plan.html", member, plan=plan,
                  naechster=tr.naechster_tag(db, member.id, plan))


@router.post("/plan/{plan_id}/bearbeiten")
def plan_bearbeiten(plan_id: int, name: str = Form(""), ziel: str = Form(""), db: Session = Depends(get_db),
                    member: Member = Depends(require_kunde)):
    plan = _plan(db, member, plan_id)
    try:
        tr.plan_bearbeiten(plan, name, ziel)
    except tr.TrainingFehler as e:
        db.rollback()
        return _weiter(_plan_url(plan_id), str(e), ok=False)
    db.commit()
    return _weiter(_plan_url(plan_id), "Plan gespeichert.")


@router.post("/plan/{plan_id}/aktiv")
def plan_aktiv(plan_id: int, db: Session = Depends(get_db), member: Member = Depends(require_kunde)):
    plan = _plan(db, member, plan_id)
    tr.plan_aktivieren(db, plan)
    db.commit()
    return _weiter(_plan_url(plan_id), f"«{plan.name}» ist jetzt Ihr aktiver Plan.")


@router.post("/plan/{plan_id}/duplizieren")
def plan_duplizieren(plan_id: int, db: Session = Depends(get_db), member: Member = Depends(require_kunde)):
    plan = _plan(db, member, plan_id)
    try:
        kopie = tr.plan_duplizieren(db, plan)
    except tr.TrainingFehler as e:
        db.rollback()
        return _weiter(_plan_url(plan_id), str(e), ok=False)
    db.commit()
    return _weiter(_plan_url(kopie.id), "Kopie erstellt.")


@router.post("/plan/{plan_id}/loeschen")
def plan_loeschen(plan_id: int, db: Session = Depends(get_db), member: Member = Depends(require_kunde)):
    plan = _plan(db, member, plan_id)
    name = plan.name
    tr.plan_loeschen(db, plan)
    db.commit()
    return _weiter(BASIS, f"Plan «{name}» gelöscht. Ihre absolvierten Trainings bleiben im Verlauf.")


# ── Trainingstage ────────────────────────────────────────────────────────────
@router.post("/plan/{plan_id}/tage")
def tag_neu(plan_id: int, name: str = Form(""), db: Session = Depends(get_db),
            member: Member = Depends(require_kunde)):
    plan = _plan(db, member, plan_id)
    try:
        tag = tr.tag_hinzufuegen(db, plan, name)
    except tr.TrainingFehler as e:
        db.rollback()
        return _weiter(_plan_url(plan_id), str(e), ok=False)
    db.commit()
    return _weiter(_plan_url(plan_id, f"tag-{tag.id}"), f"«{tag.name}» hinzugefügt.")


@router.post("/tag/{tag_id}/umbenennen")
def tag_umbenennen(tag_id: int, name: str = Form(""), db: Session = Depends(get_db),
                   member: Member = Depends(require_kunde)):
    tag = _tag(db, member, tag_id)
    try:
        tr.tag_umbenennen(tag, name)
    except tr.TrainingFehler as e:
        db.rollback()
        return _weiter(_plan_url(tag.plan_id, f"tag-{tag_id}"), str(e), ok=False)
    db.commit()
    return _weiter(_plan_url(tag.plan_id, f"tag-{tag_id}"), "Trainingstag umbenannt.")


@router.post("/tag/{tag_id}/loeschen")
def tag_loeschen(tag_id: int, db: Session = Depends(get_db), member: Member = Depends(require_kunde)):
    tag = _tag(db, member, tag_id)
    plan_id, name = tag.plan_id, tag.name
    tr.tag_loeschen(db, tag)
    db.commit()
    return _weiter(_plan_url(plan_id), f"«{name}» entfernt.")


@router.get("/tag/{tag_id}/uebungen", response_class=HTMLResponse)
def uebung_waehlen(tag_id: int, request: Request, db: Session = Depends(get_db),
                   member: Member = Depends(require_kunde)):
    tag = _tag(db, member, tag_id)
    tr.katalog_sicherstellen(db)
    return _seite(request, "portal/training/uebung_waehlen.html", member, tag=tag,
                  uebungen=tr.uebungen_fuer(db, member.id),
                  im_tag={e.uebung_id for e in tag.eintraege})


@router.post("/tag/{tag_id}/uebungen")
def uebung_hinzufuegen(tag_id: int, uebung_id: int = Form(...), db: Session = Depends(get_db),
                       member: Member = Depends(require_kunde)):
    tag = _tag(db, member, tag_id)
    uebung = tr.uebung_holen(db, member.id, uebung_id) or _404()
    try:
        e = tr.eintrag_hinzufuegen(db, tag, uebung)
    except tr.TrainingFehler as err:
        db.rollback()
        return _weiter(_plan_url(tag.plan_id, f"tag-{tag_id}"), str(err), ok=False)
    db.commit()
    return _weiter(_plan_url(tag.plan_id, f"e-{e.id}"), f"«{uebung.name}» hinzugefügt.")


@router.post("/tag/{tag_id}/eigene-uebung")
def eigene_uebung(tag_id: int, name: str = Form(""), muskelgruppe: str = Form(""), geraet: str = Form(""),
                  anleitung: str = Form(""), db: Session = Depends(get_db),
                  member: Member = Depends(require_kunde)):
    tag = _tag(db, member, tag_id)
    try:
        uebung = tr.eigene_uebung_anlegen(db, member.id, name, muskelgruppe, geraet, anleitung)
        e = tr.eintrag_hinzufuegen(db, tag, uebung)
    except tr.TrainingFehler as err:
        db.rollback()
        return _weiter(f"{BASIS}/tag/{tag_id}/uebungen", str(err), ok=False)
    db.commit()
    return _weiter(_plan_url(tag.plan_id, f"e-{e.id}"), f"Eigene Übung «{uebung.name}» angelegt und hinzugefügt.")


# ── Übungen im Plan ──────────────────────────────────────────────────────────
@router.post("/eintrag/{eintrag_id}/speichern")
def eintrag_speichern(eintrag_id: int, saetze: str = Form("3"), wiederholungen: str = Form(""),
                      gewicht: str = Form(""), pause: str = Form(""), notiz: str = Form(""),
                      geraet_name: str = Form(""), geraet_nr: str = Form(""),
                      einst_a: str = Form(""), einst_b: str = Form(""), einst_c: str = Form(""), einst_d: str = Form(""),
                      db: Session = Depends(get_db), member: Member = Depends(require_kunde)):
    e = _eintrag(db, member, eintrag_id)
    try:
        tr.eintrag_aktualisieren(e, saetze, wiederholungen, gewicht, pause, notiz, geraet_name, geraet_nr,
                                 {"a": einst_a, "b": einst_b, "c": einst_c, "d": einst_d})
    except tr.TrainingFehler as f:
        db.rollback()
        return _weiter(_plan_url(e.tag.plan_id, f"e-{e.id}"), str(f), ok=False)
    db.commit()
    return _weiter(_plan_url(e.tag.plan_id, f"e-{e.id}"), f"«{e.uebung.name}» gespeichert.")


@router.post("/eintrag/{eintrag_id}/hoch")
def eintrag_hoch(eintrag_id: int, db: Session = Depends(get_db), member: Member = Depends(require_kunde)):
    e = _eintrag(db, member, eintrag_id)
    tr.eintrag_verschieben(db, e, -1)
    db.commit()
    return _weiter(_plan_url(e.tag.plan_id, f"e-{e.id}"))


@router.post("/eintrag/{eintrag_id}/runter")
def eintrag_runter(eintrag_id: int, db: Session = Depends(get_db), member: Member = Depends(require_kunde)):
    e = _eintrag(db, member, eintrag_id)
    tr.eintrag_verschieben(db, e, +1)
    db.commit()
    return _weiter(_plan_url(e.tag.plan_id, f"e-{e.id}"))


@router.post("/tag/{tag_id}/reihenfolge")
def tag_reihenfolge(tag_id: int, ids: str = Form(""), db: Session = Depends(get_db),
                    member: Member = Depends(require_kunde)):
    """Vom Ziehen im Plan-Editor (fetch): ids = «5,3,8»."""
    tag = _tag(db, member, tag_id)
    try:
        liste = [int(x) for x in ids.split(",") if x.strip()]
        tr.reihenfolge_setzen(db, tag, liste)
    except (ValueError, tr.TrainingFehler) as f:
        db.rollback()
        text = str(f) if isinstance(f, tr.TrainingFehler) else "Ungültige Reihenfolge."
        return JSONResponse({"ok": False, "meldung": text}, status_code=409)
    db.commit()
    return JSONResponse({"ok": True})


@router.post("/eintrag/{eintrag_id}/tag")
def eintrag_tag_wechseln(eintrag_id: int, tag_id: int = Form(...), db: Session = Depends(get_db),
                         member: Member = Depends(require_kunde)):
    e = _eintrag(db, member, eintrag_id)
    ziel = _tag(db, member, tag_id)
    plan_id, name = e.tag.plan_id, e.uebung.name
    try:
        tr.eintrag_zu_tag(db, e, ziel)
    except tr.TrainingFehler as f:
        db.rollback()
        return _weiter(_plan_url(plan_id, f"e-{e.id}"), str(f), ok=False)
    db.commit()
    return _weiter(_plan_url(plan_id, f"e-{e.id}"), f"«{name}» nach {ziel.name} verschoben.")


@router.post("/eintrag/{eintrag_id}/loeschen")
def eintrag_loeschen(eintrag_id: int, db: Session = Depends(get_db), member: Member = Depends(require_kunde)):
    e = _eintrag(db, member, eintrag_id)
    tag_id, plan_id, name = e.tag_id, e.tag.plan_id, e.uebung.name
    tr.eintrag_loeschen(db, e)
    db.commit()
    return _weiter(_plan_url(plan_id, f"tag-{tag_id}"), f"«{name}» entfernt.")


# ── Training durchführen ─────────────────────────────────────────────────────
@router.get("/tag/{tag_id}/start", response_class=HTMLResponse)
def training_start(tag_id: int, request: Request, db: Session = Depends(get_db),
                   member: Member = Depends(require_kunde)):
    tag = _tag(db, member, tag_id)
    return _seite(request, "portal/training/start.html", member, tag=tag,
                  vorschlaege=tr.vorbelegung(db, member.id, tag), max_saetze=tr.MAX_SAETZE,
                  beginn=datetime.now().replace(microsecond=0).isoformat())


@router.post("/tag/{tag_id}/abschliessen")
async def training_abschliessen(tag_id: int, request: Request, db: Session = Depends(get_db),
                                member: Member = Depends(require_kunde)):
    tag = _tag(db, member, tag_id)
    form = await request.form()
    eingaben: dict[int, list[dict]] = {}
    for e in tag.eintraege:
        saetze = []
        for nr in range(1, tr.MAX_SAETZE + 1):
            k = f"{e.id}_{nr}"
            if f"g_{k}" not in form and f"w_{k}" not in form:
                continue
            saetze.append({"gewicht": tr.zahl(form.get(f"g_{k}")),
                           "wdh": tr.ganzzahl(form.get(f"w_{k}"), 0, 1000),
                           "erledigt": form.get(f"ok_{k}") is not None})
        eingaben[e.id] = saetze
    beginn = None
    try:
        beginn = datetime.fromisoformat(str(form.get("beginn") or ""))
        if datetime.now() - beginn > timedelta(hours=12):
            beginn = None
    except ValueError:
        beginn = None
    try:
        einheit = tr.training_abschliessen(db, member.id, tag, eingaben, beginn=beginn,
                                           uebernehmen=form.get("uebernehmen") is not None)
    except tr.TrainingFehler as err:
        db.rollback()
        return _weiter(f"{BASIS}/tag/{tag_id}/start", str(err), ok=False)
    db.commit()
    return _weiter(f"{BASIS}/einheit/{einheit.id}", "Training gespeichert. Stark!")


# ── Verlauf ──────────────────────────────────────────────────────────────────
@router.get("/verlauf", response_class=HTMLResponse)
def verlauf(request: Request, db: Session = Depends(get_db), member: Member = Depends(require_kunde)):
    return _seite(request, "portal/training/verlauf.html", member,
                  einheiten=tr.einheiten(db, member.id, 200), uebungen=tr.trainierte_uebungen(db, member.id))


@router.get("/einheit/{einheit_id}", response_class=HTMLResponse)
def einheit_ansehen(einheit_id: int, request: Request, db: Session = Depends(get_db),
                    member: Member = Depends(require_kunde)):
    einheit = tr.einheit_holen(db, member.id, einheit_id) or _404()
    gruppen: list[dict] = []
    for s in einheit.saetze:
        if not gruppen or gruppen[-1]["reihenfolge"] != s.reihenfolge or gruppen[-1]["name"] != s.uebung_name:
            gruppen.append({"reihenfolge": s.reihenfolge, "name": s.uebung_name, "uebung_id": s.uebung_id,
                            "saetze": []})
        gruppen[-1]["saetze"].append(s)
    return _seite(request, "portal/training/einheit.html", member, einheit=einheit, gruppen=gruppen)


@router.post("/einheit/{einheit_id}/loeschen")
def einheit_loeschen(einheit_id: int, db: Session = Depends(get_db), member: Member = Depends(require_kunde)):
    einheit = tr.einheit_holen(db, member.id, einheit_id) or _404()
    db.delete(einheit)
    db.commit()
    return _weiter(f"{BASIS}/verlauf", "Training gelöscht.")


@router.get("/uebung/{uebung_id}", response_class=HTMLResponse)
def uebung_ansehen(uebung_id: int, request: Request, db: Session = Depends(get_db),
                   member: Member = Depends(require_kunde)):
    uebung = tr.uebung_holen(db, member.id, uebung_id) or _404()
    punkte = tr.uebung_verlauf(db, member.id, uebung_id)
    mit_gewicht = any(p["gewicht"] for p in punkte)
    linie = tr.sparkline([(p["gewicht"] if mit_gewicht else p["wdh"]) for p in punkte])
    return _seite(request, "portal/training/uebung.html", member, uebung=uebung,
                  punkte=list(reversed(punkte)), linie=linie, mit_gewicht=mit_gewicht,
                  erster=punkte[0] if punkte else None, letzter=punkte[-1] if punkte else None)
