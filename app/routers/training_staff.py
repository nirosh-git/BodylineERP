"""Mitarbeiter-Leseansicht: Trainingspläne und letzte Trainings eines Mitglieds."""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.auth import require_empfang
from app.database import get_db
from app.models.member import Member
from app.services import training as tr
from app.templates_config import get_templates

router = APIRouter(tags=["training"])
templates = get_templates()


@router.get("/members/{member_id}/training", response_class=HTMLResponse)
def mitglied_training(member_id: int, request: Request, db: Session = Depends(get_db),
                      current_user=Depends(require_empfang)):
    member = db.query(Member).filter(Member.id == member_id).first()
    if not member:
        raise HTTPException(status_code=404, detail="Mitglied nicht gefunden")
    return templates.TemplateResponse("training/staff_member.html", {
        "request": request,
        "current_user": current_user,
        "member": member,
        "plaene": tr.plaene(db, member.id),
        "einheiten": tr.einheiten(db, member.id, 20),
        "info": tr.zusammenfassung(db, member.id),
        "kg": tr.kg_text,
    })
