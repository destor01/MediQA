"""Portal del paciente — RF-01, 06, 08, 09, 13, 24, 26."""
from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import citas as svc_citas
from .. import gcal, notificaciones, preconsulta
from .. import telegram_bot as tg
from ..agenda import franjas_del_dia, proximos_dias
from ..config import settings
from ..db import get_db
from ..deps import redirect, solo_paciente
from ..models import (
    AnalisisConsulta,
    Cita,
    Consentimiento,
    Consulta,
    Medico,
    Receta,
    RegistroClinico,
    TipoConsulta,
    Usuario,
)
from ..qa_engine import cargar_resumen
from ..security import auditar
from ..templating import render

router = APIRouter(prefix="/paciente", tags=["paciente"])


def ctx(request: Request, usuario: Usuario, **extra):
    base = {"request": request, "usuario": usuario, "seccion": extra.pop("seccion", "")}
    base.update(extra)
    return base


def _mis_citas(db: Session, paciente_id: int):
    return db.scalars(
        select(Cita).where(Cita.paciente_id == paciente_id).order_by(Cita.fecha_hora)
    ).all()


def _vigente(cita: Cita, ahora: datetime | None = None) -> bool:
    """Cita por atender: futura, o de hoy aunque su hora ya pasó si aún no se finalizó
    (con la agenda libre se reserva «ahora mismo» y debe seguir visible para entrar)."""
    if cita.estado not in ("programada", "en_curso"):
        return False
    ahora = ahora or datetime.now()
    return cita.fecha_hora >= ahora or cita.fecha_hora.date() == ahora.date()


def _cita_propia(db: Session, cita_id: int, paciente_id: int) -> Cita:
    cita = db.get(Cita, cita_id)
    if not cita or cita.paciente_id != paciente_id:
        # Mínimo privilegio: sin revelar existencia (prueba de acceso horizontal, 7.4).
        raise HTTPException(404, "No encontrado")
    return cita


# --------------------------------------------------------------------------
# Inicio
# --------------------------------------------------------------------------


@router.get("", response_class=HTMLResponse)
def inicio(request: Request, u: Usuario = Depends(solo_paciente), db: Session = Depends(get_db)):
    p = u.paciente
    citas = _mis_citas(db, p.id)
    proximas = [c for c in citas if _vigente(c)]
    pasadas = [c for c in citas if c.estado == "finalizada"]

    recetas = db.scalars(
        select(Receta).join(RegistroClinico).join(Consulta).join(Cita)
        .where(Cita.paciente_id == p.id, Receta.estado == "vigente")
        .order_by(Receta.emitida_en.desc())
    ).all()

    return render("paciente/inicio.html", ctx(
        request, u, seccion="inicio",
        proxima=proximas[0] if proximas else None,
        proximas=proximas, total_consultas=len(pasadas), recetas=recetas[:3],
        ultimas=list(reversed(pasadas))[:3],
        telegram=_telegram_ctx(db, p.id),
    ))


def _telegram_ctx(db: Session, paciente_id: int) -> dict:
    chat = notificaciones.chat_de_paciente(db, paciente_id)
    token = notificaciones.token_vinculo(paciente_id)
    bot = tg.estado.bot_username
    return {
        "configurado": tg.configurado(), "chat": chat, "token": token, "bot": bot,
        "enlace": f"https://t.me/{bot}?start={token}" if bot else None,
    }


@router.post("/telegram/desvincular")
def telegram_desvincular(u: Usuario = Depends(solo_paciente), db: Session = Depends(get_db)):
    chat = notificaciones.chat_de_paciente(db, u.paciente.id)
    if chat:
        chat.paciente_id = None
        chat.vinculado_en = None
        db.commit()
        auditar(db, u, "telegram_desvinculado", "paciente", u.paciente.id)
    return redirect("/paciente")


# --------------------------------------------------------------------------
# Agendar cita
# --------------------------------------------------------------------------


