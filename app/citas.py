"""Operaciones de cita que tocan servicios externos (calendario, sala, avisos).

Se centralizan aquí para que la reserva desde el portal, el seed y cualquier
punto de entrada futuro creen la cita exactamente igual.
"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from . import gcal, notificaciones
from .config import settings
from .models import Cita, Consulta
from .security import auditar

log = logging.getLogger("mediqa.citas")

PROVEEDOR_INTEGRADO = "MediQA WebRTC"


def nueva_consulta(cita: Cita) -> Consulta:
    """Consulta con la sala de videollamada integrada (WebRTC)."""
    return Consulta(cita_id=cita.id, proveedor=PROVEEDOR_INTEGRADO,
                    enlace_sesion=f"{settings.BASE_URL}/paciente/consulta/{cita.id}",
                    estado="pendiente")


def sincronizar_calendario(db: Session, cita: Cita, actor=None) -> None:
    """Crea el evento de Google Calendar (con Meet de respaldo) si está configurado."""
    if not gcal.configurado() or gcal.es_evento_real(cita.google_event_id):
        return
    try:
        event_id, meet = gcal.crear_evento(cita)
        cita.google_event_id = event_id
        if meet and cita.consulta:
            cita.consulta.proveedor = "Google Meet"
            cita.consulta.enlace_sesion = meet
        db.commit()
        auditar(db, actor, "gcal_evento_creado", "cita", cita.id, event_id)
    except gcal.GCalError as e:
        db.rollback()
        log.warning("Google Calendar: %s", e)
        auditar(db, actor, "gcal_error", "cita", cita.id, str(e)[:200])


def al_reservar(db: Session, cita: Cita, actor=None) -> None:
    sincronizar_calendario(db, cita, actor)
    db.refresh(cita)
    notificaciones.cita_confirmada(db, cita)


def al_cancelar(db: Session, cita: Cita, actor=None) -> None:
    if gcal.es_evento_real(cita.google_event_id):
        try:
            gcal.cancelar_evento(cita.google_event_id)
            auditar(db, actor, "gcal_evento_cancelado", "cita", cita.id, cita.google_event_id)
        except gcal.GCalError as e:
            auditar(db, actor, "gcal_error", "cita", cita.id, str(e)[:200])
    notificaciones.cita_cancelada(db, cita)
