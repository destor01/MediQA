"""Configuración de plantillas Jinja2 y filtros compartidos."""
from __future__ import annotations

from datetime import date, datetime

from fastapi.templating import Jinja2Templates

from .config import settings

templates = Jinja2Templates(directory="app/templates")


def render(nombre: str, contexto: dict, **kwargs):
    """Renderiza una plantilla.

    Starlette 1.0 exige `TemplateResponse(request, name, context)`; este envoltorio
    mantiene las vistas independientes de esa firma.
    """
    return templates.TemplateResponse(contexto["request"], nombre, contexto, **kwargs)

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def fecha_larga(valor) -> str:
    if not valor:
        return "—"
    return f"{DIAS[valor.weekday()].capitalize()} {valor.day} de {MESES[valor.month - 1]}"


def fecha_corta(valor) -> str:
    if not valor:
        return "—"
    return f"{valor.day:02d}/{valor.month:02d}/{valor.year}"


def hora(valor) -> str:
    if not valor:
        return "—"
    return valor.strftime("%H:%M")


def fecha_hora(valor) -> str:
    if not valor:
        return "—"
    return f"{fecha_corta(valor)} · {hora(valor)}"


def relativo(valor) -> str:
    """«hoy», «mañana», «en 3 días», «hace 6 días»."""
    if not valor:
        return "—"
    d = valor.date() if isinstance(valor, datetime) else valor
    delta = (d - date.today()).days
    if delta == 0:
        return "Hoy"
    if delta == 1:
        return "Mañana"
    if delta == -1:
        return "Ayer"
    if delta > 1:
        return f"En {delta} días"
    return f"Hace {abs(delta)} días"


def pct(valor) -> str:
    if valor is None:
        return "—"
    return f"{float(valor):.0f}%"


templates.env.filters["fecha_larga"] = fecha_larga
templates.env.filters["fecha_corta"] = fecha_corta
templates.env.filters["hora"] = hora
templates.env.filters["fecha_hora"] = fecha_hora
templates.env.filters["relativo"] = relativo
templates.env.filters["pct"] = pct

templates.env.globals["APP_NAME"] = settings.APP_NAME
templates.env.globals["APP_TAGLINE"] = settings.APP_TAGLINE
templates.env.globals["ahora"] = datetime.now

# Servidores ICE para la videollamada integrada (WebRTC).
import json as _json  # noqa: E402

templates.env.globals["ICE_JSON"] = _json.dumps(settings.ICE_SERVERS)
