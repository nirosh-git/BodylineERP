"""Shared Jinja2Templates instance with automatic context injection."""
import os
import sys
from datetime import date
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse


def _get_base_dir():
    if getattr(sys, 'frozen', False):
        return sys._MEIPASS
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


BASE_DIR = _get_base_dir()


class BodylineTemplates(Jinja2Templates):
    """Jinja2Templates subclass that injects 'today' into every response."""

    def TemplateResponse(self, name: str, context: dict, **kwargs) -> HTMLResponse:
        if "today" not in context:
            context["today"] = date.today()
        return super().TemplateResponse(name, context, **kwargs)


templates = BodylineTemplates(directory=os.path.join(BASE_DIR, "app", "templates"))


def get_templates() -> BodylineTemplates:
    return templates