@router.get("/agendar", response_class=HTMLResponse)
def agendar_form(
    request: Request,
    medico_id: int | None = None,
    dia: str | None = None,
    error: str = "",
    u: Usuario = Depends(solo_paciente),
    db: Session = Depends(get_db),
):
    medicos = db.scalars(select(Medico).order_by(Medico.apellidos)).all()
    tipos = db.scalars(select(TipoConsulta).where(TipoConsulta.activo.is_(True))
                       .order_by(TipoConsulta.codigo)).all()
    dias = proximos_dias()
    seleccionado = medicos[0] if medicos and medico_id is None else (
        db.get(Medico, medico_id) if medico_id else None
    )
    dia_sel = date.fromisoformat(dia) if dia else dias[0]
    franjas = franjas_del_dia(db, seleccionado.id, dia_sel) if seleccionado else []

    return render("paciente/agendar.html", ctx(
        request, u, seccion="agendar", medicos=medicos, tipos=tipos, dias=dias,
        medico_sel=seleccionado, dia_sel=dia_sel, franjas=franjas,
        agenda_libre=settings.AGENDA_LIBRE, error=error,
    ))


@router.get("/agendar/franjas", response_class=HTMLResponse)
def agendar_franjas(
    request: Request,
    medico_id: int,
    dia: str,
    u: Usuario = Depends(solo_paciente),
    db: Session = Depends(get_db),
):
    """Fragmento HTML — pensado para intercambiarse con htmx (hx-get / hx-target)."""
    franjas = franjas_del_dia(db, medico_id, date.fromisoformat(dia))
    return render("paciente/_franjas.html",
                                      {"request": request, "franjas": franjas, "usuario": u})


@router.post("/agendar")
def agendar(
    request: Request,
    medico_id: int = Form(...),
    tipo_consulta_id: int = Form(...),
    franja: str = Form(...),
    motivo: str = Form(""),
    u: Usuario = Depends(solo_paciente),
    db: Session = Depends(get_db),
):
    try:
        cuando = datetime.fromisoformat(franja).replace(second=0, microsecond=0)
    except ValueError:
        return redirect(f"/paciente/agendar?medico_id={medico_id}&error=hora")

    # RF-07 — verificación de doble reserva antes de insertar.
    choque = db.scalar(select(Cita).where(
        Cita.medico_id == medico_id, Cita.fecha_hora == cuando, Cita.estado != "cancelada"))
    if choque:
        return redirect(f"/paciente/agendar?medico_id={medico_id}&dia={cuando.date()}&error=ocupada")

    cita = Cita(paciente_id=u.paciente.id, medico_id=medico_id, tipo_consulta_id=tipo_consulta_id,
                fecha_hora=cuando, estado="programada", motivo=motivo.strip() or None)
    db.add(cita)
    db.flush()
    db.add(svc_citas.nueva_consulta(cita))
    db.commit()
    auditar(db, u, "cita_reservada", "cita", cita.id, f"{cuando:%Y-%m-%d %H:%M}")
    # RF-11 (Google Calendar) y confirmación por Telegram. Nunca bloquean la reserva.
    svc_citas.al_reservar(db, cita, u)
    return redirect(f"/paciente/cita/{cita.id}/cuestionario?nueva=1")


# --------------------------------------------------------------------------
# Citas
# --------------------------------------------------------------------------


@router.get("/citas", response_class=HTMLResponse)
def citas(request: Request, u: Usuario = Depends(solo_paciente), db: Session = Depends(get_db)):
    todas = _mis_citas(db, u.paciente.id)
    ahora = datetime.now()
    return render("paciente/citas.html", ctx(
        request, u, seccion="citas",
        proximas=[c for c in todas if _vigente(c, ahora)],
        anteriores=list(reversed([c for c in todas if not _vigente(c, ahora)])),
    ))


