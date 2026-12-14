"""Generación de franjas horarias a partir de la disponibilidad del médico.

RF-05/06/07 — el paciente sólo ve franjas dentro de la disponibilidad declarada y
nunca una franja ya reservada para ese médico.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .models import Cita, Disponibilidad

DURACION_MIN = 30


# Con la agenda libre se ofrece todo el día, sin importar la disponibilidad.
AGENDA_LIBRE_DESDE, AGENDA_LIBRE_HASTA = time(6, 0), time(23, 0)


def franjas_del_dia(db: Session, medico_id: int, dia: date) -> list[dict]:
    if settings.AGENDA_LIBRE:
        bloques = [(AGENDA_LIBRE_DESDE, AGENDA_LIBRE_HASTA)]
    else:
        bloques = [(b.hora_inicio, b.hora_fin) for b in db.scalars(
            select(Disponibilidad).where(
                Disponibilidad.medico_id == medico_id,
                Disponibilidad.dia_semana == dia.weekday(),
                Disponibilidad.activo.is_(True),
            ).order_by(Disponibilidad.hora_inicio)
        ).all()]

    ocupadas = {
        c.fecha_hora.replace(second=0, microsecond=0)
        for c in db.scalars(
            select(Cita).where(
                Cita.medico_id == medico_id,
                Cita.fecha_hora >= datetime.combine(dia, time(0, 0)),
                Cita.fecha_hora < datetime.combine(dia + timedelta(days=1), time(0, 0)),
                Cita.estado != "cancelada",
            )
        ).all()
    }

    ahora = datetime.now()
    franjas: list[dict] = []
    for inicio, final in bloques:
        cursor = datetime.combine(dia, inicio)
        fin = datetime.combine(dia, final)
        while cursor + timedelta(minutes=DURACION_MIN) <= fin:
            franjas.append({
                "valor": cursor.strftime("%Y-%m-%dT%H:%M"),
                "etiqueta": cursor.strftime("%H:%M"),
                "libre": cursor not in ocupadas and cursor > ahora,
            })
            cursor += timedelta(minutes=DURACION_MIN)
    return franjas


def proximos_dias(cantidad: int = 14, desde: date | None = None) -> list[date]:
    """Días hábiles próximos disponibles para elegir en el calendario."""
    dia = (desde or date.today())
    dias: list[date] = []
    while len(dias) < cantidad:
        if settings.AGENDA_LIBRE or dia.weekday() < 5:
            dias.append(dia)
        dia += timedelta(days=1)
    return dias
