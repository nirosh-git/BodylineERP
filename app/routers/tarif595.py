"""
Tarif 595 – Rückforderungsbelege für die Krankenkasse (in Bodyline erzeugt: PDF, Barcodeblatt, XML 5.0)
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.auth import require_empfang
from app.config import TARIF595_AUTO
from app.database import get_db
from app.models.contract import MemberContract
from app.models.member import Member
from app.models.tarif595 import Tarif595Beleg
from app.services import tarif595 as t595
from app.templates_config import get_templates

router = APIRouter(prefix="/tarif595", tags=["tarif595"])
templates = get_templates()

STATUS_FILTER = {"confirmed": "Erstellt", "cancelled": "Storniert", "error": "Fehler"}


def _contract_or_404(db: Session, contract_id: int) -> MemberContract:
    contract = db.query(MemberContract).filter(MemberContract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Vertrag nicht gefunden")
    return contract


def _detail(request, db, contract, user, result):
    from app.routers.contracts import contract_detail_response
    return contract_detail_response(request, db, contract, user, t595_result=result)


# Synchrone Routen (def): FastAPI führt sie im Threadpool aus, damit die
# PDF-Erzeugung den Server nicht blockiert.

@router.get("/", response_class=HTMLResponse)
def belege_list(
    request: Request,
    status: str = Query(default=""),
    search: str = Query(default=""),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang),
):
    return templates.TemplateResponse("tarif595/list.html",
                                      _list_context(request, db, current_user, status, search))


def _list_context(request, db, current_user, status="", search="", result=None):
    q = db.query(Tarif595Beleg).join(Member, Member.id == Tarif595Beleg.member_id)
    if status in STATUS_FILTER:
        q = q.filter(Tarif595Beleg.status == status)
    s = search.strip()
    if s:
        like = f"%{s}%"
        conds = [Member.nachname.ilike(like), Member.vorname.ilike(like), Member.kundennummer.ilike(like),
                 Tarif595Beleg.external_ref.ilike(like), Tarif595Beleg.tariff_code.ilike(like)]
        if s.isdigit():
            conds.append(Tarif595Beleg.invoice_no == int(s))
        q = q.filter(or_(*conds))
    belege = q.order_by(Tarif595Beleg.id.desc()).limit(300).all()
    counts = {k: db.query(Tarif595Beleg).filter(Tarif595Beleg.status == k).count() for k in STATUS_FILTER}
    total_amount = sum((b.amount or 0) for b in belege if b.status == "confirmed")
    return {
        "request": request,
        "current_user": current_user,
        "result": result,
        "belege": belege,
        "status": status,
        "search": search,
        "counts": counts,
        "status_labels": STATUS_FILTER,
        "total_amount": total_amount,
        "missing_ids_message": (t595.missing_company_ids_message(t595.missing_company_ids(t595.issuer()))
                                if t595.missing_company_ids(t595.issuer()) else ""),
        "company_hints": t595.company_hints(t595.issuer()),
        "auto": TARIF595_AUTO,
    }


@router.post("/contracts/{contract_id}/check", response_class=HTMLResponse)
def contract_check(request: Request, contract_id: int, db: Session = Depends(get_db),
                   current_user=Depends(require_empfang)):
    contract = _contract_or_404(db, contract_id)
    return _detail(request, db, contract, current_user, t595.check_contract(db, contract))


@router.post("/contracts/{contract_id}/create", response_class=HTMLResponse)
def contract_create_receipt(request: Request, contract_id: int, db: Session = Depends(get_db),
                            current_user=Depends(require_empfang)):
    contract = _contract_or_404(db, contract_id)
    _, result = t595.create_for_contract(db, contract)
    return _detail(request, db, contract, current_user, result)


def _beleg_or_404(db: Session, beleg_id: int) -> Tarif595Beleg:
    beleg = db.query(Tarif595Beleg).filter(Tarif595Beleg.id == beleg_id).first()
    if not beleg:
        raise HTTPException(status_code=404, detail="Beleg nicht gefunden")
    return beleg


_DOC_NAMES = {"beleg": "Rueckforderungsbeleg", "dokumente": "Kundendokumente", "barcode": "Barcodeblatt",
              "xml": "Tarif595"}


@router.get("/belege/{beleg_id}/{kind}")
def beleg_document(request: Request, beleg_id: int, kind: str, db: Session = Depends(get_db),
                   current_user=Depends(require_empfang)):
    """beleg = Rückforderungsbeleg (PDF), dokumente = Beleg + Barcodeblatt (PDF),
    barcode = Barcodeblatt (PDF), xml = generalInvoiceRequest 5.0."""
    from app.services import tarif595_docs as docs
    if kind not in _DOC_NAMES:
        raise HTTPException(status_code=404, detail="Unbekannte Dokumentart")
    beleg = _beleg_or_404(db, beleg_id)

    def _fail(message: str, code: int):
        if beleg.contract_id:
            contract = db.query(MemberContract).filter(MemberContract.id == beleg.contract_id).first()
            if contract:
                resp = _detail(request, db, contract, current_user, {"kind": "error", "message": message})
                resp.status_code = code
                return resp
        raise HTTPException(status_code=code, detail=message)

    # Ausgabe nur für bestätigte Belege (storniert = darf nicht mehr eingereicht werden)
    if beleg.status == "cancelled":
        return _fail("Dieser Beleg wurde storniert und darf nicht mehr eingereicht werden.", 410)
    if beleg.status != "confirmed" or not beleg.data:
        return _fail("Zu diesem Eintrag gibt es keinen Beleg.", 404)
    if kind in ("dokumente", "barcode", "xml") and not beleg.xml:
        return _fail("Das XML 5.0 fehlt: " + (beleg.xml_error or "Angaben unvollständig")
                     + " Daten ergänzen, Beleg stornieren und neu erstellen.", 422)
    try:
        if kind == "xml":
            data, media, ext = beleg.xml.encode("utf-8"), "application/xml", "xml"
        elif kind == "beleg":
            data, media, ext = docs.beleg_pdf(beleg.data), "application/pdf", "pdf"
        elif kind == "barcode":
            data, media, ext = docs.barcode_pdf(beleg.data, beleg.xml), "application/pdf", "pdf"
        else:
            data, media, ext = docs.kundendokumente_pdf(beleg.data, beleg.xml), "application/pdf", "pdf"
    except docs.Tarif595DataError as e:
        return _fail(str(e), 422)
    filename = f"{_DOC_NAMES[kind]}_{beleg.invoice_no}.{ext}"
    disposition = "attachment" if ext == "xml" else "inline"
    return Response(content=data, media_type=media,
                    headers={"Content-Disposition": f'{disposition}; filename="{filename}"'})


@router.post("/belege/{beleg_id}/storno", response_class=HTMLResponse)
def beleg_storno(request: Request, beleg_id: int, back: str = Query(default=""),
                 db: Session = Depends(get_db), current_user=Depends(require_empfang)):
    beleg = _beleg_or_404(db, beleg_id)
    contract_id = beleg.contract_id
    result = t595.cancel_beleg(db, beleg)
    contract = db.query(MemberContract).filter(MemberContract.id == contract_id).first() if contract_id else None
    if contract and back != "list":
        return _detail(request, db, contract, current_user, result)
    return templates.TemplateResponse("tarif595/list.html",
                                      _list_context(request, db, current_user, result=result))