@router.get("/cita/{cita_id}", response_class=HTMLResponse)
def cita_detalle(
    cita_id: int,
    request: Request,
    nueva: int = 0,
    u: Usuario = Depends(solo_paciente),
    db: Session = Depends(get_db),
):
    cita = _cita_propia(db, cita_id, u.paciente.id)
    return render("paciente/cita.html", ctx(
        request, u, seccion="citas", cita=cita,
        mensaje="Cita reservada. Falta registrar su consentimiento antes de la teleconsulta." if nueva else None,
        mensaje_tono="ok",
    ))


# --------------------------------------------------------------------------
# Cuestionario previo (triaje asistido)
# --------------------------------------------------------------------------


@router.get("/cita/{cita_id}/cuestionario", response_class=HTMLResponse)
def cuestionario_form(cita_id: int, request: Request, nueva: int = 0,
                      u: Usuario = Depends(solo_paciente), db: Session = Depends(get_db)):
    cita = _cita_propia(db, cita_id, u.paciente.id)
    if cita.estado not in ("programada",):
        return redirect(f"/paciente/cita/{cita.id}")
    respuestas, _ = preconsulta.cargar(cita.cuestionario)
    if not respuestas and cita.motivo:
        respuestas = {"sintoma_principal": cita.motivo}
    return render("paciente/cuestionario.html", ctx(
        request, u, seccion="citas", cita=cita, preguntas=preconsulta.preguntas_para(cita),
        respuestas=respuestas, nueva=nueva,
    ))


@router.post("/cita/{cita_id}/cuestionario", response_class=HTMLResponse)
async def cuestionario_enviar(cita_id: int, request: Request,
                              u: Usuario = Depends(solo_paciente), db: Session = Depends(get_db)):
    cita = _cita_propia(db, cita_id, u.paciente.id)
    if cita.estado != "programada":
        return redirect(f"/paciente/cita/{cita.id}")
    form = await request.form()
    respuestas, faltantes = preconsulta.leer_formulario(cita, form)
    if faltantes:
        return render("paciente/cuestionario.html", ctx(
            request, u, seccion="citas", cita=cita, preguntas=preconsulta.preguntas_para(cita),
            respuestas=respuestas, nueva=0, error="; ".join(faltantes),
        ), status_code=400)
    c = preconsulta.guardar(db, cita, respuestas)
    auditar(db, u, "cuestionario_previo_enviado", "cita", cita.id,
            "con signos de alarma" if c.alarma else None)
    preconsulta.procesar_en_segundo_plano(c.id)
    alarmas = respuestas.get("alarmas") or []
    return render("paciente/cuestionario_enviado.html", ctx(
        request, u, seccion="citas", cita=cita, alarma=bool(alarmas), alarmas=alarmas,
        autolesion=any("hacerse daño" in a for a in alarmas),
    ))


