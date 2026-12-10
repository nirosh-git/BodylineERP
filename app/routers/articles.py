from fastapi import APIRouter, Request, Form, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse, RedirectResponse
from app.templates_config import get_templates
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.article import Article
from app.auth import require_empfang, require_buero
from app.config import MWST_NORMAL

router = APIRouter(prefix="/articles", tags=["articles"])
templates = get_templates()


@router.get("/", response_class=HTMLResponse)
async def articles_list(
    request: Request,
    search: str = Query(default=""),
    db: Session = Depends(get_db),
    current_user=Depends(require_empfang)
):
    query = db.query(Article)
    if search:
        query = query.filter(Article.name.ilike(f"%{search}%"))
    articles = query.order_by(Article.name).all()
    return templates.TemplateResponse("articles/list.html", {
        "request": request,
        "articles": articles,
        "search": search,
        "current_user": current_user,
    })


@router.get("/new", response_class=HTMLResponse)
async def article_new(
    request: Request,
    current_user=Depends(require_buero)
):
    return templates.TemplateResponse("articles/form.html", {
        "request": request,
        "article": None,
        "current_user": current_user,
    })


@router.post("/new")
async def article_create(
    request: Request,
    name: str = Form(...),
    art_nr: str = Form(""),
    description: str = Form(""),
    article_type: str = Form("product"),
    price: float = Form(0.0),
    vat_rate: float = Form(MWST_NORMAL),
    unit: str = Form("Stk"),
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    article = Article(
        name=name,
        art_nr=art_nr or None,
        description=description or None,
        article_type=article_type,
        price=price,
        vat_rate=vat_rate,
        unit=unit,
    )
    db.add(article)
    db.commit()
    return RedirectResponse(url="/articles/", status_code=302)


@router.get("/{article_id}/edit", response_class=HTMLResponse)
async def article_edit(
    request: Request,
    article_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    article = db.query(Article).filter(Article.id == article_id).first()
    if not article:
        raise HTTPException(status_code=404, detail="Artikel nicht gefunden")
    return templates.TemplateResponse("articles/form.html", {
        "request": request,
        "article": article,
        "current_user": current_user,
    })


@router.post("/{article_id}/edit")
async def article_update(
    article_id: int,
    name: str = Form(...),
    art_nr: str = Form(""),
    description: str = Form(""),
    article_type: str = Form("product"),
    price: float = Form(0.0),
    vat_rate: float = Form(MWST_NORMAL),
    unit: str = Form("Stk"),
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    article = db.query(Article).filter(Article.id == article_id).first()
    if not article:
        raise HTTPException(status_code=404, detail="Artikel nicht gefunden")
    article.name = name
    article.art_nr = art_nr or None
    article.description = description or None
    article.article_type = article_type
    article.price = price
    article.vat_rate = vat_rate
    article.unit = unit
    db.commit()
    return RedirectResponse(url="/articles/", status_code=302)


@router.post("/{article_id}/toggle")
async def article_toggle(
    article_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_buero)
):
    article = db.query(Article).filter(Article.id == article_id).first()
    if not article:
        raise HTTPException(status_code=404, detail="Artikel nicht gefunden")
    article.is_active = not article.is_active
    db.commit()
    return RedirectResponse(url="/articles/", status_code=302)
