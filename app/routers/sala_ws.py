"""Videoconferencia integrada (RF-12, RF-13): señalización WebRTC por WebSocket.

La llamada es punto a punto entre el navegador del médico y el del paciente; el
servidor solo intercambia los mensajes de negociación (oferta, respuesta y
candidatos ICE). El audio y el video no pasan por MediQA.

Por qué WebRTC propio y no un SDK de terceros:
  * funciona en localhost / Docker Compose sin cuentas ni llaves de API;
  * la sala vive dentro de la pantalla clínica (registro y checklist al lado);
  * deja el audio accesible en el navegador para la captura de la Fase 6
    (MediaRecorder → Speech-to-Text), cosa que Meet o Zoom no permiten.

Si Google Calendar está configurado, la cita trae además un enlace de Google Meet
que se ofrece como alternativa (por ejemplo, si una red corporativa bloquea WebRTC).

Protocolo de mensajes (JSON):
  servidor → cliente : {"tipo": "estado", "otro": bool}
                       {"tipo": "iniciar"}           (solo al médico: crear la oferta)
                       {"tipo": "salio"}
  cliente  → servidor: {"tipo": "offer"|"answer"|"ice", ...}  → se reenvía al otro
"""
from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..config import settings
from ..db import SessionLocal
from ..models import Cita, Usuario
from ..security import auditar, leer_sesion

log = logging.getLogger("mediqa.sala")
router = APIRouter()

# cita_id → {"medico": WebSocket, "paciente": WebSocket}
_salas: dict[int, dict[str, WebSocket]] = {}
_lock = asyncio.Lock()


def _autorizar(ws: WebSocket, cita_id: int) -> tuple[str, str] | None:
    """Devuelve (rol, nombre) si el usuario de la cookie puede entrar a la sala."""
    data = leer_sesion(ws.cookies.get(settings.SESSION_COOKIE))
    if not data:
        return None
    with SessionLocal() as db:
        u = db.get(Usuario, data["uid"])
        cita = db.get(Cita, cita_id)
        if not u or not u.activo or not cita or cita.estado in ("cancelada", "finalizada"):
            return None
        if u.rol == "medico" and u.medico and cita.medico_id == u.medico.id:
            rol = "medico"
        elif u.rol == "paciente" and u.paciente and cita.paciente_id == u.paciente.id:
            rol = "paciente"
        else:
            return None
        auditar(db, u, "videollamada_conectada", "cita", cita_id)
        return rol, u.nombre_completo


async def _enviar(ws: WebSocket | None, msg: dict) -> None:
    if ws is None:
        return
    try:
        await ws.send_json(msg)
    except Exception:
        pass


@router.websocket("/ws/sala/{cita_id}")
async def sala(ws: WebSocket, cita_id: int):
    acceso = await asyncio.to_thread(_autorizar, ws, cita_id)
    if not acceso:
        await ws.close(code=4403)
        return
    rol, _nombre = acceso
    otro_rol = "paciente" if rol == "medico" else "medico"
    await ws.accept()

    async with _lock:
        sala = _salas.setdefault(cita_id, {})
        anterior = sala.get(rol)
        sala[rol] = ws
    if anterior is not None:  # misma persona en otra pestaña: gana la nueva
        await _enviar(anterior, {"tipo": "reemplazado"})
        try:
            await anterior.close()
        except Exception:
            pass

    otro = sala.get(otro_rol)
    await _enviar(ws, {"tipo": "estado", "otro": otro is not None, "rol": rol})
    if otro is not None:
        await _enviar(otro, {"tipo": "estado", "otro": True})
        await _enviar(sala.get("medico"), {"tipo": "iniciar"})

    try:
        while True:
            msg = await ws.receive_json()
            if msg.get("tipo") in ("offer", "answer", "ice", "medios"):
                await _enviar(_salas.get(cita_id, {}).get(otro_rol), msg)
            elif msg.get("tipo") == "reiniciar" and rol == "paciente":
                await _enviar(_salas.get(cita_id, {}).get("medico"), {"tipo": "iniciar"})
    except (WebSocketDisconnect, RuntimeError):
        pass
    except Exception:
        log.exception("Error en la sala %s", cita_id)
    finally:
        async with _lock:
            s = _salas.get(cita_id, {})
            if s.get(rol) is ws:
                del s[rol]
                await _enviar(s.get(otro_rol), {"tipo": "salio"})
            if not s:
                _salas.pop(cita_id, None)


def ice_servers() -> list[dict]:
    return settings.ICE_SERVERS
