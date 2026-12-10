from fastapi import APIRouter, Request, Form, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse
from app.templates_config import get_templates
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.user import User
from app.models.member import Category
from app.auth import require_buero, require_empfang, hash_password, get_current_user_optional
import os
import shutil
from datetime import datetime

router = APIRouter(prefix="/system", tags=["system"])
templates = get_templates()

import sys

def _get_user_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BASE_DIR = _get_user_dir()


@router.get("/", response_class=HTMLResponse)
async def system_overview(
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    users = db.query(User).order_by(User.username).all()
    categories = db.query(Category).order_by(Category.name).all()
    return templates.TemplateResponse("system/overview.html", {
        "request": request,
        "users": users,
        "categories": categories,
        "current_user": current_user,
    })


@router.get("/users/new", response_class=HTMLResponse)
async def user_new(
    request: Request,
    current_user=Depends(require_buero)
):
    return templates.TemplateResponse("system/user_form.html", {
        "request": request,
        "edit_user": None,
        "current_user": current_user,
        "errors": [],
    })


@router.post("/users/new")
async def user_create(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    full_name: str = Form(""),
    role: int = Form(1),
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    existing = db.query(User).filter(User.username == username).first()
    if existing:
        return templates.TemplateResponse("system/user_form.html", {
            "request": request,
            "edit_user": None,
            "current_user": current_user,
            "errors": [f"Benutzername '{username}' existiert bereits"],
        })
    user = User(
        username=username,
        password_hash=hash_password(password),
        full_name=full_name or None,
        role=role,
    )
    db.add(user)
    db.commit()
    return RedirectResponse(url="/system/", status_code=302)


@router.get("/users/{user_id}/edit", response_class=HTMLResponse)
async def user_edit(
    request: Request,
    user_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    edit_user = db.query(User).filter(User.id == user_id).first()
    if not edit_user:
        raise HTTPException(status_code=404, detail="Benutzer nicht gefunden")
    return templates.TemplateResponse("system/user_form.html", {
        "request": request,
        "edit_user": edit_user,
        "current_user": current_user,
        "errors": [],
    })


@router.post("/users/{user_id}/edit")
async def user_update(
    user_id: int,
    username: str = Form(...),
    password: str = Form(""),
    full_name: str = Form(""),
    role: int = Form(1),
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    edit_user = db.query(User).filter(User.id == user_id).first()
    if not edit_user:
        raise HTTPException(status_code=404, detail="Benutzer nicht gefunden")
    edit_user.username = username
    edit_user.full_name = full_name or None
    edit_user.role = role
    if password:
        edit_user.password_hash = hash_password(password)
    db.commit()
    return RedirectResponse(url="/system/", status_code=302)


@router.post("/users/{user_id}/toggle")
async def user_toggle(
    user_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    edit_user = db.query(User).filter(User.id == user_id).first()
    if not edit_user:
        raise HTTPException(status_code=404, detail="Benutzer nicht gefunden")
    edit_user.is_active = not edit_user.is_active
    db.commit()
    return RedirectResponse(url="/system/", status_code=302)


@router.post("/categories/new")
async def category_create(
    name: str = Form(...),
    parent_id: int = Form(0),
    is_hauptrubrik: bool = Form(False),
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    cat = Category(
        name=name,
        parent_id=parent_id if parent_id else None,
        is_hauptrubrik=is_hauptrubrik,
    )
    db.add(cat)
    db.commit()
    return RedirectResponse(url="/system/", status_code=302)


@router.post("/backup")
async def create_backup(
    current_user=Depends(require_buero)
):
    from app.database import DB_PATHS
    import zipfile

    from app.config import BACKUPS_DIR as backup_dir
    os.makedirs(backup_dir, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_path = os.path.join(backup_dir, f"bodyline_backup_{timestamp}.zip")

    import sqlite3
    import tempfile

    # Konsistente Kopie per SQLite-Backup-API (enthält auch Daten, die im
    # WAL-Modus noch in der -wal-Datei liegen – reines Datei-Kopieren nicht).
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf, \
            tempfile.TemporaryDirectory() as tmp:
        for schema_name, db_path in DB_PATHS.items():
            if not os.path.exists(db_path):
                continue
            copy_path = os.path.join(tmp, os.path.basename(db_path))
            src = sqlite3.connect(db_path)
            dst = sqlite3.connect(copy_path)
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
            zf.write(copy_path, os.path.basename(db_path))

        # Unterschriebene Verträge (PDF) gehören zu den Kundendaten
        from app.services.vertragsdokumente import DOK_DIR
        if os.path.isdir(DOK_DIR):
            for root, _dirs, files in os.walk(DOK_DIR):
                for fn in files:
                    if fn.endswith(".pdf"):
                        voll = os.path.join(root, fn)
                        rel = os.path.relpath(voll, DOK_DIR).replace(os.sep, "/")
                        zf.write(voll, f"dokumente/vertraege/{rel}")

    return FileResponse(zip_path, filename=f"bodyline_backup_{timestamp}.zip")


@router.get("/password", response_class=HTMLResponse)
async def change_password_page(
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    return templates.TemplateResponse("system/change_password.html", {
        "request": request,
        "current_user": current_user,
        "errors": [],
        "success": False,
    })


@router.post("/password")
async def change_password(
    request: Request,
    old_password: str = Form(...),
    new_password: str = Form(...),
    confirm_password: str = Form(...),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    from app.auth import verify_password
    errors = []
    if not verify_password(old_password, current_user.password_hash):
        errors.append("Aktuelles Passwort ist falsch")
    if new_password != confirm_password:
        errors.append("Neue Passwörter stimmen nicht überein")
    if len(new_password) < 6:
        errors.append("Passwort muss mindestens 6 Zeichen lang sein")

    if errors:
        return templates.TemplateResponse("system/change_password.html", {
            "request": request,
            "current_user": current_user,
            "errors": errors,
            "success": False,
        })

    current_user.password_hash = hash_password(new_password)
    db.commit()
    return templates.TemplateResponse("system/change_password.html", {
        "request": request,
        "current_user": current_user,
        "errors": [],
        "success": True,
    })


@router.get("/barcode-generator", response_class=HTMLResponse)
async def barcode_generator(
    request: Request,
    current_user=Depends(require_empfang)
):
    return templates.TemplateResponse("system/barcode_generator.html", {
        "request": request,
        "current_user": current_user,
        "barcode_url": None,
    })


@router.post("/barcode-generator")
async def barcode_generate(
    request: Request,
    code: str = Form(...),
    current_user=Depends(require_empfang)
):
    from app.services.barcode_service import generate_barcode_png
    barcode_path = generate_barcode_png(code)
    return templates.TemplateResponse("system/barcode_generator.html", {
        "request": request,
        "current_user": current_user,
        "barcode_url": f"/static/barcodes/{os.path.basename(barcode_path)}",
        "code": code,
    })
