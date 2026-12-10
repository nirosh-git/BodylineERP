from fastapi import APIRouter, Request, Form, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse, RedirectResponse
from app.templates_config import get_templates
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.contract import ContractType, MemberContract
from app.models.member import Member
from app.models.invoice import Invoice, Payment
from app.auth import require_empfang, require_buero
from datetime import date, datetime, timedelta
from typing import Optional
import json
from app.config import MWST_NORMAL

router = APIRouter(prefix="/contracts", tags=["contracts"])
templates = get_templates()


# ---- Contract Types (Vertragsarten) ----

@router.get("/types", response_class=HTMLResponse)
async def contract_types_list(
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    types = db.query(ContractType).order_by(ContractType.name).all()
    return templates.TemplateResponse("contracts/types_list.html", {
        "request": request,
        "types": types,
        "current_user": current_user,
    })


@router.get("/types/new", response_class=HTMLResponse)
async def contract_type_new(
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    return templates.TemplateResponse("contracts/type_form.html", {
        "request": request,
        "ctype": None,
        "current_user": current_user,
        "errors": [],
        "t595": _type_form_t595(None),
    })


@router.post("/types/new")
async def contract_type_create(
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    price: float = Form(0.0),
    duration_months: int = Form(12),
    time_from: str = Form("00:00"),
    time_to: str = Form("23:59"),
    is_abo: bool = Form(False),
    is_punktekarte: bool = Form(False),
    punkte_total: int = Form(10),
    vat_rate: float = Form(MWST_NORMAL),
    vertragsart_nr: str = Form(""),
    tarif595_art: str = Form(""),
    lektionen: str = Form(""),
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    ctype = ContractType(
        name=name,
        description=description or None,
        price=price,
        duration_months=duration_months,
        time_from=time_from,
        time_to=time_to,
        is_abo=is_abo,
        is_punktekarte=is_punktekarte,
        punkte_total=punkte_total,
        vat_rate=vat_rate,
    )
    _apply_tarif595_fields(ctype, vertragsart_nr, tarif595_art, lektionen)
    _apply_verkauf_fields(ctype, await request.form())
    db.add(ctype)
    db.commit()
    return RedirectResponse(url="/contracts/types", status_code=302)


@router.get("/types/{type_id}/edit", response_class=HTMLResponse)
async def contract_type_edit(
    request: Request,
    type_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    ctype = db.query(ContractType).filter(ContractType.id == type_id).first()
    if not ctype:
        raise HTTPException(status_code=404, detail="Vertragsart nicht gefunden")
    return templates.TemplateResponse("contracts/type_form.html", {
        "request": request,
        "ctype": ctype,
        "current_user": current_user,
        "errors": [],
        "t595": _type_form_t595(ctype),
    })


def _type_form_t595(ctype):
    """Daten für den Abschnitt Tarif 595 im Vertragsart-Formular."""
    from app.services import tarif595 as t
    cat = t.contract_by_number(ctype.vertragsart_nr) if ctype else None
    return {
        "arten": t.ARTEN,
        "note": t.ctype_note(ctype) if ctype else "",
        "catalog": cat,
        "examples": t.mapping_examples(ctype.tarif595_art, ctype.duration_months, ctype.lektionen) if ctype else None,
        "codes": {code: v[0] for code, v in t.TARIFF_CODES.items()},
        "catalog_json": {c.number: {"label": c.label, "kind": c.kind or "", "months": c.months,
                                    "lessons": c.lessons, "price": c.price, "note": c.note, "group": c.group}
                         for c in t.BODYLINE_CONTRACTS},
        "notes": {"kombi": t.KOMBI_NOTE, "gruppenkurse": t.KURS_NOTE},
    }


@router.post("/types/{type_id}/edit")
async def contract_type_update(
    request: Request,
    type_id: int,
    name: str = Form(...),
    description: str = Form(""),
    price: float = Form(0.0),
    duration_months: int = Form(12),
    time_from: str = Form("00:00"),
    time_to: str = Form("23:59"),
    is_abo: bool = Form(False),
    is_punktekarte: bool = Form(False),
    punkte_total: int = Form(10),
    vat_rate: float = Form(MWST_NORMAL),
    vertragsart_nr: str = Form(""),
    tarif595_art: str = Form(""),
    lektionen: str = Form(""),
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    ctype = db.query(ContractType).filter(ContractType.id == type_id).first()
    if not ctype:
        raise HTTPException(status_code=404, detail="Vertragsart nicht gefunden")
    ctype.name = name
    ctype.description = description or None
    ctype.price = price
    ctype.duration_months = duration_months
    ctype.time_from = time_from
    ctype.time_to = time_to
    ctype.is_abo = is_abo
    ctype.is_punktekarte = is_punktekarte
    ctype.punkte_total = punkte_total
    ctype.vat_rate = vat_rate
    _apply_tarif595_fields(ctype, vertragsart_nr, tarif595_art, lektionen)
    _apply_verkauf_fields(ctype, await request.form())
    db.commit()
    return RedirectResponse(url="/contracts/types", status_code=302)


def _apply_verkauf_fields(ctype: ContractType, form) -> None:
    """Kategorie, Sichtbarkeit im Portal und frei wählbare Menge."""
    def _int(key):
        try:
            v = int(str(form.get(key) or "").strip())
            return v if v > 0 else None
        except ValueError:
            return None

    def _float(key):
        try:
            v = float(str(form.get(key) or "").replace(",", ".").strip())
            return round(v, 2) if v >= 0 else None
        except ValueError:
            return None

    kat = (form.get("kategorie") or "").strip()
    ctype.kategorie = kat if kat in ("abo", "kurs", "karte") else None
    ctype.im_portal = bool(form.get("im_portal"))
    ctype.menge_frei = bool(form.get("menge_frei")) and bool(ctype.is_punktekarte)
    ctype.preis_pro_einheit = _float("preis_pro_einheit") if ctype.menge_frei else None
    ctype.menge_min = _int("menge_min") if ctype.menge_frei else None
    ctype.menge_max = _int("menge_max") if ctype.menge_frei else None
    if ctype.menge_min and ctype.menge_max and ctype.menge_min > ctype.menge_max:
        ctype.menge_min, ctype.menge_max = ctype.menge_max, ctype.menge_min


def _apply_tarif595_fields(ctype: ContractType, vertragsart_nr: str, tarif595_art: str, lektionen: str):
    from app.services.tarif595 import ARTEN
    ctype.vertragsart_nr = (vertragsart_nr or "").strip() or None
    ctype.tarif595_art = tarif595_art if tarif595_art in ARTEN else ""
    try:
        n = int((lektionen or "").strip())
        ctype.lektionen = n if n > 0 else None
    except ValueError:
        ctype.lektionen = None


@router.post("/types/import-bodyline")
async def contract_types_import_bodyline(
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    """Bodyline-Preisliste (Tarif-595-Katalog) übernehmen – idempotent über die
    Vertragsart-Nummer. Bestehende Arten werden aktualisiert (Name, Laufzeit,
    Preis, Tarif-595-Art, Lektionen), nichts wird gelöscht."""
    from app.services.tarif595 import BODYLINE_CONTRACTS
    existing = {t.vertragsart_nr: t for t in db.query(ContractType).filter(
        ContractType.vertragsart_nr.isnot(None)).all()}
    created = updated = unchanged = 0
    for c in BODYLINE_CONTRACTS:
        art = c.kind or ""
        t = existing.get(c.number)
        if t is None:
            t = ContractType(
                vertragsart_nr=c.number,
                name=c.label,
                description=f"Bodyline-Preisliste Nr. {c.number} · {c.group}",
                price=c.price,
                duration_months=c.months,
                time_from="00:00",
                time_to="17:00" if "bis 17.00 Uhr" in c.label else "23:59",
                is_abo=not c.lessons,
                is_punktekarte=bool(c.lessons),
                punkte_total=c.lessons or 10,
                vat_rate=MWST_NORMAL,
                tarif595_art=art,
                lektionen=c.lessons,
                is_active=True,
            )
            db.add(t)
            created += 1
            continue
        before = (t.name, t.price, t.duration_months, t.tarif595_art or "", t.lektionen)
        t.name = c.label
        t.price = c.price
        t.duration_months = c.months
        t.tarif595_art = art
        t.lektionen = c.lessons
        if before == (t.name, t.price, t.duration_months, t.tarif595_art or "", t.lektionen):
            unchanged += 1
        else:
            updated += 1
    db.commit()
    types = db.query(ContractType).order_by(ContractType.name).all()
    return templates.TemplateResponse("contracts/types_list.html", {
        "request": request,
        "types": types,
        "current_user": current_user,
        "import_result": {"created": created, "updated": updated, "unchanged": unchanged},
    })


# ---- Member Contracts (Mitgliederverträge) ----

@router.get("/", response_class=HTMLResponse)
async def contracts_list(
    request: Request,
    search: str = Query(default=""),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    query = db.query(MemberContract).join(Member, Member.id == MemberContract.member_id)
    if search:
        like = f"%{search}%"
        query = query.filter(
            (Member.nachname.ilike(like)) | (Member.vorname.ilike(like))
        )
    contracts = query.order_by(MemberContract.start_date.desc()).limit(100).all()
    return templates.TemplateResponse("contracts/list.html", {
        "request": request,
        "contracts": contracts,
        "search": search,
        "current_user": current_user,
        "today": date.today(),
    })


@router.get("/new", response_class=HTMLResponse)
async def contract_new(
    request: Request,
    member_id: int = Query(default=0),
    anfrage_id: int = Query(default=0),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    members = db.query(Member).filter(Member.is_active == True).order_by(Member.nachname).all()
    types = db.query(ContractType).filter(ContractType.is_active == True).order_by(ContractType.name).all()
    # Vorbelegung aus einer Portal-Bestellung
    anfrage = None
    if anfrage_id:
        from app.models.portal import PortalAnfrage
        anfrage = db.query(PortalAnfrage).filter(PortalAnfrage.id == anfrage_id,
                                                 PortalAnfrage.status == "offen").first()
        if anfrage:
            member_id = anfrage.member_id
    selected_member = None
    if member_id:
        selected_member = db.query(Member).filter(Member.id == member_id).first()
    return templates.TemplateResponse("contracts/form.html", {
        "request": request,
        "anfrage": anfrage,
        "contract": None,
        "members": members,
        "types": types,
        "selected_member": selected_member,
        "current_user": current_user,
    })


def _add_months(d, months):
    """Addiert Monate zu einem Datum."""
    import calendar
    month = d.month - 1 + months
    year = d.year + month // 12
    month = month % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _get_next_invoice_nr(db: Session) -> str:
    """Naechste fortlaufende Rechnungsnummer im Format YYYY-NNNN."""
    from datetime import datetime
    year = datetime.now().year
    all_invoices = db.query(Invoice).filter(
        Invoice.invoice_nr.like(f"{year}-%")
    ).all()
    max_num = 0
    for inv in all_invoices:
        try:
            num = int(inv.invoice_nr.split("-")[1])
            if num > max_num:
                max_num = num
        except Exception:
            pass
    return f"{year}-{max_num + 1:04d}"


def _create_invoices_for_contract(db: Session, contract: MemberContract, ctype: ContractType,
                                  installment_count: int = 1):
    """Erstellt Rechnung(en) fuer einen Vertrag. Bei Ratenzahlung mehrere Rechnungen."""
    from datetime import datetime
    member = db.query(Member).filter(Member.id == contract.member_id).first()
    total_price = contract.preis_effektiv if contract.preis is not None else (ctype.price or 0.0)
    vat_rate = (ctype.vat_rate if ctype.vat_rate is not None else MWST_NORMAL)

    if installment_count <= 1:
        installment_count = 1
    rate_amount = round(total_price / installment_count, 2)

    # Basis-Rechnungsnummer holen und dann hochzaehlen
    base_nr = _get_next_invoice_nr(db)
    year = datetime.now().year
    try:
        base_num = int(base_nr.split("-")[1])
    except Exception:
        base_num = 1

    invoices_created = []
    for i in range(installment_count):
        # Bei Raten: gestaffelte Faelligkeitsdaten (monatlich)
        if installment_count > 1:
            due = _add_months(contract.start_date, i)
            amount = rate_amount
            # Letzte Rate: Restbetrag (Rundungsdifferenz)
            if i == installment_count - 1:
                already = rate_amount * (installment_count - 1)
                amount = round(total_price - already, 2)
            description = f"{ctype.name} - Rate {i + 1}/{installment_count}"
        else:
            due = contract.start_date + timedelta(days=30)
            amount = total_price
            description = ctype.name

        # Netto/MwSt berechnen (Brutto-inkl. Methode CH)
        netto = round(amount / (1 + vat_rate / 100), 2)
        mwst = round(amount - netto, 2)

        inv_nr = f"{year}-{base_num + i:04d}"

        # Referenz fuer die QR-Rechnung (QRR bei QR-IBAN, sonst RF-Referenz).
        # Ohne konfigurierte IBAN: bisherige interne Referenz.
        from app.services.qr_rechnung import zahlungsreferenz
        payment_ref = zahlungsreferenz(inv_nr)
        if not payment_ref:
            ref_base = inv_nr.replace("-", "")
            if member and member.kundennummer:
                payment_ref = f"{member.kundennummer}{ref_base}"
            else:
                payment_ref = ref_base

        invoice = Invoice(
            member_id=contract.member_id,
            invoice_nr=inv_nr,
            date=date.today(),
            due_date=due,
            items=[{
                "description": description,
                "quantity": 1,
                "unit_price": amount,
                "vat_rate": vat_rate,
                "price_incl_vat": True,
            }],
            subtotal=netto,
            vat_amount=mwst,
            total=amount,
            paid_amount=0.0,
            status="sent",
            payment_reference=payment_ref,
            notes=f"Vertrag #{contract.id}"
                  + (f" - Rate {i + 1}/{installment_count}" if installment_count > 1 else ""),
        )
        db.add(invoice)
        invoices_created.append(invoice)

    db.flush()
    return invoices_created


@router.post("/new")
async def contract_create(
    request: Request,
    member_id: int = Form(...),
    contract_type_id: int = Form(...),
    start_date: str = Form(...),
    end_date: str = Form(""),
    paused_from: str = Form(""),
    paused_to: str = Form(""),
    notes: str = Form(""),
    menge: str = Form(""),
    anfrage_id: str = Form(""),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    ctype = db.query(ContractType).filter(ContractType.id == contract_type_id).first()
    member = db.query(Member).filter(Member.id == member_id).first()
    if not ctype or not member:
        raise HTTPException(status_code=400, detail="Mitglied oder Vertragsart fehlt")
    menge_n = int(menge) if (menge or "").strip().isdigit() else None
    if ctype.menge_frei:
        fehler = ctype.menge_fehler(menge_n)
        if fehler:
            raise HTTPException(status_code=400, detail=fehler)
    else:
        menge_n = None

    start = date.fromisoformat(start_date)
    end = None
    if end_date:
        end = date.fromisoformat(end_date)
    elif ctype and ctype.duration_months:
        end = _add_months(start, ctype.duration_months)

    pf = date.fromisoformat(paused_from) if paused_from else None
    pt = date.fromisoformat(paused_to) if paused_to else None

    contract = MemberContract(
        member_id=member_id,
        contract_type_id=contract_type_id,
        start_date=start,
        end_date=end,
        paused_from=pf,
        paused_to=pt,
        notes=notes or None,
        menge=menge_n,
        preis=ctype.preis_fuer(menge_n) if menge_n else None,
        punkte_verbleibend=menge_n,
    )
    db.add(contract)
    db.commit()
    db.refresh(contract)

    # Portal-Bestellung als erledigt markieren
    if (anfrage_id or "").strip().isdigit():
        from app.models.portal import PortalAnfrage
        anf = db.query(PortalAnfrage).filter(PortalAnfrage.id == int(anfrage_id),
                                             PortalAnfrage.member_id == member_id,
                                             PortalAnfrage.status == "offen").first()
        if anf:
            anf.status = "erledigt"
            anf.bearbeitet_am = datetime.now()
            anf.bearbeitet_von = current_user.username
            anf.ergebnis_contract_id = contract.id
            anf.antwort = anf.antwort or "Ihre Bestellung ist erfasst."
            db.commit()

    # → Weiter zur Zahlungsseite
    return templates.TemplateResponse("contracts/payment.html", {
        "request": request,
        "contract": contract,
        "member": member,
        "ctype": ctype,
        "current_user": current_user,
    })


SOFORT_ZAHLUNG = {"bar": "Bar", "karte": "Karte", "twint": "Twint"}
ZAHLUNGSARTEN = set(SOFORT_ZAHLUNG) | {"rechnung", "ratenzahlung"}


def _contract_invoices(db: Session, contract_id: int):
    """Bereits zu diesem Vertrag erzeugte Rechnungen (Schutz vor Doppelbuchung)."""
    return db.query(Invoice).filter(
        (Invoice.notes == f"Vertrag #{contract_id}")
        | (Invoice.notes.like(f"Vertrag #{contract_id} - Rate %"))
    ).order_by(Invoice.invoice_nr).all()


def _payment_label(payment_method: str, installment_count: int) -> str:
    if payment_method in SOFORT_ZAHLUNG:
        return SOFORT_ZAHLUNG[payment_method]
    if payment_method == "ratenzahlung":
        return f"Ratenzahlung ({installment_count}x)"
    return "Rechnung"


@router.post("/{contract_id}/payment")
async def contract_payment(
    request: Request,
    contract_id: int,
    payment_method: str = Form(...),
    installment_count: int = Form(1),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    """Zahlungsart festlegen, Rechnung(en) erzeugen und Sofortzahlung verbuchen.

    - bar / karte / twint: eine Rechnung über den vollen Betrag, sofort als
      bezahlt verbucht (Payment mit Zahlungsart, heutiges Datum) → Quittung.
    - rechnung: eine offene QR-Rechnung, 30 Tage.
    - ratenzahlung: mehrere offene QR-Rechnungen, monatlich fällig.
    """
    contract = db.query(MemberContract).filter(MemberContract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Vertrag nicht gefunden")
    if payment_method not in ZAHLUNGSARTEN:
        raise HTTPException(status_code=400, detail="Ungültige Zahlungsart")

    ctype = db.query(ContractType).filter(ContractType.id == contract.contract_type_id).first()
    member = db.query(Member).filter(Member.id == contract.member_id).first()

    existing = _contract_invoices(db, contract.id)
    if existing:
        # Formular erneut abgeschickt (z.B. Seite neu geladen): nichts doppelt buchen
        paid_now = (contract.payment_method in SOFORT_ZAHLUNG
                    and all(inv.status == "paid" for inv in existing))
        return templates.TemplateResponse("contracts/payment_done.html", {
            "request": request,
            "contract": contract,
            "member": member,
            "ctype": ctype,
            "payment_method": _payment_label(contract.payment_method, contract.installment_count or 1),
            "paid_now": paid_now,
            "invoices": existing,
            "current_user": current_user,
            "t595": _t595_context(db, contract),
        })

    if payment_method != "ratenzahlung":
        installment_count = 1
    installment_count = max(1, installment_count)
    contract.payment_method = payment_method
    contract.installment_count = installment_count

    invoices_created = _create_invoices_for_contract(db, contract, ctype, installment_count)

    paid_now = payment_method in SOFORT_ZAHLUNG
    if paid_now:
        today = date.today()
        for inv in invoices_created:
            inv.due_date = today
            if (inv.total or 0) > 0:
                db.add(Payment(
                    invoice_id=inv.id,
                    amount=inv.total,
                    date=today,
                    payment_method=payment_method,
                    notes=f"Abo-Verkauf ({SOFORT_ZAHLUNG[payment_method]})",
                ))
            inv.paid_amount = inv.total or 0.0
            inv.status = "paid"

    db.commit()

    # Tarif 595: Beleg automatisch erstellen (TARIF595_AUTO=1). Läuft nach dem
    # Commit; Fehler werden als Fehlereintrag gespeichert und brechen den Verkauf nie ab.
    try:
        import asyncio
        from app.config import TARIF595_AUTO
        if TARIF595_AUTO:
            from app.services.tarif595 import auto_create_after_sale
            await asyncio.to_thread(auto_create_after_sale, contract.id)
    except Exception:
        pass

    return templates.TemplateResponse("contracts/payment_done.html", {
        "request": request,
        "contract": contract,
        "member": member,
        "ctype": ctype,
        "payment_method": _payment_label(payment_method, installment_count),
        "paid_now": paid_now,
        "invoices": invoices_created,
        "current_user": current_user,
        "t595": _t595_context(db, contract),
    })


def _t595_context(db: Session, contract: MemberContract):
    """Kachel-Daten Tarif 595; ein Fehler darf die Seite nicht verhindern."""
    try:
        from app.services.tarif595 import tile_context
        return tile_context(db, contract)
    except Exception as e:
        print(f"Tarif 595: Kachel für Vertrag #{contract.id} nicht verfügbar: {type(e).__name__}: {e}")
        return None


@router.get("/{contract_id}", response_class=HTMLResponse)
async def contract_detail(
    request: Request,
    contract_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    contract = db.query(MemberContract).filter(MemberContract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Vertrag nicht gefunden")
    return contract_detail_response(request, db, contract, current_user)


def contract_detail_response(request, db: Session, contract: MemberContract, current_user,
                             t595_result: Optional[dict] = None):
    """Vertragsdetail inkl. Kachel "Krankenkasse · Tarif 595" (auch von /tarif595 genutzt)."""
    from app.services.tarif595 import tile_context
    from app.models.checkin import CheckIn
    from app.models.dokument import VertragsDokument
    besuche_q = db.query(CheckIn).filter(CheckIn.contract_id == contract.id)
    dokumente = db.query(VertragsDokument).filter(
        VertragsDokument.contract_id == contract.id, VertragsDokument.geloescht_am.is_(None)
    ).order_by(VertragsDokument.id.desc()).all()
    return templates.TemplateResponse("contracts/detail.html", {
        "dokumente": dokumente,
        "request": request,
        "contract": contract,
        "current_user": current_user,
        "today": date.today(),
        "t595": tile_context(db, contract, t595_result),
        # Check-ins, bei denen dieser Vertrag den Zutritt gewährt hat
        "besuche_anzahl": besuche_q.count(),
        "besuche": besuche_q.order_by(CheckIn.checkin_time.desc()).limit(10).all(),
    })


@router.get("/{contract_id}/edit", response_class=HTMLResponse)
async def contract_edit(
    request: Request,
    contract_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    contract = db.query(MemberContract).filter(MemberContract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Vertrag nicht gefunden")
    members = db.query(Member).filter(Member.is_active == True).order_by(Member.nachname).all()
    types = db.query(ContractType).filter(ContractType.is_active == True).order_by(ContractType.name).all()
    return templates.TemplateResponse("contracts/form.html", {
        "request": request,
        "contract": contract,
        "members": members,
        "types": types,
        "selected_member": contract.member,
        "current_user": current_user,
    })


@router.post("/{contract_id}/edit")
async def contract_update(
    request: Request,
    contract_id: int,
    member_id: int = Form(...),
    contract_type_id: int = Form(...),
    start_date: str = Form(...),
    end_date: str = Form(""),
    paused_from: str = Form(""),
    paused_to: str = Form(""),
    notes: str = Form(""),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    contract = db.query(MemberContract).filter(MemberContract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Vertrag nicht gefunden")

    contract.member_id = member_id
    contract.contract_type_id = contract_type_id
    contract.start_date = date.fromisoformat(start_date)
    contract.end_date = date.fromisoformat(end_date) if end_date else None
    contract.paused_from = date.fromisoformat(paused_from) if paused_from else None
    contract.paused_to = date.fromisoformat(paused_to) if paused_to else None
    contract.notes = notes or None
    db.commit()
    return RedirectResponse(url=f"/members/{contract.member_id}", status_code=302)


@router.post("/{contract_id}/terminate")
async def contract_terminate(
    contract_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    contract = db.query(MemberContract).filter(MemberContract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Vertrag nicht gefunden")
    contract.is_active = False
    contract.end_date = date.today()
    db.commit()
    return RedirectResponse(url=f"/members/{contract.member_id}", status_code=302)
