"""Dependencias de control de acceso basado en roles (RF-03, RF-04)."""
from __future__ import annotations

from fastapi import Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from .db import get_db
from .models import Usuario
from .security import usuario_actual


class Redirigir(Exception):
    def __init__(self, url: str):
        self.url = url


def requiere_sesion(request: Request, db: Session = Depends(get_db)) -> Usuario:
    u = usuario_actual(request, db)
    if not u:
        raise HTTPException(status_code=status.HTTP_307_TEMPORARY_REDIRECT,
                            headers={"Location": "/entrar"})
    return u


def requiere_rol(*roles: str):
    def _dep(request: Request, db: Session = Depends(get_db)) -> Usuario:
        u = usuario_actual(request, db)
        if not u:
            raise HTTPException(status_code=status.HTTP_307_TEMPORARY_REDIRECT,
                                headers={"Location": "/entrar"})
        if u.rol not in roles:
            # Mínimo privilegio: no se revela la existencia del recurso.
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No encontrado")
        return u

    return _dep


solo_paciente = requiere_rol("paciente")
solo_medico = requiere_rol("medico")
solo_admin = requiere_rol("administrador")


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)
