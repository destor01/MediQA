"""Lógica del bot de Telegram: sus tres roles definidos en la propuesta.

  1. Notificaciones y recordatorios  → `notificaciones.py` (envío saliente).
  2. Consulta de historial y recetas → comandos /citas, /recetas, /historial, /resumen.
  3. Canal conversacional con el LLM → mensajes libres, respondidos por Claude con el
     contexto del propio paciente. Si no hay ANTHROPIC_API_KEY, el mensaje queda en
     la bandeja del administrador para respuesta humana (comportamiento anterior).

Alcance deliberadamente acotado: el bot NO da orientación médica general ni
diagnósticos; ante síntomas sugiere agendar una teleconsulta y ante una urgencia
indica acudir a un servicio presencial.
"""
from __future__ import annotations

import io
import json
import logging
import socket
import urllib.error
import urllib.request
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .models import AnalisisConsulta, Cita, Consulta, Medico, Paciente, Receta, RegistroClinico
from .notificaciones import medico_de_token, paciente_de_token
from .qa_engine import cargar_resumen
from .security import auditar
from .telegram_models import TelegramChat, TelegramMensaje

log = logging.getLogger("mediqa.bot")

AYUDA = (
    "Puedo ayudarle con:\n"
    "/citas — sus próximas teleconsultas\n"
    "/recetas — recetas vigentes con su código QR\n"
    "/historial — sus últimas consultas\n"
    "/resumen — el resumen revisado de su última consulta (o /resumen 2, 3…)\n"
    "/desvincular — dejar de recibir avisos en este chat\n\n"
    "También puede escribirme con normalidad sobre sus citas, recetas o el uso de la plataforma. "
    "No doy diagnósticos ni orientación médica: para eso agende una teleconsulta."
)

AYUDA_MEDICO = (
    "Comandos para profesionales:\n"
    "/agenda — sus teleconsultas de hoy y mañana, con el estado de la pre-consulta\n"
    "/desvincular — dejar de recibir avisos en este chat\n\n"
    "Le enviaré aquí el análisis previo de cada paciente en cuanto responda su cuestionario."
)

SIN_VINCULO = (
    "Este chat aún no está vinculado a una cuenta de paciente.\n"
    "Entre al portal de MediQA → Inicio → «Notificaciones por Telegram» y pulse "
    "«Vincular Telegram». Así recibirá recordatorios y podrá consultar sus citas y recetas aquí."
)


def _fmt(dt: datetime) -> str:
    from .templating import fecha_larga
    return f"{fecha_larga(dt)}, {dt:%H:%M}"


# --------------------------------------------------------------------------
# Consultas a la base del paciente
# --------------------------------------------------------------------------


def _proximas(db: Session, pid: int):
    return db.scalars(select(Cita).where(
        Cita.paciente_id == pid, Cita.estado.in_(("programada", "en_curso")),
        Cita.fecha_hora >= datetime.now().replace(hour=0, minute=0, second=0, microsecond=0),
    ).order_by(Cita.fecha_hora).limit(5)).all()


def _recetas(db: Session, pid: int, limite: int = 3):
    return db.scalars(select(Receta).join(RegistroClinico).join(Consulta).join(Cita).where(
        Cita.paciente_id == pid, Receta.estado == "vigente",
    ).order_by(Receta.emitida_en.desc()).limit(limite)).all()


def _consultas(db: Session, pid: int, limite: int = 5):
    return db.scalars(select(Consulta).join(Cita).where(
        Cita.paciente_id == pid, Consulta.estado == "finalizada",
    ).order_by(Consulta.inicio_real.desc().nullslast()).limit(limite)).all()


def _texto_citas(db: Session, pid: int) -> str:
    citas = _proximas(db, pid)
    if not citas:
        return f"No tiene teleconsultas programadas. Puede agendar en {settings.BASE_URL}/paciente/agendar"
    partes = ["Sus próximas teleconsultas:"]
    for c in citas:
        consent = "consentimiento registrado" if c.consentimiento and c.consentimiento.vigente else "consentimiento pendiente"
        tipo = f" · {c.tipo_consulta.nombre}" if c.tipo_consulta else ""
        partes.append(f"\n• {_fmt(c.fecha_hora)} — {c.medico.nombre_completo}{tipo}\n"
                      f"  {consent} · sala: {settings.BASE_URL}/paciente/consulta/{c.id}")
    return "\n".join(partes)


