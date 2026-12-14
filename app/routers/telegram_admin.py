"""Panel de administración — bandeja de conversaciones del bot de Telegram."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import telegram_bot as tg
from ..db import get_db
from ..deps import solo_admin
from ..models import TelegramChat, TelegramMensaje, Usuario
from ..security import auditar
from ..templating import render

router = APIRouter(prefix="/admin/telegram", tags=["admin-telegram"])


def _local(dt):
    return dt.astimezone() if dt else None


def _chat_json(c: TelegramChat) -> dict:
    ult = _local(c.ultimo_en)
    return {
        "id": c.id, "nombre": c.nombre, "username": c.username,
        "iniciales": "".join(p[0] for p in c.nombre.split()[:2]).upper() or "?",
        "ultimo_texto": c.ultimo_texto or "", "no_leidos": c.no_leidos or 0,
        "archivado": bool(c.archivado),
        "ultimo_en": ult.isoformat() if ult else None,
        "ultimo_hora": ult.strftime("%H:%M") if ult else "",
        "ultimo_fecha": ult.strftime("%d/%m/%Y") if ult else "",
    }


def _mensaje_json(m: TelegramMensaje, autores: dict[int, str]) -> dict:
    dt = _local(m.creado_en)
    return {
        "id": m.id, "direccion": m.direccion, "texto": m.texto, "error": m.error,
        "automatico": bool(m.automatico),
        "autor": autores.get(m.enviado_por) if m.enviado_por else None,
        "hora": dt.strftime("%H:%M") if dt else "",
        "fecha": dt.strftime("%d/%m/%Y") if dt else "",
    }


def _autores(db: Session, mensajes: list[TelegramMensaje]) -> dict[int, str]:
    ids = {m.enviado_por for m in mensajes if m.enviado_por}
    if not ids:
        return {}
    return {u.id: u.nombre_completo for u in db.scalars(select(Usuario).where(Usuario.id.in_(ids)))}


def _estado_bot() -> dict:
    e = tg.estado
    return {
        "configurado": tg.configurado(), "activo": e.activo,
        "bot_username": e.bot_username, "bot_nombre": e.bot_nombre,
        "error": e.ultimo_error, "recibidos": e.recibidos,
        "ultimo_sondeo": _local(e.ultimo_sondeo).strftime("%H:%M:%S") if e.ultimo_sondeo else None,
    }


def _lista_chats(db: Session, archivados: bool) -> list[TelegramChat]:
    return db.scalars(
        select(TelegramChat).where(TelegramChat.archivado.is_(archivados))
        .order_by(TelegramChat.ultimo_en.desc().nullslast(), TelegramChat.id.desc())
    ).all()


def _chat_o_404(db: Session, chat_id: int) -> TelegramChat:
    c = db.get(TelegramChat, chat_id)
    if not c:
        raise HTTPException(status_code=404, detail="No encontrado")
    return c


def _mensajes_desde(db: Session, chat: TelegramChat, despues: int) -> list[dict]:
    ms = db.scalars(
        select(TelegramMensaje).where(TelegramMensaje.chat_id == chat.id, TelegramMensaje.id > despues)
        .order_by(TelegramMensaje.id)
    ).all()
    autores = _autores(db, ms)
    return [_mensaje_json(m, autores) for m in ms]


# --------------------------------------------------------------------------


@router.get("", response_class=HTMLResponse)
def bandeja(request: Request, u: Usuario = Depends(solo_admin), db: Session = Depends(get_db)):
    return render("admin/telegram.html", {
        "request": request, "usuario": u, "seccion": "telegram",
        "inicial": {
            "chats": [_chat_json(c) for c in _lista_chats(db, False)],
            "archivados": [_chat_json(c) for c in _lista_chats(db, True)],
            "bot": _estado_bot(),
        },
    })


@router.get("/estado.json")
def estado(chat: int | None = None, despues: int = 0, u: Usuario = Depends(solo_admin),
           db: Session = Depends(get_db)):
    """Sondeo del panel: lista de chats, estado del bot y mensajes nuevos del chat abierto."""
    mensajes: list[dict] = []
    if chat:
        c = _chat_o_404(db, chat)
        mensajes = _mensajes_desde(db, c, despues)
        if c.no_leidos:  # el chat está abierto en pantalla: se considera leído
            c.no_leidos = 0
            db.commit()
    return {
        "chats": [_chat_json(c) for c in _lista_chats(db, False)],
        "archivados": [_chat_json(c) for c in _lista_chats(db, True)],
        "bot": _estado_bot(), "mensajes": mensajes,
    }


@router.get("/{chat_id}/mensajes.json")
def historial(chat_id: int, u: Usuario = Depends(solo_admin), db: Session = Depends(get_db)):
    c = _chat_o_404(db, chat_id)
    mensajes = _mensajes_desde(db, c, 0)
    if c.no_leidos:
        c.no_leidos = 0
        db.commit()
    return {"chat": _chat_json(c), "mensajes": mensajes}


@router.post("/{chat_id}/enviar")
def enviar(chat_id: int, request: Request, texto: str = Form(...),
           u: Usuario = Depends(solo_admin), db: Session = Depends(get_db)):
    c = _chat_o_404(db, chat_id)
    texto = texto.strip()
    if not texto:
        return JSONResponse({"ok": False, "error": "El mensaje está vacío."}, status_code=400)
    if len(texto) > tg.LIMITE_TEXTO:
        return JSONResponse({"ok": False, "error": f"Máximo {tg.LIMITE_TEXTO} caracteres."}, status_code=400)
    if not tg.configurado():
        return JSONResponse({"ok": False, "error": "Falta TELEGRAM_BOT_TOKEN."}, status_code=503)
    m = tg.enviar(db, c, texto, usuario_id=u.id)
    auditar(db, u, "telegram_respuesta", "telegram_chat", c.id,
            "enviada" if not m.error else f"falló: {m.error}",
            request.client.host if request.client else None)
    return {"ok": not m.error, "error": m.error, "mensaje": _mensaje_json(m, {u.id: u.nombre_completo})}


@router.post("/{chat_id}/archivar")
def archivar(chat_id: int, request: Request, u: Usuario = Depends(solo_admin),
             db: Session = Depends(get_db)):
    c = _chat_o_404(db, chat_id)
    c.archivado = not c.archivado
    db.commit()
    auditar(db, u, "telegram_archivar" if c.archivado else "telegram_desarchivar",
            "telegram_chat", c.id, None, request.client.host if request.client else None)
    return {"ok": True, "archivado": c.archivado}
