"""Integración con Telegram: recepción de mensajes (long polling) y envío de respuestas.

Se usa *long polling* (getUpdates) y no webhook porque la aplicación corre en localhost:
Telegram no puede llamar a una dirección local. El sondeo corre en un hilo de segundo plano
que se arranca con la aplicación (ver `iniciar()` en el lifespan de main.py).

Solo se usa la biblioteca estándar (urllib), así que no hay dependencias nuevas.
El token nunca se escribe en logs ni en mensajes de error.
"""
from __future__ import annotations

import json
import logging
import socket
import threading
import urllib.error
import urllib.request
import uuid
from datetime import datetime

from sqlalchemy import func, select

from .config import settings
from .db import Base, SessionLocal, engine
from .telegram_models import TelegramChat, TelegramMensaje

log = logging.getLogger("mediqa.telegram")

LIMITE_TEXTO = 4000  # Telegram admite 4096; dejamos margen

_TIPOS_MEDIA = {
    "photo": "foto", "voice": "nota de voz", "audio": "audio", "video": "video",
    "video_note": "video corto", "document": "documento", "sticker": "sticker",
    "location": "ubicación", "contact": "contacto", "animation": "GIF",
}


class TelegramError(Exception):
    def __init__(self, mensaje: str, codigo: int | None = None):
        super().__init__(mensaje)
        self.codigo = codigo


class _Estado:
    """Estado visible en el panel de administración."""

    def __init__(self) -> None:
        self.activo = False
        self.bot_username: str | None = None
        self.bot_nombre: str | None = None
        self.ultimo_error: str | None = None
        self.ultimo_sondeo: datetime | None = None
        self.recibidos = 0


estado = _Estado()
_stop = threading.Event()
_hilo: threading.Thread | None = None


def configurado() -> bool:
    return bool(settings.TELEGRAM_BOT_TOKEN)


# --------------------------------------------------------------------------
# API de Telegram
# --------------------------------------------------------------------------


def llamar(metodo: str, payload: dict | None = None, timeout: float = 15) -> dict | list | bool:
    url = f"{settings.TELEGRAM_API_BASE}/bot{settings.TELEGRAM_BOT_TOKEN}/{metodo}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload or {}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            cuerpo = json.load(r)
    except urllib.error.HTTPError as e:
        try:
            cuerpo = json.load(e)
        except Exception:
            raise TelegramError(f"HTTP {e.code}", e.code) from None
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError):
        # No se propaga `e` tal cual: su texto podría incluir la URL (y con ella el token).
        raise TelegramError("Sin conexión con Telegram") from None
    if not cuerpo.get("ok"):
        raise TelegramError(cuerpo.get("description", "Error de Telegram"), cuerpo.get("error_code"))
    return cuerpo["result"]


# --------------------------------------------------------------------------
# Persistencia
# --------------------------------------------------------------------------


def _describir(msg: dict) -> str:
    texto = msg.get("text") or msg.get("caption")
    if texto:
        return texto
    for clave, etiqueta in _TIPOS_MEDIA.items():
        if clave in msg:
            return f"[{etiqueta}]"
    return "[mensaje no compatible]"


def _nombre(remitente: dict, chat: dict) -> str:
    partes = [remitente.get("first_name") or chat.get("first_name"),
              remitente.get("last_name") or chat.get("last_name")]
    n = " ".join(p for p in partes if p).strip()
    return n or remitente.get("username") or "Sin nombre"


def registrar_entrante(update: dict) -> TelegramChat | None:
    """Guarda un mensaje recibido (y responde el saludo automático a /start)."""
    msg = update.get("message")
    if not msg or msg.get("chat", {}).get("type") != "private":
        return None  # solo conversaciones privadas con el bot
    remitente = msg.get("from") or {}
    if remitente.get("is_bot"):
        return None

    texto = _describir(msg)[:LIMITE_TEXTO * 2]
    cuando = datetime.fromtimestamp(msg["date"]).astimezone()

    with SessionLocal() as db:
        if db.scalar(select(TelegramMensaje.id).where(TelegramMensaje.update_id == update["update_id"])):
            return None  # ya procesado (Telegram puede reenviar tras un reinicio)

        chat = db.scalar(select(TelegramChat).where(TelegramChat.chat_id == msg["chat"]["id"]))
        if not chat:
            chat = TelegramChat(chat_id=msg["chat"]["id"], no_leidos=0)
            db.add(chat)
        chat.username = remitente.get("username")
        chat.nombre = _nombre(remitente, msg["chat"])
        chat.ultimo_texto = texto
        chat.ultimo_en = cuando
        chat.no_leidos = (chat.no_leidos or 0) + 1
        chat.archivado = False  # un mensaje nuevo devuelve la conversación a la bandeja
        db.flush()
        db.add(TelegramMensaje(
            chat_id=chat.id, direccion="entrante", texto=texto,
            update_id=update["update_id"], telegram_msg_id=msg.get("message_id"), creado_en=cuando,
        ))
        db.commit()
        db.refresh(chat)

        # Respuesta automática según el rol del bot (comandos, vinculación, LLM).
        try:
            from .bot_comandos import procesar
            procesar(db, chat, texto)
        except Exception:
            db.rollback()
            log.exception("No se pudo generar la respuesta automática")
        return chat


def enviar(db, chat: TelegramChat, texto: str, usuario_id: int | None = None,
           automatico: bool = False) -> TelegramMensaje:
    """Envía un mensaje al chat y lo guarda (con el error, si Telegram lo rechaza)."""
    m = TelegramMensaje(chat_id=chat.id, direccion="saliente", texto=texto,
                        enviado_por=usuario_id, automatico=automatico)
    try:
        r = llamar("sendMessage", {"chat_id": chat.chat_id, "text": texto})
        m.telegram_msg_id = r.get("message_id") if isinstance(r, dict) else None
    except TelegramError as e:
        m.error = str(e)[:300]
    db.add(m)
    db.flush()
    chat.ultimo_texto = ("Tú: " if not automatico else "Bot: ") + texto
    chat.ultimo_en = datetime.now().astimezone()
    db.commit()
    db.refresh(m)
    return m