def _texto_historial(db: Session, pid: int) -> str:
    consultas = _consultas(db, pid)
    if not consultas:
        return "Aún no tiene consultas finalizadas."
    partes = ["Sus últimas consultas:"]
    for i, c in enumerate(consultas, 1):
        cita = c.cita
        a = c.analisis
        resumen = " · resumen disponible (/resumen %d)" % i if a and a.estado_revision in ("aprobado", "modificado") else ""
        dx = c.registro.diagnostico if c.registro and c.registro.diagnostico else None
        partes.append(f"\n{i}. {_fmt(c.inicio_real or cita.fecha_hora)} — {cita.medico.nombre_completo}"
                      + (f"\n   Diagnóstico registrado: {dx}" if dx else "") + resumen)
    return "\n".join(partes)


def _texto_resumen(db: Session, pid: int, n: int = 1) -> str:
    consultas = _consultas(db, pid, limite=max(n, 5))
    if len(consultas) < n:
        return "No encontré esa consulta. Escriba /historial para ver la lista."
    c = consultas[n - 1]
    a: AnalisisConsulta | None = c.analisis
    if not a or a.estado_revision not in ("aprobado", "modificado") or not a.resumen_aprobado:
        return ("El resumen de esa consulta todavía no ha sido revisado por su médico. "
                "Le avisaremos por aquí cuando esté disponible.")
    secciones = cargar_resumen(a.resumen_aprobado)
    cuerpo = "\n\n".join(f"{titulo}:\n{contenido}" for _k, titulo, contenido in secciones if contenido)
    return (f"Resumen de su consulta del {_fmt(c.inicio_real or c.cita.fecha_hora)} con "
            f"{c.cita.medico.nombre_completo} (revisado por el médico):\n\n{cuerpo}")


# --------------------------------------------------------------------------
# Procesamiento de un mensaje entrante
# --------------------------------------------------------------------------


def procesar(db: Session, chat: TelegramChat, texto: str) -> None:
    """Decide la respuesta automática a un mensaje entrante (si corresponde)."""
    from . import telegram_bot as tg

    t = texto.strip()
    if not t or t.startswith("["):  # fotos, stickers… quedan para el administrador
        return
    partes = t.split()
    comando = partes[0].lower().split("@")[0] if t.startswith("/") else None

    if comando == "/start" and len(partes) > 1 and medico_de_token(partes[1]):
        mid = medico_de_token(partes[1])
        m = db.get(Medico, mid)
        if m:
            for otro in db.scalars(select(TelegramChat).where(TelegramChat.medico_id == mid,
                                                             TelegramChat.id != chat.id)):
                otro.medico_id = None
            chat.medico_id = mid
            chat.vinculado_en = datetime.now().astimezone()
            chat.no_leidos = 0
            db.commit()
            auditar(db, m.usuario, "telegram_vinculado", "medico", mid, f"chat {chat.chat_id}")
            tg.enviar(db, chat, f"Hola, {m.nombre_completo}. Su cuenta profesional quedó vinculada.\n\n{AYUDA_MEDICO}",
                      automatico=True)
        return

    if chat.medico_id and not chat.paciente_id:
        _procesar_medico(db, chat, comando)
        return

    if comando == "/start":
        token = partes[1] if len(partes) > 1 else ""
        pid = paciente_de_token(token) if token else None
        if pid and db.get(Paciente, pid):
            # Un paciente = un chat activo: se libera cualquier vínculo anterior.
            for otro in db.scalars(select(TelegramChat).where(TelegramChat.paciente_id == pid,
                                                             TelegramChat.id != chat.id)):
                otro.paciente_id = None
            chat.paciente_id = pid
            chat.vinculado_en = datetime.now().astimezone()
            chat.no_leidos = 0
            db.commit()
            p = db.get(Paciente, pid)
            auditar(db, p.usuario, "telegram_vinculado", "paciente", pid, f"chat {chat.chat_id}")
            tg.enviar(db, chat, f"Hola, {p.nombres}. Su cuenta de MediQA quedó vinculada a este chat. "
                                f"Aquí recibirá confirmaciones y recordatorios de sus citas.\n\n{AYUDA}",
                      automatico=True)
        elif token:
            tg.enviar(db, chat, "El enlace de vinculación no es válido. Genere uno nuevo desde el portal.",
                      automatico=True)
        else:
            extra = f"\n\n{AYUDA}" if chat.paciente_id else f"\n\n{SIN_VINCULO}"
            tg.enviar(db, chat, settings.TELEGRAM_BIENVENIDA + extra, automatico=True)
        return

    if comando in ("/ayuda", "/help"):
        tg.enviar(db, chat, AYUDA if chat.paciente_id else SIN_VINCULO, automatico=True)
        return

    if comando and not chat.paciente_id:
        tg.enviar(db, chat, SIN_VINCULO, automatico=True)
        return

    pid = chat.paciente_id
    if comando == "/citas":
        tg.enviar(db, chat, _texto_citas(db, pid), automatico=True)
    elif comando == "/historial":
        tg.enviar(db, chat, _texto_historial(db, pid), automatico=True)
    elif comando == "/resumen":
        n = int(partes[1]) if len(partes) > 1 and partes[1].isdigit() and int(partes[1]) > 0 else 1
        tg.enviar(db, chat, _texto_resumen(db, pid, n), automatico=True)
        auditar(db, db.get(Paciente, pid).usuario, "telegram_resumen_consultado", "paciente", pid)
    elif comando == "/recetas":
        recetas = _recetas(db, pid)
        if not recetas:
            tg.enviar(db, chat, "No tiene recetas vigentes.", automatico=True)
        for r in recetas:
            meds = "\n".join(f"• {m.medicamento} — {m.dosis or ''} {m.frecuencia or ''} {m.duracion or ''}".rstrip()
                             for m in r.medicamentos)
            leyenda = (f"Receta {r.codigo_qr} · {r.emitida_en.astimezone():%d/%m/%Y}\n{meds}\n"
                       f"Verificación: {settings.BASE_URL}/receta/{r.codigo_qr}")
            tg.enviar_foto(db, chat, _png_qr(r.codigo_qr), leyenda[:1000])
    elif comando == "/desvincular":
        chat.paciente_id = None
        chat.vinculado_en = None
        db.commit()
        tg.enviar(db, chat, "Listo, este chat ya no está vinculado. No recibirá más avisos aquí.",
                  automatico=True)
    elif comando:
        tg.enviar(db, chat, "No reconozco ese comando.\n\n" + AYUDA, automatico=True)
    else:
        _conversar(db, chat, t)


