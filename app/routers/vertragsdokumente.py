"""Unterschriebene Verträge: hochladen (Empfang), ansehen (Empfang), löschen (Büro)."""
from datetime import date, datetime
from typing import List, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.auth import require_buero, require_empfang
from app.database import get_db
from app.models.contract import MemberContract
from app.models.dokument import VertragsDokument
from app.models.member import Member
from app.services import vertragsdokumente as vd

router = APIRouter(tags=["vertragsdokumente"])


def _zurueck(member_id: int, contract_id: Optional[int], ziel: str, msg: str, ok: bool) -> RedirectResponse:
    if ziel == "contract" and contract_id:
        url = f"/contracts/{contract_id}"
    else:
        url = f"/members/{member_id}"
    url += f"?dok={'ok' if ok else 'fehler'}&dok_msg={quote(msg)}#dokumente-title"
    return RedirectResponse(url=url, status_code=303)


@router.post("/members/{member_id}/dokumente")
async def dokument_hochladen(
    member_id: int,
    dateien: List[UploadFile] = File(...),
    contract_id: str = Form(""),
    bezeichnung: str = Form("Abovertrag"),
    unterschrieben_am: str = Form(""),
    notiz: str = Form(""),
    ziel: str = Form("member"),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang),
):
    member = db.query(Member).filter(Member.id == member_id).first()
    if not member:
        raise HTTPException(status_code=404, detail="Mitglied nicht gefunden")

    cid = int(contract_id) if contract_id.strip().isdigit() else None
    if cid is not None:
        vertrag = db.query(MemberContract).filter(MemberContract.id == cid).first()
        if not vertrag or vertrag.member_id != member_id:
            return _zurueck(member_id, None, "member", "Der gewählte Vertrag gehört nicht zu diesem Kunden.", False)

    datum = None
    if unterschrieben_am.strip():
        try:
            datum = date.fromisoformat(unterschrieben_am.strip())
        except ValueError:
            return _zurueck(member_id, cid, ziel, "Das Datum der Unterschrift ist ungültig.", False)
        if datum > date.today():
            return _zurueck(member_id, cid, ziel, "Das Datum der Unterschrift liegt in der Zukunft.", False)

    roh = []
    for f in dateien:
        inhalt = await f.read(vd.MAX_DATEI + 1)
        roh.append((f.filename or "Datei", inhalt))

    titel = f"{(bezeichnung or 'Vertrag').strip()} – {member.full_name}"
    try:
        pdf = vd.erstelle_pdf(roh, titel=titel)
    except vd.DokumentFehler as e:
        return _zurueck(member_id, cid, ziel, str(e), False)

    rel, sha = vd.speichern(member_id, pdf.daten)
    namen = [n for n, d in roh if d]
    dok = VertragsDokument(
        member_id=member_id,
        contract_id=cid,
        bezeichnung=(bezeichnung or "Abovertrag").strip()[:120] or "Abovertrag",
        unterschrieben_am=datum,
        notiz=notiz.strip() or None,
        datei=rel,
        original_name=(namen[0] if len(namen) == 1 else f"{len(namen)} Fotos")[:255],
        seiten=pdf.seiten,
        groesse=len(pdf.daten),
        sha256=sha,
        hochgeladen_von=current_user.username,
    )
    db.add(dok)
    db.commit()
    seiten = f" ({pdf.seiten} Seite{'' if pdf.seiten == 1 else 'n'})" if pdf.seiten else ""
    return _zurueck(member_id, cid, ziel, f"Vertrag als PDF abgelegt{seiten}.", True)


@router.get("/dokumente/{dok_id}.pdf")
async def dokument_anzeigen(
    dok_id: int,
    download: int = 0,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang),
):
    dok = db.query(VertragsDokument).filter(VertragsDokument.id == dok_id).first()
    if not dok or dok.geloescht_am:
        raise HTTPException(status_code=404, detail="Dokument nicht gefunden")
    member = db.query(Member).filter(Member.id == dok.member_id).first()
    try:
        voll = vd.pfad(dok.datei)
    except vd.DokumentFehler:
        raise HTTPException(status_code=404, detail="Dokument nicht gefunden")
    import os
    if not os.path.isfile(voll):
        raise HTTPException(status_code=404, detail="Datei fehlt im Dokumentenordner")
    name = vd.download_name(dok, member) if member else f"Vertrag_{dok.id}.pdf"
    return FileResponse(
        voll,
        media_type="application/pdf",
        filename=name,
        content_disposition_type="attachment" if download else "inline",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/dokumente/{dok_id}/loeschen")
async def dokument_loeschen(
    dok_id: int,
    ziel: str = Form("member"),
    db: Session = Depends(get_db),
    current_user=Depends(require_buero),
):
    dok = db.query(VertragsDokument).filter(VertragsDokument.id == dok_id).first()
    if not dok or dok.geloescht_am:
        raise HTTPException(status_code=404, detail="Dokument nicht gefunden")
    dok.geloescht_am = datetime.now()
    dok.geloescht_von = current_user.username
    db.commit()
    return _zurueck(dok.member_id, dok.contract_id, ziel, "Dokument entfernt. Die Datei bleibt im Archiv erhalten.", True)
