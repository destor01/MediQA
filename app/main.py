"""MediQA — aplicación FastAPI.

Prototipo funcional de plataforma de telemedicina para atención médica primaria
con aseguramiento de la calidad asistido por inteligencia artificial.
"""
from __future__ import annotations

import io
from contextlib import asynccontextmanager
from datetime import datetime

import qrcode
from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .models import Receta, Usuario
from . import notificaciones, preconsulta, telegram_bot
from .routers import admin, medico, paciente, sala_ws, telegram_admin
from .security import auditar, crear_sesion, usuario_actual, verify_password
from .templating import render

@asynccontextmanager
async def lifespan(_app: FastAPI):
    preconsulta.asegurar_esquema()  # tabla del cuestionario previo en bases existentes
    telegram_bot.iniciar()   # crea tablas de Telegram si faltan y arranca el sondeo del bot
    notificaciones.iniciar_recordatorios()  # recordatorios de citas 24 h / 1 h
    yield
    notificaciones.detener_recordatorios()
    telegram_bot.detener()


app = FastAPI(title="MediQA", docs_url="/api/docs", redoc_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory="app/static"), name="static")

app.include_router(paciente.router)
app.include_router(medico.router)
app.include_router(admin.router)
app.include_router(telegram_admin.router)
app.include_router(sala_ws.router)

INICIO_POR_ROL = {
    "paciente": "/paciente",
    "medico": "/medico",
    "administrador": "/admin",
}


# --------------------------------------------------------------------------
# Raíz y autenticación
# --------------------------------------------------------------------------


@app.get("/", response_class=HTMLResponse)
def raiz(request: Request, db: Session = Depends(get_db)):
    u = usuario_actual(request, db)
    if u:
        return RedirectResponse(INICIO_POR_ROL[u.rol], status_code=303)
    return RedirectResponse("/entrar", status_code=303)


@app.get("/entrar", response_class=HTMLResponse)
def entrar_form(request: Request, db: Session = Depends(get_db), error: str | None = None):
    u = usuario_actual(request, db)
    if u:
        return RedirectResponse(INICIO_POR_ROL[u.rol], status_code=303)
    return render("auth/entrar.html", {"request": request, "usuario": None, "error": error})


@app.post("/entrar")
def entrar(
    request: Request,
    correo: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    usuario = db.scalar(select(Usuario).where(Usuario.correo == correo.strip().lower()))
    if not usuario or not verify_password(password, usuario.password_hash) or not usuario.activo:
        auditar(db, None, "inicio_sesion_fallido", "usuario", None, f"correo={correo}",
                request.client.host if request.client else None)
        return render(
            "auth/entrar.html",
            {"request": request, "usuario": None, "error": "Credenciales incorrectas. Verifique el correo y la contraseña."},
            status_code=401,
        )

    usuario.ultimo_acceso = datetime.now()
    db.commit()
    auditar(db, usuario, "inicio_sesion", "usuario", usuario.id, None,
            request.client.host if request.client else None)

    resp = RedirectResponse(INICIO_POR_ROL[usuario.rol], status_code=303)
    resp.set_cookie(settings.SESSION_COOKIE, crear_sesion(usuario), httponly=True,
                    samesite="lax", max_age=settings.SESSION_MAX_AGE)
    return resp


@app.get("/salir")
def salir(request: Request, db: Session = Depends(get_db)):
    u = usuario_actual(request, db)
    if u:
        auditar(db, u, "cierre_sesion", "usuario", u.id)
    resp = RedirectResponse("/entrar", status_code=303)
    resp.delete_cookie(settings.SESSION_COOKIE)
    return resp


@app.get("/registro", response_class=HTMLResponse)
def registro_form(request: Request):
    """RF-01 — registro de pacientes."""
    return render("auth/registro.html", {"request": request, "usuario": None})


@app.post("/registro")
def registro(
    request: Request,
    nombres: str = Form(...),
    apellidos: str = Form(...),
    correo: str = Form(...),
    telefono: str = Form(""),
    fecha_nacimiento: str = Form(""),
    direccion: str = Form(""),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    from datetime import date as _date

    from .models import Paciente
    from .security import hash_password

    correo = correo.strip().lower()
    if db.scalar(select(Usuario).where(Usuario.correo == correo)):
        return render(
            "auth/registro.html",
            {"request": request, "usuario": None, "error": "Ese correo ya está registrado."},
            status_code=400,
        )

    u = Usuario(correo=correo, password_hash=hash_password(password), rol="paciente")
    db.add(u)
    db.flush()
    fnac = None
    if fecha_nacimiento:
        try:
            fnac = _date.fromisoformat(fecha_nacimiento)
        except ValueError:
            fnac = None
    db.add(Paciente(usuario_id=u.id, nombres=nombres.strip(), apellidos=apellidos.strip(),
                    correo=correo, telefono=telefono or None, fecha_nacimiento=fnac,
                    direccion=direccion or None))
    db.commit()
    auditar(db, u, "registro_paciente", "usuario", u.id)

    resp = RedirectResponse("/paciente", status_code=303)
    resp.set_cookie(settings.SESSION_COOKIE, crear_sesion(u), httponly=True,
                    samesite="lax", max_age=settings.SESSION_MAX_AGE)
    return resp


# --------------------------------------------------------------------------
# Verificación pública de recetas (RF-22)
# --------------------------------------------------------------------------


@app.get("/receta/{codigo}", response_class=HTMLResponse)
def verificar_receta(codigo: str, request: Request, db: Session = Depends(get_db)):
    """Página que abre el código QR. Verifica la existencia y validez del registro
    en la plataforma; no expone información clínica sensible innecesaria (regla 4.3)."""
    receta = db.scalar(select(Receta).where(Receta.codigo_qr == codigo))
    auditar(db, None, "verificacion_receta", "receta", codigo,
            "encontrada" if receta else "no encontrada",
            request.client.host if request.client else None)
    return render(
        "publico/verificar.html",
        {"request": request, "usuario": None, "receta": receta, "codigo": codigo},
        status_code=200 if receta else 404,
    )


@app.get("/receta/{codigo}/qr.png")
def receta_qr(codigo: str):
    img = qrcode.make(f"{settings.BASE_URL}/receta/{codigo}", box_size=8, border=1)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return Response(buf.getvalue(), media_type="image/png",
                    headers={"Cache-Control": "public, max-age=86400"})