def _procesar_medico(db: Session, chat: TelegramChat, comando: str | None) -> None:
    """Chat vinculado a un médico: agenda y avisos. Mensajes libres → bandeja del admin."""
    from datetime import timedelta

    from . import telegram_bot as tg

    if comando in ("/start", "/ayuda", "/help"):
        tg.enviar(db, chat, AYUDA_MEDICO, automatico=True)
    elif comando == "/agenda":
        hoy = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        citas = db.scalars(select(Cita).where(
            Cita.medico_id == chat.medico_id, Cita.fecha_hora >= hoy,
            Cita.fecha_hora < hoy + timedelta(days=2), Cita.estado.in_(("programada", "en_curso")),
        ).order_by(Cita.fecha_hora)).all()
        if not citas:
            tg.enviar(db, chat, "No tiene teleconsultas programadas para hoy ni mañana.", automatico=True)
            return
        lineas = ["Sus próximas teleconsultas:"]
        for c in citas:
            q = c.cuestionario
            pre = "🚨 pre-consulta con alarma" if q and q.alarma else ("pre-consulta lista" if q else "sin cuestionario")
            tipo = f" · {c.tipo_consulta.codigo}" if c.tipo_consulta else ""
            lineas.append(f"\n• {_fmt(c.fecha_hora)} — {c.paciente.nombre_completo}{tipo}\n  {pre} · "
                          f"{settings.BASE_URL}/medico/consulta/{c.id}")
        tg.enviar(db, chat, "\n".join(lineas), automatico=True)
    elif comando == "/desvincular":
        chat.medico_id = None
        chat.vinculado_en = None
        db.commit()
        tg.enviar(db, chat, "Listo, este chat ya no está vinculado a su cuenta profesional.", automatico=True)
    elif comando:
        tg.enviar(db, chat, "No reconozco ese comando.\n\n" + AYUDA_MEDICO, automatico=True)


