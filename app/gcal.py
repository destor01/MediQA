"""Integración con Google Calendar (RF-11).

Al reservar una cita se crea un evento en el calendario de la clínica con el
paciente y el médico como invitados y una sala de Google Meet adjunta. Al
cancelarla, el evento se elimina y Google avisa a los invitados.

Autenticación: OAuth 2.0 con un *refresh token* de larga duración que se obtiene
una sola vez con `python -m app.gcal_autorizar`. Solo se usa la biblioteca
estándar (urllib), igual que el bot de Telegram.

Si Google no está configurado o falla, la reserva NO se bloquea: la cita queda
creada, se registra el error en auditoría y el paciente siempre puede descargar
el archivo .ics para agregarla a cualquier calendario.
"""
from __future__ import annotations

import json
import logging
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta

from .config import settings

log = logging.getLogger("mediqa.gcal")

TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/calendar/v3"
SCOPES = ["https://www.googleapis.com/auth/calendar.events"]
DURACION_MIN = 30  # misma duración que las franjas de la agenda

_lock = threading.Lock()
_token: dict = {"valor": None, "expira": 0.0}


class GCalError(Exception):
    pass


def configurado() -> bool:
    return bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET
                and settings.GOOGLE_REFRESH_TOKEN)


def es_evento_real(event_id: str | None) -> bool:
    """Los datos de demostración antiguos usaban ids inventados ('gcal_…')."""
    return bool(event_id) and not event_id.startswith("gcal_")


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------


def _http(metodo: str, url: str, cuerpo: dict | None = None, headers: dict | None = None,
          form: dict | None = None, timeout: float = 15) -> dict:
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        h = {"Content-Type": "application/x-www-form-urlencoded"}
    elif cuerpo is not None:
        data = json.dumps(cuerpo).encode()
        h = {"Content-Type": "application/json"}
    else:
        data, h = None, {}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=metodo)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        try:
            detalle = json.load(e)
            msg = detalle.get("error_description") or detalle.get("error", {})
            if isinstance(msg, dict):
                msg = msg.get("message", "error")
        except Exception:
            msg = f"HTTP {e.code}"
        if e.code == 410 or e.code == 404:
            raise GCalError(f"no encontrado ({e.code})") from None
        raise GCalError(f"{msg} (HTTP {e.code})") from None
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError):
        raise GCalError("Sin conexión con Google") from None


def _access_token() -> str:
    with _lock:
        if _token["valor"] and _token["expira"] > time.time() + 60:
            return _token["valor"]
        r = _http("POST", TOKEN_URL, form={
            "client_id": settings.GOOGLE_CLIENT_ID,
            "client_secret": settings.GOOGLE_CLIENT_SECRET,
            "refresh_token": settings.GOOGLE_REFRESH_TOKEN,
            "grant_type": "refresh_token",
        })
        _token["valor"] = r["access_token"]
        _token["expira"] = time.time() + int(r.get("expires_in", 3600))
        return _token["valor"]


def _api(metodo: str, ruta: str, cuerpo: dict | None = None, params: dict | None = None) -> dict:
    url = f"{API}{ruta}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    return _http(metodo, url, cuerpo, headers={"Authorization": f"Bearer {_access_token()}"})


def _cal() -> str:
    return urllib.parse.quote(settings.GOOGLE_CALENDAR_ID, safe="")


# --------------------------------------------------------------------------
# Eventos
# --------------------------------------------------------------------------