def enviar_foto(db, chat: TelegramChat, png: bytes, leyenda: str = "") -> TelegramMensaje:
    """Envía una imagen PNG (p. ej. el QR de una receta) como multipart/form-data."""
    limite = "----mediqa" + uuid.uuid4().hex
    partes = []
    for nombre, valor in (("chat_id", str(chat.chat_id)), ("caption", leyenda)):
        partes.append(f"--{limite}\r\nContent-Disposition: form-data; name=\"{nombre}\"\r\n\r\n{valor}\r\n".encode())
    partes.append(f"--{limite}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"receta.png\"\r\n"
                  "Content-Type: image/png\r\n\r\n".encode() + png + b"\r\n")
    partes.append(f"--{limite}--\r\n".encode())
    m = TelegramMensaje(chat_id=chat.id, direccion="saliente", texto=f"[imagen] {leyenda}", automatico=True)
    req = urllib.request.Request(
        f"{settings.TELEGRAM_API_BASE}/bot{settings.TELEGRAM_BOT_TOKEN}/sendPhoto",
        data=b"".join(partes), headers={"Content-Type": f"multipart/form-data; boundary={limite}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            cuerpo = json.load(r)
        if not cuerpo.get("ok"):
            m.error = (cuerpo.get("description") or "Error de Telegram")[:300]
        else:
            m.telegram_msg_id = cuerpo["result"].get("message_id")
    except urllib.error.HTTPError as e:
        m.error = f"HTTP {e.code}"
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError):
        m.error = "Sin conexión con Telegram"
    db.add(m)
    db.flush()
    chat.ultimo_texto = "Bot: [imagen]"
    chat.ultimo_en = datetime.now().astimezone()
    db.commit()
    return m


# --------------------------------------------------------------------------
# Hilo de sondeo
# --------------------------------------------------------------------------


def _offset_inicial() -> int | None:
    try:
        with SessionLocal() as db:
            mx = db.scalar(select(func.max(TelegramMensaje.update_id)))
        return mx + 1 if mx is not None else None
    except Exception:
        return None


def _bucle() -> None:
    offset = _offset_inicial()
    preparado = False
    while not _stop.is_set():
        try:
            if not preparado:
                me = llamar("getMe")
                estado.bot_username = me.get("username")
                estado.bot_nombre = me.get("first_name")
                # Si hubiera un webhook activo, getUpdates fallaría con 409.
                llamar("deleteWebhook", {"drop_pending_updates": False})
                preparado = True
                log.info("Bot de Telegram conectado: @%s", estado.bot_username)

            payload = {"timeout": 25, "allowed_updates": ["message"]}
            if offset is not None:
                payload["offset"] = offset
            updates = llamar("getUpdates", payload, timeout=40)
            estado.ultimo_sondeo = datetime.now().astimezone()
            estado.ultimo_error = None
            for up in updates:
                try:
                    registrar_entrante(up)
                    estado.recibidos += 1
                except Exception:
                    log.exception("No se pudo procesar el update %s", up.get("update_id"))
                offset = up["update_id"] + 1
        except TelegramError as e:
            estado.ultimo_error = f"{e}" + (f" (código {e.codigo})" if e.codigo else "")
            if e.codigo == 401:
                preparado = False
                _stop.wait(60)  # token inválido: no insistir
            else:
                if e.codigo == 409:
                    preparado = False  # reintenta deleteWebhook
                _stop.wait(5)
        except Exception:
            log.exception("Error inesperado en el sondeo de Telegram")
            estado.ultimo_error = "Error interno (ver consola)"
            _stop.wait(5)
    estado.activo = False


def iniciar() -> None:
    """Crea las tablas que falten y arranca el hilo de sondeo (si hay token)."""
    global _hilo
    try:
        Base.metadata.create_all(
            engine, tables=[TelegramChat.__table__, TelegramMensaje.__table__]
        )
        # Columnas agregadas después de la primera versión (bases ya existentes).
        from sqlalchemy import text
        with engine.begin() as con:
            con.execute(text("ALTER TABLE telegram_chat ADD COLUMN IF NOT EXISTS paciente_id BIGINT "
                             "REFERENCES paciente(id) ON DELETE SET NULL"))
            con.execute(text("ALTER TABLE telegram_chat ADD COLUMN IF NOT EXISTS vinculado_en TIMESTAMPTZ"))
            con.execute(text("CREATE INDEX IF NOT EXISTS ix_telegram_chat_paciente_id ON telegram_chat (paciente_id)"))
            con.execute(text("ALTER TABLE telegram_chat ADD COLUMN IF NOT EXISTS medico_id BIGINT "
                             "REFERENCES medico(id) ON DELETE SET NULL"))
            con.execute(text("CREATE INDEX IF NOT EXISTS ix_telegram_chat_medico_id ON telegram_chat (medico_id)"))
    except Exception as e:  # base de datos aún no disponible / sin seed
        log.warning("No se pudieron crear las tablas de Telegram: %s", type(e).__name__)
    if not configurado():
        log.warning("TELEGRAM_BOT_TOKEN no está definido: la integración con Telegram queda inactiva.")
        return
    if _hilo and _hilo.is_alive():
        return
    _stop.clear()
    estado.activo = True
    _hilo = threading.Thread(target=_bucle, name="telegram-poll", daemon=True)
    _hilo.start()


def detener() -> None:
    _stop.set()