def _png_qr(codigo: str) -> bytes:
    import qrcode
    img = qrcode.make(f"{settings.BASE_URL}/receta/{codigo}", box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# --------------------------------------------------------------------------
# Canal conversacional (Claude)
# --------------------------------------------------------------------------

SISTEMA = """Eres el asistente de Telegram de MediQA, una plataforma de teleconsulta de atención primaria en Guatemala.
Respondes en español, de forma breve, cálida y clara (máximo ~120 palabras, texto plano sin Markdown).

Tu alcance está estrictamente limitado a:
- Las citas, recetas y resúmenes aprobados del paciente que aparecen en el CONTEXTO.
- Cómo usar la plataforma: agendar, dar consentimiento, entrar a la sala, ver historial, verificar recetas.
- Recordarle los comandos /citas, /recetas, /historial y /resumen cuando sean útiles.

Reglas obligatorias:
- NO das diagnósticos, ni orientación médica general, ni recomiendas o ajustas medicamentos o dosis.
  Si el paciente describe síntomas o hace preguntas clínicas, sugiere agendar una teleconsulta
  ({base}/paciente/agendar) o escribir a su médico en su próxima consulta.
- Si menciona una posible urgencia (dificultad para respirar, dolor de pecho, sangrado abundante,
  pérdida de conciencia, ideas de hacerse daño, etc.), indícale que acuda de inmediato a un servicio
  de emergencia presencial o llame a los servicios de emergencia locales.
- Solo puedes repetir información clínica que esté en el CONTEXTO (que ya fue revisada por un médico). No inventes datos.
- Si no sabes algo o no está en el contexto, dilo y ofrece que un miembro del equipo le responderá.
"""


def _contexto(db: Session, pid: int | None) -> str:
    if not pid:
        return "El chat NO está vinculado a ningún paciente: no tienes datos personales. Invítalo a vincularlo desde el portal (Inicio → Notificaciones por Telegram)."
    p = db.get(Paciente, pid)
    lineas = [f"Paciente: {p.nombre_completo}. Fecha y hora actual: {_fmt(datetime.now())}."]
    lineas.append(_texto_citas(db, pid))
    recetas = _recetas(db, pid)
    if recetas:
        lineas.append("Recetas vigentes:")
        for r in recetas:
            meds = "; ".join(f"{m.medicamento} {m.dosis or ''} {m.frecuencia or ''} {m.duracion or ''}".strip()
                             for m in r.medicamentos)
            lineas.append(f"- {r.codigo_qr} ({r.emitida_en.astimezone():%d/%m/%Y}): {meds}. Indicaciones: {r.indicaciones or '—'}")
    else:
        lineas.append("Sin recetas vigentes.")
    lineas.append(_texto_resumen(db, pid, 1))
    return "\n".join(lineas)


def llm_configurado() -> bool:
    return bool(settings.ANTHROPIC_API_KEY)


def _llamar_claude(sistema: str, mensajes: list[dict], max_tokens: int = 400) -> str:
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=json.dumps({"model": settings.ANTHROPIC_MODEL, "max_tokens": max_tokens,
                         "system": sistema, "messages": mensajes}).encode(),
        headers={"Content-Type": "application/json", "x-api-key": settings.ANTHROPIC_API_KEY,
                 "anthropic-version": "2023-06-01"},
    )
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            cuerpo = json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Claude respondió HTTP {e.code}") from None
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError):
        raise RuntimeError("Sin conexión con la API de Claude") from None
    return "".join(b.get("text", "") for b in cuerpo.get("content", []) if b.get("type") == "text").strip()


def _conversar(db: Session, chat: TelegramChat, texto: str) -> None:
    from . import telegram_bot as tg

    if not llm_configurado():
        return  # queda en la bandeja del administrador (respuesta humana)

    # Historial reciente del chat como conversación (alternando roles).
    previos = db.scalars(select(TelegramMensaje).where(TelegramMensaje.chat_id == chat.id)
                         .order_by(TelegramMensaje.id.desc()).limit(12)).all()
    mensajes: list[dict] = []
    for m in reversed(previos):
        rol = "user" if m.direccion == "entrante" else "assistant"
        if m.error or not m.texto:
            continue
        if mensajes and mensajes[-1]["role"] == rol:
            mensajes[-1]["content"] += "\n" + m.texto
        else:
            mensajes.append({"role": rol, "content": m.texto})
    while mensajes and mensajes[0]["role"] != "user":
        mensajes.pop(0)
    if not mensajes or mensajes[-1]["role"] != "user":
        mensajes.append({"role": "user", "content": texto})

    sistema = SISTEMA.format(base=settings.BASE_URL) + "\n\nCONTEXTO:\n" + _contexto(db, chat.paciente_id)
    try:
        respuesta = _llamar_claude(sistema, mensajes)
    except Exception as e:
        log.warning("Canal conversacional no disponible: %s", e)
        return  # el administrador lo verá en la bandeja
    if respuesta:
        tg.enviar(db, chat, respuesta[:4000], automatico=True)
        chat.no_leidos = 0  # atendido automáticamente
        db.commit()