@router.get("/cita/{cita_id}/cita.ics")
def cita_ics(cita_id: int, u: Usuario = Depends(solo_paciente), db: Session = Depends(get_db)):
    """Archivo de calendario para agregar la cita a Google, Outlook o Apple Calendar."""
    cita = _cita_propia(db, cita_id, u.paciente.id)
    return Response(gcal.generar_ics(cita, "paciente"), media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="teleconsulta-{cita.id}.ics"'})


@router.post("/cita/{cita_id}/consentimiento")
def consentimiento(
    cita_id: int,
    request: Request,
    grabacion: str = Form(""),
    transcripcion: str = Form(""),
    analisis_qa: str = Form(""),
    u: Usuario = Depends(solo_paciente),
    db: Session = Depends(get_db),
):
    """RF-26 — el consentimiento es un componente funcional, no un trámite.

    Sin él la consulta se realiza igual, pero no se captura audio ni se ejecuta
    ningún análisis de QA (documento 6.1).
    """
    cita = _cita_propia(db, cita_id, u.paciente.id)
    c = cita.consentimiento or Consentimiento(cita_id=cita.id, paciente_id=u.paciente.id)
    c.grabacion = grabacion == "1"
    c.transcripcion = transcripcion == "1"
    c.analisis_qa = analisis_qa == "1"
    c.otorgado_en = datetime.now() if any([c.grabacion, c.transcripcion, c.analisis_qa]) else None
    c.revocado_en = None
    db.add(c)
    db.commit()
    auditar(db, u, "consentimiento_actualizado", "cita", cita.id,
            f"grabacion={c.grabacion} transcripcion={c.transcripcion} analisis={c.analisis_qa}")
    return redirect(f"/paciente/cita/{cita_id}")


@router.post("/cita/{cita_id}/revocar-consentimiento")
def revocar(cita_id: int, u: Usuario = Depends(solo_paciente), db: Session = Depends(get_db)):
    cita = _cita_propia(db, cita_id, u.paciente.id)
    if cita.consentimiento:
        cita.consentimiento.revocado_en = datetime.now()
        db.commit()
        auditar(db, u, "consentimiento_revocado", "cita", cita.id)
    return redirect(f"/paciente/cita/{cita_id}")


@router.post("/cita/{cita_id}/cancelar")
def cancelar(cita_id: int, u: Usuario = Depends(solo_paciente), db: Session = Depends(get_db)):
    cita = _cita_propia(db, cita_id, u.paciente.id)
    if cita.estado == "programada":
        cita.estado = "cancelada"
        db.commit()
        auditar(db, u, "cita_cancelada", "cita", cita.id)
        svc_citas.al_cancelar(db, cita, u)
    return redirect("/paciente/citas")


# --------------------------------------------------------------------------
# Teleconsulta
# --------------------------------------------------------------------------


@router.get("/consulta/{cita_id}", response_class=HTMLResponse)
def sala(cita_id: int, request: Request, u: Usuario = Depends(solo_paciente),
         db: Session = Depends(get_db)):
    """RF-13 — acceso a la videoconferencia desde la cita correspondiente."""
    cita = _cita_propia(db, cita_id, u.paciente.id)
    auditar(db, u, "acceso_teleconsulta", "cita", cita.id)
    return render("paciente/sala.html", ctx(
        request, u, seccion="citas", cita=cita, consulta=cita.consulta,
    ))


# --------------------------------------------------------------------------
# Historial y recetas (RF-24)
# --------------------------------------------------------------------------


@router.get("/historial", response_class=HTMLResponse)
def historial(request: Request, u: Usuario = Depends(solo_paciente), db: Session = Depends(get_db)):
    consultas = db.scalars(
        select(Consulta).join(Cita)
        .where(Cita.paciente_id == u.paciente.id, Consulta.estado == "finalizada")
        .order_by(Consulta.inicio_real.desc())
    ).all()
    return render("paciente/historial.html", ctx(
        request, u, seccion="historial", consultas=consultas,
    ))


@router.get("/historial/{consulta_id}", response_class=HTMLResponse)
def historial_detalle(consulta_id: int, request: Request, u: Usuario = Depends(solo_paciente),
                      db: Session = Depends(get_db)):
    consulta = db.get(Consulta, consulta_id)
    if not consulta or consulta.cita.paciente_id != u.paciente.id:
        raise HTTPException(404, "No encontrado")

    analisis: AnalisisConsulta | None = consulta.analisis
    # El paciente sólo ve el resumen si un médico lo revisó y aprobó (6.1).
    resumen = cargar_resumen(analisis.resumen_aprobado) if analisis and analisis.estado_revision in (
        "aprobado", "modificado") else []

    auditar(db, u, "consulta_historial", "consulta", consulta.id)
    return render("paciente/consulta_detalle.html", ctx(
        request, u, seccion="historial", consulta=consulta, registro=consulta.registro,
        resumen=resumen, analisis=analisis,
    ))


@router.get("/recetas", response_class=HTMLResponse)
def recetas(request: Request, u: Usuario = Depends(solo_paciente), db: Session = Depends(get_db)):
    lista = db.scalars(
        select(Receta).join(RegistroClinico).join(Consulta).join(Cita)
        .where(Cita.paciente_id == u.paciente.id)
        .order_by(Receta.emitida_en.desc())
    ).all()
    return render("paciente/recetas.html", ctx(
        request, u, seccion="recetas", recetas=lista,
    ))
