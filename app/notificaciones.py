"""Notificaciones y recordatorios de citas (Fase 4).

Todos los avisos al paciente pasan por `notificar()`, que:
  1. registra la notificación en la tabla `notificacion` (trazabilidad), y
  2. la envía por Telegram si el paciente vinculó su cuenta con el bot.

Si el paciente no tiene Telegram vinculado (o el bot no está configurado) la
notificación queda registrada con estado `sin_canal`, de modo que el
administrador puede ver qué avisos no llegaron.

Los recordatorios (24 h y 1 h antes de la cita) los dispara un hilo de segundo
plano que arranca con la aplicación — ver `iniciar_recordatorios()`.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import threading
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .db import SessionLocal
from .models import Cita, Notificacion, Paciente
from .telegram_models import TelegramChat

log = logging.getLogger("mediqa.notificaciones")

# Ventanas de los recordatorios.
VENTANA_1H = timedelta(minutes=70)
VENTANA_24H = timedelta(hours=24)

TIPOS_UI = {
    "cita_confirmada": "Cita confirmada",
    "cita_cancelada": "Cita cancelada",
    "recordatorio_24h": "Recordatorio 24 h",
    "recordatorio_1h": "Recordatorio 1 h",
    "consulta_iniciada": "Médico en sala",
    "receta_emitida": "Receta emitida",
    "resumen_disponible": "Resumen disponible",
    "recordatorio": "Recordatorio",
    "preconsulta_medico": "Pre-consulta al médico",
}


# --------------------------------------------------------------------------
# Vinculación paciente ↔ chat de Telegram
# --------------------------------------------------------------------------


def _firma(paciente_id: int) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), f"tg-vinculo:{paciente_id}".encode(),
                    hashlib.sha256).hexdigest()[:20]


def token_vinculo(paciente_id: int) -> str:
    """Token para el enlace profundo t.me/<bot>?start=<token> (máx. 64 caracteres, [A-Za-z0-9_-])."""
    return f"p{paciente_id}-{_firma(paciente_id)}"


def paciente_de_token(token: str) -> int | None:
    try:
        pref, firma = token.strip().split("-", 1)
        if not pref.startswith("p"):
            return None
        pid = int(pref[1:])
    except (ValueError, AttributeError):
        return None
    return pid if hmac.compare_digest(firma, _firma(pid)) else None


def _firma_medico(medico_id: int) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), f"tg-vinculo-medico:{medico_id}".encode(),
                    hashlib.sha256).hexdigest()[:20]


def token_vinculo_medico(medico_id: int) -> str:
    return f"m{medico_id}-{_firma_medico(medico_id)}"


def medico_de_token(token: str) -> int | None:
    try:
        pref, firma = token.strip().split("-", 1)
        if not pref.startswith("m"):
            return None
        mid = int(pref[1:])
    except (ValueError, AttributeError):
        return None
    return mid if hmac.compare_digest(firma, _firma_medico(mid)) else None


def chat_de_medico(db: Session, medico_id: int) -> TelegramChat | None:
    return db.scalar(select(TelegramChat).where(TelegramChat.medico_id == medico_id)
                     .order_by(TelegramChat.vinculado_en.desc().nullslast()))


def chat_de_paciente(db: Session, paciente_id: int) -> TelegramChat | None:
    return db.scalar(select(TelegramChat).where(TelegramChat.paciente_id == paciente_id)
                     .order_by(TelegramChat.vinculado_en.desc().nullslast()))


# --------------------------------------------------------------------------
# Envío
# --------------------------------------------------------------------------


def notificar(db: Session, paciente: Paciente | None, tipo: str, mensaje: str,
              cita: Cita | None = None) -> Notificacion:
    """Registra la notificación y la envía por Telegram si hay chat vinculado.

    Nunca lanza excepción: un fallo de envío no debe romper la acción del usuario.
    """
    from . import telegram_bot as tg  # import diferido: evita ciclo con el bot

    n = Notificacion(paciente_id=paciente.id if paciente else None,
                     medico_id=cita.medico_id if cita else None,
                     cita_id=cita.id if cita else None,
                     canal="telegram", tipo=tipo, mensaje=mensaje, estado_envio="pendiente")
    db.add(n)
    db.flush()
    try:
        chat = chat_de_paciente(db, paciente.id) if paciente else None
        if not chat or not tg.configurado():
            n.estado_envio = "sin_canal"
        else:
            m = tg.enviar(db, chat, mensaje, automatico=True)
            if m.error:
                n.estado_envio = "error"
            else:
                n.estado_envio = "enviado"
                n.enviado_en = datetime.now().astimezone()
    except Exception:
        log.exception("No se pudo enviar la notificación %s", tipo)
        n.estado_envio = "error"
    db.commit()
    return n


def _cuando(cita: Cita) -> str:
    from .templating import fecha_larga  # formato en español
    f = fecha_larga(cita.fecha_hora)
    return f"{f[:1].lower()}{f[1:]} a las {cita.fecha_hora:%H:%M}"


def _sala(cita: Cita) -> str:
    return f"{settings.BASE_URL}/paciente/consulta/{cita.id}"


# --------------------------------------------------------------------------
# Eventos de la plataforma
# --------------------------------------------------------------------------


def cita_confirmada(db: Session, cita: Cita) -> None:
    tipo = f" ({cita.tipo_consulta.nombre})" if cita.tipo_consulta else ""
    texto = (f"✅ Cita confirmada{tipo}\n"
             f"Profesional: {cita.medico.nombre_completo}\n"
             f"Fecha: {_cuando(cita)}\n\n"
             f"Recuerde registrar su consentimiento antes de la consulta. "
             f"Le enviaremos un recordatorio un día antes y una hora antes.\n"
             f"Cuestionario previo (2–3 min): {settings.BASE_URL}/paciente/cita/{cita.id}/cuestionario\n"
             f"Sala: {_sala(cita)}")
    notificar(db, cita.paciente, "cita_confirmada", texto, cita)


def cita_cancelada(db: Session, cita: Cita) -> None:
    texto = (f"❌ Su teleconsulta con {cita.medico.nombre_completo} del {_cuando(cita)} "
             f"fue cancelada. Puede agendar una nueva desde el portal: {settings.BASE_URL}/paciente/agendar")
    notificar(db, cita.paciente, "cita_cancelada", texto, cita)


def consulta_iniciada(db: Session, cita: Cita) -> None:
    texto = (f"🩺 {cita.medico.nombre_completo} ya inició su teleconsulta y le espera en la sala.\n"
             f"Entrar: {_sala(cita)}")
    notificar(db, cita.paciente, "consulta_iniciada", texto, cita)


def receta_emitida(db: Session, cita: Cita, receta) -> None:
    meds = "\n".join(f"• {m.medicamento} — {m.dosis or ''} {m.frecuencia or ''} {m.duracion or ''}".rstrip()
                     for m in receta.medicamentos)
    texto = (f"💊 Nueva receta digital {receta.codigo_qr}\n{meds}\n\n"
             f"Verificación para farmacia: {settings.BASE_URL}/receta/{receta.codigo_qr}\n"
             f"Escriba /recetas para recibir el código QR.")
    notificar(db, cita.paciente, "receta_emitida", texto, cita)


def resumen_disponible(db: Session, cita: Cita) -> None:
    texto = (f"📄 El resumen de su consulta del {_cuando(cita)} ya fue revisado por "
             f"{cita.medico.nombre_completo}. Escriba /resumen para verlo aquí, "
             f"o consúltelo en su historial: {settings.BASE_URL}/paciente/historial")
    notificar(db, cita.paciente, "resumen_disponible", texto, cita)


# --------------------------------------------------------------------------
# Recordatorios automáticos
# --------------------------------------------------------------------------


def _ya_enviada(db: Session, cita_id: int, *tipos: str) -> bool:
    return db.scalar(select(Notificacion.id).where(
        Notificacion.cita_id == cita_id, Notificacion.tipo.in_(tipos)).limit(1)) is not None


def _naive_local(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.astimezone().replace(tzinfo=None) if dt.tzinfo else dt


def revisar_recordatorios(db: Session, ahora: datetime | None = None) -> int:
    """Envía los recordatorios que correspondan. Devuelve cuántos se enviaron.

    - 1 h antes: a toda cita programada que empiece en los próximos 70 minutos.
    - 24 h antes: a las citas de las próximas 24 h, salvo que se hayan reservado
      con menos de 24 h de anticipación (ya recibieron la confirmación) o que ya
      toque el de 1 h.
    """
    ahora = ahora or datetime.now()
    citas = db.scalars(select(Cita).where(
        Cita.estado == "programada", Cita.fecha_hora > ahora,
        Cita.fecha_hora <= ahora + VENTANA_24H)).all()
    enviados = 0
    for cita in citas:
        falta = cita.fecha_hora - ahora
        if falta <= VENTANA_1H:
            if not _ya_enviada(db, cita.id, "recordatorio_1h"):
                minutos = max(1, int(falta.total_seconds() // 60))
                c = cita.consentimiento
                extra = "" if (c and c.vigente) else "\nAún no ha registrado su consentimiento; puede hacerlo desde el portal."
                notificar(db, cita.paciente, "recordatorio_1h",
                          f"⏰ Su teleconsulta con {cita.medico.nombre_completo} empieza en {minutos} min "
                          f"({cita.fecha_hora:%H:%M}).\nEntrar a la sala: {_sala(cita)}{extra}", cita)
                enviados += 1
        elif not _ya_enviada(db, cita.id, "recordatorio_24h", "recordatorio_1h"):
            creada = _naive_local(cita.creado_en)
            if creada and cita.fecha_hora - creada < VENTANA_24H:
                continue
            pend = "" if cita.cuestionario else (
                f"\nAún no responde el cuestionario previo: {settings.BASE_URL}/paciente/cita/{cita.id}/cuestionario")
            notificar(db, cita.paciente, "recordatorio_24h",
                      f"📅 Recordatorio: mañana tiene teleconsulta con {cita.medico.nombre_completo}, "
                      f"{_cuando(cita)}.\nDetalles: {settings.BASE_URL}/paciente/cita/{cita.id}{pend}", cita)
            enviados += 1
    return enviados


_stop = threading.Event()
_hilo: threading.Thread | None = None
estado_recordatorios = {"activo": False, "ultima_revision": None, "enviados": 0, "error": None}


def _bucle() -> None:
    estado_recordatorios["activo"] = True
    while not _stop.is_set():
        try:
            with SessionLocal() as db:
                estado_recordatorios["enviados"] += revisar_recordatorios(db)
            estado_recordatorios["ultima_revision"] = datetime.now()
            estado_recordatorios["error"] = None
        except Exception as e:
            log.warning("Revisión de recordatorios falló: %s", type(e).__name__)
            estado_recordatorios["error"] = type(e).__name__
        _stop.wait(max(15, settings.RECORDATORIOS_INTERVALO_S))
    estado_recordatorios["activo"] = False


def iniciar_recordatorios() -> None:
    global _hilo
    if not settings.RECORDATORIOS_ACTIVOS or (_hilo and _hilo.is_alive()):
        return
    _stop.clear()
    _hilo = threading.Thread(target=_bucle, name="recordatorios", daemon=True)
    _hilo.start()


def detener_recordatorios() -> None:
    _stop.set()