def _cuerpo_evento(cita) -> dict:
    inicio: datetime = cita.fecha_hora
    fin = inicio + timedelta(minutes=DURACION_MIN)
    tipo = cita.tipo_consulta.nombre if cita.tipo_consulta else "Teleconsulta"
    sala = f"{settings.BASE_URL}/paciente/consulta/{cita.id}"
    descripcion = (
        f"Teleconsulta MediQA · {tipo}\n"
        f"Paciente: {cita.paciente.nombre_completo}\n"
        f"Profesional: {cita.medico.nombre_completo}\n\n"
        f"Sala de consulta en la plataforma: {sala}\n"
        "Recuerde registrar su consentimiento antes de la consulta."
    )
    invitados = [{"email": e} for e in {cita.paciente.correo, cita.medico.correo} if e]
    return {
        "summary": f"Teleconsulta MediQA · {cita.medico.nombre_completo}",
        "description": descripcion,
        "start": {"dateTime": inicio.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": settings.ZONA_HORARIA},
        "end": {"dateTime": fin.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": settings.ZONA_HORARIA},
        "attendees": invitados,
        "reminders": {"useDefault": False, "overrides": [
            {"method": "popup", "minutes": 60}, {"method": "email", "minutes": 24 * 60}]},
        "conferenceData": {"createRequest": {
            "requestId": f"mediqa-{cita.id}-{uuid.uuid4().hex[:8]}",
            "conferenceSolutionKey": {"type": "hangoutsMeet"},
        }},
        "extendedProperties": {"private": {"mediqa_cita_id": str(cita.id)}},
    }


def crear_evento(cita) -> tuple[str, str | None]:
    """Crea el evento y devuelve (event_id, enlace de Google Meet o None)."""
    if not configurado():
        raise GCalError("Google Calendar no está configurado")
    ev = _api("POST", f"/calendars/{_cal()}/events", _cuerpo_evento(cita), params={
        "conferenceDataVersion": 1, "sendUpdates": settings.GOOGLE_ENVIAR_INVITACIONES})
    enlace = ev.get("hangoutLink")
    if not enlace:
        for ep in (ev.get("conferenceData") or {}).get("entryPoints", []):
            if ep.get("entryPointType") == "video":
                enlace = ep.get("uri")
                break
    return ev["id"], enlace


def cancelar_evento(event_id: str) -> None:
    if not configurado() or not es_evento_real(event_id):
        return
    try:
        _api("DELETE", f"/calendars/{_cal()}/events/{urllib.parse.quote(event_id)}",
             params={"sendUpdates": settings.GOOGLE_ENVIAR_INVITACIONES})
    except GCalError as e:
        if "no encontrado" not in str(e):
            raise


def estado() -> dict:
    """Prueba rápida para el panel de administración."""
    if not configurado():
        return {"configurado": False, "ok": False, "detalle": "Faltan GOOGLE_CLIENT_ID / SECRET / REFRESH_TOKEN"}
    try:
        cal = _api("GET", f"/calendars/{_cal()}/events", params={"maxResults": 1})
        return {"configurado": True, "ok": True, "detalle": cal.get("summary") or settings.GOOGLE_CALENDAR_ID}
    except GCalError as e:
        return {"configurado": True, "ok": False, "detalle": str(e)}


# --------------------------------------------------------------------------
# Archivo .ics (funciona sin Google)
# --------------------------------------------------------------------------


def _esc(t: str) -> str:
    return t.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def generar_ics(cita, para: str = "paciente") -> str:
    inicio: datetime = cita.fecha_hora
    fin = inicio + timedelta(minutes=DURACION_MIN)
    tz = settings.ZONA_HORARIA
    if para == "medico":
        titulo = f"Teleconsulta · {cita.paciente.nombre_completo}"
        sala = f"{settings.BASE_URL}/medico/consulta/{cita.id}"
    else:
        titulo = f"Teleconsulta MediQA · {cita.medico.nombre_completo}"
        sala = f"{settings.BASE_URL}/paciente/consulta/{cita.id}"
    tipo = cita.tipo_consulta.nombre if cita.tipo_consulta else "Teleconsulta"
    desc = f"{tipo}\nSala de consulta: {sala}"
    if cita.consulta and cita.consulta.proveedor == "Google Meet" and cita.consulta.enlace_sesion:
        desc += f"\nGoogle Meet: {cita.consulta.enlace_sesion}"
    ahora = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    lineas = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//MediQA//Teleconsulta//ES",
        "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:mediqa-cita-{cita.id}@mediqa",
        f"DTSTAMP:{ahora}",
        f"DTSTART;TZID={tz}:{inicio:%Y%m%dT%H%M%S}",
        f"DTEND;TZID={tz}:{fin:%Y%m%dT%H%M%S}",
        f"SUMMARY:{_esc(titulo)}",
        f"DESCRIPTION:{_esc(desc)}",
        f"URL:{sala}",
        f"LOCATION:{_esc(sala)}",
        "STATUS:CANCELLED" if cita.estado == "cancelada" else "STATUS:CONFIRMED",
        "BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:Teleconsulta en 1 hora", "TRIGGER:-PT1H", "END:VALARM",
        "END:VEVENT", "END:VCALENDAR",
    ]
    return "\r\n".join(lineas) + "\r\n"
