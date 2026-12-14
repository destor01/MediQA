"""Autenticación, sesiones y control de acceso basado en roles."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .models import Auditoria, Usuario

# --------------------------------------------------------------------------
# Contraseñas
# --------------------------------------------------------------------------

_ITER = 120_000


def hash_password(password: str) -> str:
    salt = hashlib.sha256(str(time.time_ns()).encode()).hexdigest()[:16]
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), _ITER)
    return f"pbkdf2_sha256${_ITER}${salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iters, salt, digest = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(iters))
        return hmac.compare_digest(dk.hex(), digest)
    except Exception:
        return False


# --------------------------------------------------------------------------
# Cookie de sesión firmada
# --------------------------------------------------------------------------


def _sign(payload: bytes) -> str:
    sig = hmac.new(settings.SECRET_KEY.encode(), payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(payload).decode() + "." + base64.urlsafe_b64encode(sig).decode()


def crear_sesion(usuario: Usuario) -> str:
    data = {"uid": usuario.id, "rol": usuario.rol, "exp": int(time.time()) + settings.SESSION_MAX_AGE}
    return _sign(json.dumps(data).encode())


def leer_sesion(token: str | None) -> dict | None:
    if not token or "." not in token:
        return None
    try:
        raw, sig = token.split(".", 1)
        payload = base64.urlsafe_b64decode(raw.encode())
        esperado = hmac.new(settings.SECRET_KEY.encode(), payload, hashlib.sha256).digest()
        if not hmac.compare_digest(base64.urlsafe_b64decode(sig.encode()), esperado):
            return None
        data = json.loads(payload)
        if data.get("exp", 0) < time.time():
            return None
        return data
    except Exception:
        return None


def usuario_actual(request: Request, db: Session) -> Usuario | None:
    data = leer_sesion(request.cookies.get(settings.SESSION_COOKIE))
    if not data:
        return None
    return db.scalar(select(Usuario).where(Usuario.id == data["uid"], Usuario.activo.is_(True)))


# --------------------------------------------------------------------------
# Auditoría
# --------------------------------------------------------------------------


def auditar(
    db: Session,
    usuario: Usuario | None,
    accion: str,
    entidad: str | None = None,
    entidad_id: str | int | None = None,
    detalle: str | None = None,
    ip: str | None = None,
) -> None:
    db.add(
        Auditoria(
            usuario_id=usuario.id if usuario else None,
            actor=usuario.nombre_completo if usuario else "anónimo",
            rol=usuario.rol if usuario else None,
            accion=accion,
            entidad=entidad,
            entidad_id=str(entidad_id) if entidad_id is not None else None,
            detalle=detalle,
            ip=ip,
        )
    )
    db.commit()
