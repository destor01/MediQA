"""Portal médico — RF-05, 10, 13 a 21, 25, 27 a 41."""
from __future__ import annotations

import json
import logging
import random
import shutil
import threading
from datetime import date, datetime, time, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.datastructures import UploadFile
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import citas as svc_citas
from .. import gcal, notificaciones, preconsulta
from .. import telegram_bot as tg
from .. import transcripcion_assembly as stt
from ..config import settings
from ..db import SessionLocal, get_db
from ..deps import redirect, solo_medico
from ..models import (
    AnalisisConsulta,
    Auditoria,
    Cita,
    Consulta,
    Disponibilidad,
    Paciente,
    ProtocoloItem,
    ProtocoloQA,
    Receta,
    RecetaMedicamento,
    RegistroClinico,
    ResultadoIndicador,
    ResultadoItemQA,
    Usuario,
)
from ..qa_engine import (
    SECCIONES_RESUMEN,
    cargar_resumen,
    ejecutar_analisis,
    generar_borrador_resumen,
    parsear_transcripcion,
    transcribir_audio,
)
from ..security import auditar
from ..templating import render

router = APIRouter(prefix="/medico", tags=["medico"])

DURACION_NOMINAL_MIN = 12  # ver finalizar()


# --------------------------------------------------------------------------
# Contexto común
# --------------------------------------------------------------------------


def ctx(request: Request, u: Usuario, db: Session, **extra):
    m = u.medico
    hoy = date.today()
    pendientes_hoy = db.scalar(select(func.count()).select_from(Cita).where(
        Cita.medico_id == m.id, Cita.estado.in_(("programada", "en_curso")),
        Cita.fecha_hora >= datetime.combine(hoy, time(0, 0)),
        Cita.fecha_hora < datetime.combine(hoy + timedelta(days=1), time(0, 0)),
    )) or 0
    por_revisar = db.scalar(select(func.count()).select_from(AnalisisConsulta)
                            .join(Consulta).join(Cita).where(
        Cita.medico_id == m.id, AnalisisConsulta.estado_revision == "pendiente")) or 0

    base = {"request": request, "usuario": u, "medico": m,
            "pendientes_hoy": pendientes_hoy, "por_revisar": por_revisar,
            "seccion": extra.pop("seccion", "")}
    base.update(extra)
    return base


def _cita_propia(db: Session, cita_id: int, medico_id: int) -> Cita:
    cita = db.get(Cita, cita_id)
    if not cita or cita.medico_id != medico_id:
        raise HTTPException(404, "No encontrado")
    return cita


def _asegurar_consulta(db: Session, cita: Cita) -> Consulta:
    """La consulta y su registro clínico se crean bajo demanda, de modo que
    cualquier punto de entrada (abrir la sala, guardar notas, emitir receta)
    funcione aunque la cita se haya creado sin ellos."""
    if not cita.consulta:
        db.add(svc_citas.nueva_consulta(cita))
        db.commit()
        db.refresh(cita)
    if not cita.consulta.registro:
        db.add(RegistroClinico(consulta_id=cita.consulta.id, motivo=cita.motivo))
        db.commit()
        db.refresh(cita.consulta)
    return cita.consulta


def _protocolo_de(db: Session, cita: Cita) -> ProtocoloQA | None:
    if not cita.tipo_consulta_id:
        return None
    return db.scalar(select(ProtocoloQA).where(
        ProtocoloQA.tipo_consulta_id == cita.tipo_consulta_id,
        ProtocoloQA.activo.is_(True)).order_by(ProtocoloQA.version.desc()))


def _items_de(db: Session, protocolo: ProtocoloQA | None):
    if not protocolo:
        return []
    return db.scalars(select(ProtocoloItem).where(
        ProtocoloItem.protocolo_id == protocolo.id).order_by(ProtocoloItem.orden)).all()


# --------------------------------------------------------------------------
# Agenda (RF-10)
# --------------------------------------------------------------------------


@router.get("", response_class=HTMLResponse)
def agenda(request: Request, dia: str | None = None,
           u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    m = u.medico
    d = date.fromisoformat(dia) if dia else date.today()
    citas = db.scalars(select(Cita).where(
        Cita.medico_id == m.id,
        Cita.fecha_hora >= datetime.combine(d, time(0, 0)),
        Cita.fecha_hora < datetime.combine(d + timedelta(days=1), time(0, 0)),
    ).order_by(Cita.fecha_hora)).all()

    proximas = db.scalars(select(Cita).where(
        Cita.medico_id == m.id, Cita.fecha_hora >= datetime.combine(d + timedelta(days=1), time(0, 0)),
        Cita.estado == "programada").order_by(Cita.fecha_hora).limit(6)).all()

    finalizadas = db.scalars(select(AnalisisConsulta).join(Consulta).join(Cita)
                             .where(Cita.medico_id == m.id)
                             .order_by(AnalisisConsulta.creado_en.desc()).limit(5)).all()
    icps = [float(a.icp) for a in finalizadas if a.icp is not None]

    token = notificaciones.token_vinculo_medico(m.id)
    bot = tg.estado.bot_username
    telegram = {"configurado": tg.configurado(), "chat": notificaciones.chat_de_medico(db, m.id),
                "token": token, "bot": bot, "enlace": f"https://t.me/{bot}?start={token}" if bot else None}
    return render("medico/agenda.html", ctx(
        request, u, db, seccion="agenda", dia=d, citas=citas, proximas=proximas, telegram=telegram,
        icp_promedio=round(sum(icps) / len(icps), 1) if icps else None,
        total_analisis=len(finalizadas),
        dia_anterior=d - timedelta(days=1), dia_siguiente=d + timedelta(days=1),
    ))


# --------------------------------------------------------------------------
# Disponibilidad (RF-05)
# --------------------------------------------------------------------------


@router.get("/disponibilidad", response_class=HTMLResponse)
def disponibilidad(request: Request, u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    bloques = db.scalars(select(Disponibilidad).where(Disponibilidad.medico_id == u.medico.id)
                         .order_by(Disponibilidad.dia_semana, Disponibilidad.hora_inicio)).all()
    return render("medico/disponibilidad.html", ctx(
        request, u, db, seccion="disponibilidad", bloques=bloques,
    ))


@router.post("/disponibilidad")
def agregar_disponibilidad(
    dia_semana: int = Form(...), hora_inicio: str = Form(...), hora_fin: str = Form(...),
    u: Usuario = Depends(solo_medico), db: Session = Depends(get_db),
):
    db.add(Disponibilidad(medico_id=u.medico.id, dia_semana=dia_semana,
                          hora_inicio=time.fromisoformat(hora_inicio),
                          hora_fin=time.fromisoformat(hora_fin), activo=True))
    db.commit()
    auditar(db, u, "disponibilidad_creada", "disponibilidad", None, f"día {dia_semana}")
    return redirect("/medico/disponibilidad")


@router.post("/disponibilidad/{bloque_id}/quitar")
def quitar_disponibilidad(bloque_id: int, u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    b = db.get(Disponibilidad, bloque_id)
    if b and b.medico_id == u.medico.id:
        db.delete(b)
        db.commit()
        auditar(db, u, "disponibilidad_eliminada", "disponibilidad", bloque_id)
    return redirect("/medico/disponibilidad")


# --------------------------------------------------------------------------
# Pacientes (RF-25)
# --------------------------------------------------------------------------


@router.get("/pacientes", response_class=HTMLResponse)
def pacientes(request: Request, u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    lista = db.scalars(select(Paciente).join(Cita, Cita.paciente_id == Paciente.id)
                       .where(Cita.medico_id == u.medico.id).distinct()
                       .order_by(Paciente.apellidos)).all()
    return render("medico/pacientes.html", ctx(
        request, u, db, seccion="pacientes", pacientes=lista,
    ))


@router.get("/paciente/{paciente_id}", response_class=HTMLResponse)
def paciente_detalle(paciente_id: int, request: Request,
                     u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    """RF-25 — sólo información histórica autorizada, es decir, de consultas
    atendidas por este mismo profesional."""
    p = db.get(Paciente, paciente_id)
    if not p:
        raise HTTPException(404, "No encontrado")
    citas = db.scalars(select(Cita).where(
        Cita.paciente_id == paciente_id, Cita.medico_id == u.medico.id)
        .order_by(Cita.fecha_hora.desc())).all()
    if not citas:
        raise HTTPException(404, "No encontrado")
    auditar(db, u, "consulta_historial_paciente", "paciente", paciente_id)
    return render("medico/paciente.html", ctx(
        request, u, db, seccion="pacientes", paciente=p, citas=citas,
    ))


# --------------------------------------------------------------------------
# Sala de consulta
# --------------------------------------------------------------------------


@router.get("/consulta/{cita_id}", response_class=HTMLResponse)
def consulta(cita_id: int, request: Request,
             u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    cita = _cita_propia(db, cita_id, u.medico.id)
    consulta = _asegurar_consulta(db, cita)
    registro = consulta.registro

    protocolo = _protocolo_de(db, cita)
    items = _items_de(db, protocolo)

    # Marcas manuales del médico durante la consulta.
    analisis = consulta.analisis
    marcados = set()
    if analisis:
        marcados = {r.item_id for r in analisis.resultados if r.ajustado_por_medico and r.detectado}

    historial = db.scalars(select(Consulta).join(Cita).where(
        Cita.paciente_id == cita.paciente_id, Cita.medico_id == u.medico.id,
        Consulta.estado == "finalizada", Consulta.id != consulta.id)
        .order_by(Consulta.inicio_real.desc()).limit(4)).all()

    pre_resp, pre_analisis = preconsulta.cargar(cita.cuestionario)
    return render("medico/consulta.html", ctx(
        request, u, db, seccion="agenda", cita=cita, consulta=consulta, registro=registro,
        pre=cita.cuestionario, pre_analisis=pre_analisis,
        pre_respuestas=preconsulta.respuestas_legibles(cita, pre_resp) if cita.cuestionario else [],
        protocolo=protocolo, items=items, marcados=marcados, historial=historial,
        inicio_ts=int(consulta.inicio_real.timestamp()) if consulta.inicio_real else None,
    ))


@router.post("/consulta/{cita_id}/preconsulta/analizar")
def preconsulta_reanalizar(cita_id: int, u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    """Vuelve a generar el análisis previo (p. ej. tras configurar la llave de Claude)."""
    cita = _cita_propia(db, cita_id, u.medico.id)
    if cita.cuestionario:
        try:
            preconsulta.analizar(db, cita.cuestionario)
            auditar(db, u, "preconsulta_reanalizada", "cita", cita.id, cita.cuestionario.analisis_origen)
        except Exception:
            db.rollback()
    return redirect(f"/medico/consulta/{cita_id}#preconsulta")


@router.post("/telegram/desvincular")
def telegram_desvincular(u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    chat = notificaciones.chat_de_medico(db, u.medico.id)
    if chat:
        chat.medico_id = None
        chat.vinculado_en = None
        db.commit()
        auditar(db, u, "telegram_desvinculado", "medico", u.medico.id)
    return redirect("/medico#telegram")


@router.post("/consulta/{cita_id}/iniciar")
def iniciar(cita_id: int, u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    cita = _cita_propia(db, cita_id, u.medico.id)
    consulta = _asegurar_consulta(db, cita)
    if consulta.estado == "pendiente":
        consulta.estado = "en_curso"
        consulta.inicio_real = datetime.now()
        cita.estado = "en_curso"
        # El registro de análisis se crea al inicio para alojar las marcas manuales.
        if not consulta.analisis:
            protocolo = _protocolo_de(db, cita)
            db.add(AnalisisConsulta(consulta_id=consulta.id,
                                    protocolo_id=protocolo.id if protocolo else None,
                                    estado_revision="pendiente"))
        db.commit()
        auditar(db, u, "consulta_iniciada", "consulta", consulta.id)
        notificaciones.consulta_iniciada(db, cita)
    return redirect(f"/medico/consulta/{cita_id}")


@router.get("/cita/{cita_id}/cita.ics")
def cita_ics(cita_id: int, u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    cita = _cita_propia(db, cita_id, u.medico.id)
    return Response(gcal.generar_ics(cita, "medico"), media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="teleconsulta-{cita.id}.ics"'})


@router.post("/consulta/{cita_id}/registro")
def guardar_registro(
    cita_id: int,
    motivo: str = Form(""), sintomas: str = Form(""), antecedentes: str = Form(""),
    diagnostico: str = Form(""), indicaciones: str = Form(""), seguimiento: str = Form(""),
    requiere_presencial: str = Form(""),
    u: Usuario = Depends(solo_medico), db: Session = Depends(get_db),
):
    """RF-14 a RF-19 — guardado del registro clínico (autosave desde el cliente)."""
    cita = _cita_propia(db, cita_id, u.medico.id)
    r = _asegurar_consulta(db, cita).registro
    r.motivo, r.sintomas, r.antecedentes = motivo, sintomas, antecedentes
    r.diagnostico, r.indicaciones, r.seguimiento = diagnostico, indicaciones, seguimiento
    cita.consulta.requiere_presencial = requiere_presencial == "1"
    db.commit()
    return HTMLResponse("<span>ok</span>")


@router.post("/consulta/{cita_id}/checklist")
def marcar_checklist(
    cita_id: int, item_id: int = Form(...), marcado: str = Form("0"),
    u: Usuario = Depends(solo_medico), db: Session = Depends(get_db),
):
    """Marca manual del médico sobre el checklist durante la consulta.

    Se guarda como resultado `ajustado_por_medico`, de modo que el motor de reglas
    no la sobrescriba al ejecutarse al finalizar (RF-34).
    """
    cita = _cita_propia(db, cita_id, u.medico.id)
    consulta = _asegurar_consulta(db, cita)
    analisis = consulta.analisis
    if not analisis:
        protocolo = _protocolo_de(db, cita)
        analisis = AnalisisConsulta(consulta_id=consulta.id,
                                    protocolo_id=protocolo.id if protocolo else None)
        db.add(analisis)
        db.flush()

    res = db.scalar(select(ResultadoItemQA).where(
        ResultadoItemQA.analisis_id == analisis.id, ResultadoItemQA.item_id == item_id))
    if not res:
        res = ResultadoItemQA(analisis_id=analisis.id, item_id=item_id)
        db.add(res)
    res.detectado = marcado == "1"
    res.ajustado_por_medico = True
    res.evidencia = "Marcado manualmente por el médico durante la consulta." if res.detectado else None
    res.confianza = None
    db.commit()
    return HTMLResponse("<span>ok</span>")


@router.get("/consulta/{cita_id}/stt-token")
def stt_token(cita_id: int, u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    """Token temporal para que el navegador del médico abra la transcripción en vivo."""
    cita = _cita_propia(db, cita_id, u.medico.id)
    k = cita.consentimiento
    if not (cita.consulta and cita.consulta.estado == "en_curso"):
        return JSONResponse({"ok": False, "error": "La consulta no está en curso."}, status_code=409)
    if not (k and k.permite_analisis):
        return JSONResponse({"ok": False, "error": "Sin consentimiento para transcribir."}, status_code=403)
    if not stt.configurado():
        return JSONResponse({"ok": False, "error": "Falta ASSEMBLYAI_API_KEY en el .env."}, status_code=503)
    try:
        return {"ok": True, "token": stt.token_streaming(), "url": stt.url_streaming()}
    except stt.ErrorTranscripcion as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=502)


@router.post("/consulta/{cita_id}/transcripcion/turno")
async def guardar_turno(cita_id: int, request: Request, u: Usuario = Depends(solo_medico),
                        db: Session = Depends(get_db)):
    """Guarda una frase final de la transcripción en vivo (médico o paciente)."""
    cita = _cita_propia(db, cita_id, u.medico.id)
    if not (cita.consulta and cita.consulta.estado == "en_curso"):
        return JSONResponse({"ok": False}, status_code=409)
    d = await request.json()
    if d.get("rol") not in ("medico", "paciente") or not str(d.get("texto", "")).strip():
        return JSONResponse({"ok": False}, status_code=400)
    stt.guardar_turno(cita.consulta.id, d["rol"], d.get("sesion", ""), int(d.get("orden", 0)),
                      int(d.get("t", 0)), str(d["texto"]).strip())
    return {"ok": True}


@router.get("/consulta/{cita_id}/transcripcion/vivo")
def transcripcion_vivo(cita_id: int, u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    cita = _cita_propia(db, cita_id, u.medico.id)
    if not cita.consulta:
        return {"texto": ""}
    return {"texto": stt.transcripcion_en_vivo(cita.consulta.id)}


@router.post("/consulta/{cita_id}/finalizar")
def finalizar(cita_id: int, u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    """Cierra la consulta y ejecuta el pipeline de QA (5.1)."""
    cita = _cita_propia(db, cita_id, u.medico.id)
    consulta = _asegurar_consulta(db, cita)
    if consulta.estado == "finalizada":
        return redirect(f"/medico/analisis/{consulta.analisis.id}" if consulta.analisis else "/medico")

    consulta.fin_real = datetime.now()
    if not consulta.inicio_real:
        # Si el médico finaliza sin haber pulsado «Iniciar consulta», no hay hora real
        # de inicio: se asume una duración nominal de 12 minutos para que QI-01 y los
        # reportes tengan un valor. Documentado en el README (Limitaciones conocidas).
        consulta.inicio_real = consulta.fin_real - timedelta(minutes=DURACION_NOMINAL_MIN)
    consulta.estado = "finalizada"
    cita.estado = "finalizada"
    db.commit()
    auditar(db, u, "consulta_finalizada", "consulta", consulta.id)

    consentimiento = cita.consentimiento
    analisis = consulta.analisis

    if not (consentimiento and consentimiento.permite_analisis):
        # Sin consentimiento no se ejecuta ningún análisis (6.1).
        auditar(db, u, "analisis_omitido", "consulta", consulta.id, "sin consentimiento vigente")
        return redirect(f"/medico/consulta/{cita_id}/cierre")

    if not analisis:
        protocolo = _protocolo_de(db, cita)
        analisis = AnalisisConsulta(consulta_id=consulta.id,
                                    protocolo_id=protocolo.id if protocolo else None)
        db.add(analisis)
        db.flush()

    db.commit()

    pistas = _pistas_grabadas(consulta.id)
    en_vivo = stt.transcripcion_en_vivo(consulta.id)
    if en_vivo:
        stt.borrar_en_vivo(consulta.id)
        _borrar_audio(consulta.id)
        auditar(db, u, "transcripcion_en_vivo", "consulta", consulta.id,
                f"AssemblyAI en tiempo real · {len(en_vivo.splitlines())} turnos")
        _analizar(db, u, cita, consulta, analisis, en_vivo)
        return redirect(f"/medico/consulta/{cita_id}/transcripcion")

    if pistas and stt.configurado():
        # Transcripción real: puede tardar, así que corre aparte y la pantalla de
        # transcripción espera a que termine.
        _TRANSCRIBIENDO[consulta.id] = {"estado": "transcribiendo", "detalle": None}
        threading.Thread(target=_transcribir_en_segundo_plano,
                         args=(consulta.id, analisis.id, u.id, pistas),
                         name=f"stt-{consulta.id}", daemon=True).start()
        auditar(db, u, "transcripcion_iniciada", "consulta", consulta.id,
                f"AssemblyAI · {len(pistas)} pista(s) de audio")
        return redirect(f"/medico/consulta/{cita_id}/transcripcion")

    if pistas:
        auditar(db, u, "transcripcion_omitida", "consulta", consulta.id,
                "hay audio grabado pero falta ASSEMBLYAI_API_KEY")
    _borrar_audio(consulta.id)
    _analizar(db, u, cita, consulta, analisis, "")
    return redirect(f"/medico/consulta/{cita_id}/transcripcion")


# --------------------------------------------------------------------------
# Speech-to-Text real (AssemblyAI) con el audio grabado en la videollamada
# --------------------------------------------------------------------------

log = logging.getLogger("mediqa.medico")

# consulta_id → {"estado": "transcribiendo" | "error", "detalle": str | None}
_TRANSCRIBIENDO: dict[int, dict] = {}


def _carpeta_audio(consulta_id: int) -> Path:
    return Path(settings.AUDIO_DIR) / f"consulta-{consulta_id}"


def _pistas_grabadas(consulta_id: int) -> list[stt.Pista]:
    meta = _carpeta_audio(consulta_id) / "pistas.json"
    if not meta.exists():
        return []
    try:
        datos = json.loads(meta.read_text(encoding="utf-8"))
    except ValueError:
        return []
    return [stt.Pista(rol=d["rol"], archivo=_carpeta_audio(consulta_id) / d["archivo"],
                      offset_ms=int(d.get("offset_ms", 0)))
            for d in datos if d.get("rol") in ("medico", "paciente")]


def _borrar_audio(consulta_id: int) -> None:
    shutil.rmtree(_carpeta_audio(consulta_id), ignore_errors=True)


@router.post("/consulta/{cita_id}/audio")
async def subir_audio(cita_id: int, request: Request, u: Usuario = Depends(solo_medico),
                      db: Session = Depends(get_db)):
    """Recibe las pistas de audio grabadas en el navegador del médico (antes de finalizar).

    Solo se aceptan si el paciente autorizó la grabación y la transcripción (6.1).
    """
    cita = _cita_propia(db, cita_id, u.medico.id)
    consulta = cita.consulta
    k = cita.consentimiento
    if not consulta or consulta.estado != "en_curso":
        return JSONResponse({"ok": False, "error": "La consulta no está en curso."}, status_code=409)
    if not (k and k.permite_analisis):
        return JSONResponse({"ok": False, "error": "Sin consentimiento para grabar."}, status_code=403)

    form = await request.form()
    try:
        meta = json.loads(form.get("meta") or "[]")
    except ValueError:
        meta = []
    carpeta = _carpeta_audio(consulta.id)
    shutil.rmtree(carpeta, ignore_errors=True)
    carpeta.mkdir(parents=True, exist_ok=True)
    guardadas, total = [], 0
    for i, m in enumerate(meta):
        archivo = form.get(f"pista{i}")
        if m.get("rol") not in ("medico", "paciente") or not isinstance(archivo, UploadFile):
            continue
        nombre = f"{i:02d}-{m['rol']}.webm"
        datos = await archivo.read()
        (carpeta / nombre).write_bytes(datos)
        total += len(datos)
        guardadas.append({"rol": m["rol"], "archivo": nombre, "offset_ms": int(m.get("offset_ms", 0))})
    (carpeta / "pistas.json").write_text(json.dumps(guardadas), encoding="utf-8")
    consulta.audio_ref = f"local:{carpeta.as_posix()}"
    db.commit()
    auditar(db, u, "audio_recibido", "consulta", consulta.id,
            f"{len(guardadas)} pista(s), {total // 1024} KB")
    return {"ok": True, "pistas": len(guardadas)}


def _transcribir_en_segundo_plano(consulta_id: int, analisis_id: int, usuario_id: int,
                                  pistas: list[stt.Pista]) -> None:
    db = SessionLocal()
    try:
        u = db.get(Usuario, usuario_id)
        analisis = db.get(AnalisisConsulta, analisis_id)
        consulta = db.get(Consulta, consulta_id)
        cita = consulta.cita
        try:
            texto = stt.transcribir_pistas(pistas)
            auditar(db, u, "transcripcion_assemblyai", "consulta", consulta.id,
                    f"{len(texto.splitlines())} turnos")
        except stt.ErrorTranscripcion as e:
            log.warning("Transcripción de la consulta %s falló: %s", consulta_id, e)
            _TRANSCRIBIENDO[consulta_id] = {"estado": "error", "detalle": str(e)}
            auditar(db, u, "transcripcion_fallida", "consulta", consulta.id, str(e)[:300])
            texto = ""  # sin transcripción: el reporte lo indica
        _analizar(db, u, cita, consulta, analisis, texto)
        if _TRANSCRIBIENDO.get(consulta_id, {}).get("estado") != "error":
            _TRANSCRIBIENDO.pop(consulta_id, None)
    except Exception as e:  # que la pantalla no se quede esperando para siempre
        log.exception("Error procesando la consulta %s", consulta_id)
        _TRANSCRIBIENDO[consulta_id] = {"estado": "error", "detalle": f"Error interno: {e}"}
    finally:
        _borrar_audio(consulta_id)
        db.close()


@router.get("/consulta/{cita_id}/transcripcion/estado")
def transcripcion_estado(cita_id: int, u: Usuario = Depends(solo_medico),
                         db: Session = Depends(get_db)):
    cita = _cita_propia(db, cita_id, u.medico.id)
    consulta = cita.consulta
    trabajo = _TRANSCRIBIENDO.get(consulta.id) if consulta else None
    listo = bool(consulta and consulta.analisis and consulta.analisis.icp is not None
                 and not (trabajo and trabajo["estado"] == "transcribiendo"))
    return {"listo": listo, "estado": trabajo["estado"] if trabajo else None,
            "detalle": trabajo["detalle"] if trabajo else None}


def _analizar(db: Session, u: Usuario, cita: Cita, consulta: Consulta,
              analisis: AnalisisConsulta, transcripcion: str) -> None:
    """Motor de reglas, indicadores y borrador de resumen sobre la transcripción (5.1)."""
    analisis.transcripcion = transcripcion

    items = _items_de(db, analisis.protocolo)
    reporte = ejecutar_analisis(transcripcion, items, consulta.duracion_segundos)

    manuales = {r.item_id: r for r in analisis.resultados if r.ajustado_por_medico}
    for r in list(analisis.resultados):
        if not r.ajustado_por_medico:
            db.delete(r)
    for ev in reporte.items:
        if ev.item_id in manuales:
            # La marca del médico prevalece; se conserva la evidencia detectada como apoyo.
            existente = manuales[ev.item_id]
            existente.aplica = ev.aplica
            if ev.evidencia and not existente.evidencia:
                existente.evidencia = ev.evidencia
            continue
        db.add(ResultadoItemQA(analisis_id=analisis.id, item_id=ev.item_id, detectado=ev.detectado,
                               aplica=ev.aplica, evidencia=ev.evidencia, confianza=ev.confianza))
    db.flush()

    # Recalcular el ICP considerando las marcas manuales.
    db.refresh(analisis)
    aplicables = [r for r in analisis.resultados if r.aplica]
    cumplidos = [r for r in aplicables if r.detectado]
    analisis.criterios_aplicables = len(aplicables)
    analisis.criterios_cumplidos = len(cumplidos)
    analisis.icp = round(len(cumplidos) / len(aplicables) * 100, 2) if aplicables else 0.0
    analisis.pct_habla_medico = reporte.pct_medico
    analisis.pct_habla_paciente = reporte.pct_paciente
    analisis.resumen = generar_borrador_resumen(transcripcion)
    analisis.estado_revision = "pendiente"

    for ind in list(analisis.indicadores):
        db.delete(ind)
    for ind in reporte.indicadores:
        db.add(ResultadoIndicador(analisis_id=analisis.id, **ind))

    # Política de audio (6.2): se elimina tras el procesamiento.
    consulta.audio_ref = None
    consulta.audio_eliminado_en = datetime.now()
    db.commit()

    auditar(db, u, "analisis_ejecutado", "analisis_consulta", analisis.id,
            f"ICP={analisis.icp}% ({analisis.criterios_cumplidos}/{analisis.criterios_aplicables})")
    auditar(db, u, "audio_eliminado", "consulta", consulta.id, "según política de retención")


def _evidencias_por_turno(turnos, resultados) -> dict[int, list]:
    """Asocia cada criterio detectado con el turno de la transcripción que lo evidencia.

    La evidencia se guarda como «Médico: “frase…”»; se busca el primer turno cuyo
    texto empieza con esa frase (puede venir recortada a 220 caracteres).
    """
    por_turno: dict[int, list] = {}
    for r in resultados:
        if not (r.detectado and r.evidencia and "“" in r.evidencia):
            continue
        frase = r.evidencia.split("“", 1)[1].rstrip("”").rstrip("…").strip()
        if not frase:
            continue
        for i, t in enumerate(turnos):
            if t.texto.startswith(frase):
                por_turno.setdefault(i, []).append(r)
                break
    return por_turno


@router.get("/consulta/{cita_id}/transcripcion", response_class=HTMLResponse)
def transcripcion_consulta(cita_id: int, request: Request,
                           u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    """Pantalla posterior al cierre: muestra la transcripción y lo que el motor detectó en ella."""
    cita = _cita_propia(db, cita_id, u.medico.id)
    consulta = cita.consulta
    if not consulta or consulta.estado != "finalizada":
        return redirect(f"/medico/consulta/{cita_id}")
    analisis = consulta.analisis
    if not analisis:
        return redirect(f"/medico/consulta/{cita_id}/cierre")
    trabajo = _TRANSCRIBIENDO.get(consulta.id)
    if (trabajo and trabajo["estado"] == "transcribiendo") or analisis.icp is None:
        return render("medico/transcripcion.html", ctx(
            request, u, db, seccion="revision", cita=cita, consulta=consulta,
            analisis=analisis, pendiente=True))
    origen_real = db.scalar(select(func.count()).select_from(Auditoria).where(
        Auditoria.entidad == "consulta", Auditoria.entidad_id == str(consulta.id),
        Auditoria.accion.in_(("transcripcion_assemblyai", "transcripcion_en_vivo")))) > 0
    turnos = parsear_transcripcion(analisis.transcripcion or "")
    resultados = sorted(analisis.resultados, key=lambda r: r.item.orden)
    auditar(db, u, "transcripcion_consultada", "consulta", consulta.id)
    return render("medico/transcripcion.html", ctx(
        request, u, db, seccion="revision", cita=cita, consulta=consulta, analisis=analisis,
        turnos=turnos, evidencias=_evidencias_por_turno(turnos, resultados),
        origen_real=origen_real, error_stt=trabajo["detalle"] if trabajo else None,
        detectados=sum(1 for r in resultados if r.aplica and r.detectado),
        aplicables=sum(1 for r in resultados if r.aplica),
    ))


@router.get("/consulta/{cita_id}/cierre", response_class=HTMLResponse)
def cierre_sin_analisis(cita_id: int, request: Request,
                        u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    cita = _cita_propia(db, cita_id, u.medico.id)
    return render("medico/cierre.html", ctx(
        request, u, db, seccion="agenda", cita=cita, consulta=cita.consulta,
    ))


# --------------------------------------------------------------------------
# Receta digital (RF-20 a RF-23)
# --------------------------------------------------------------------------


@router.post("/consulta/{cita_id}/receta")
async def emitir_receta(cita_id: int, request: Request,
                        u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    cita = _cita_propia(db, cita_id, u.medico.id)
    form = await request.form()
    medicamentos = form.getlist("medicamento")
    dosis = form.getlist("dosis")
    frecuencias = form.getlist("frecuencia")
    duraciones = form.getlist("duracion")

    filas = [(m.strip(), d, f, du) for m, d, f, du in
             zip(medicamentos, dosis, frecuencias, duraciones) if m.strip()]
    if not filas:
        return redirect(f"/medico/consulta/{cita_id}")

    receta = Receta(registro_clinico_id=_asegurar_consulta(db, cita).registro.id,
                    codigo_qr=_codigo_receta_unico(db),
                    estado="vigente", indicaciones=form.get("indicaciones_receta") or None)
    db.add(receta)
    db.flush()
    for m, d, f, du in filas:
        db.add(RecetaMedicamento(receta_id=receta.id, medicamento=m, dosis=d,
                                 frecuencia=f, duracion=du))
    db.commit()
    auditar(db, u, "receta_emitida", "receta", receta.id, f"{len(filas)} medicamento(s)")
    db.refresh(receta)
    notificaciones.receta_emitida(db, cita, receta)
    return redirect(f"/medico/consulta/{cita_id}")


def _codigo_receta_unico(db: Session) -> str:
    """Código de receta aleatorio verificado contra la base (evita colisiones).

    Con 900 000 combinaciones por año la colisión es improbable pero no imposible;
    la restricción UNIQUE de `codigo_qr` es la garantía final.
    """
    rng = random.SystemRandom()
    for _ in range(20):
        codigo = f"RX-{date.today().year}-{rng.randint(100000, 999999)}"
        if not db.scalar(select(Receta.id).where(Receta.codigo_qr == codigo)):
            return codigo
    raise HTTPException(503, "No se pudo generar un código de receta único; intente de nuevo.")


# --------------------------------------------------------------------------
# Revisión de resúmenes y reportes de QA
# --------------------------------------------------------------------------


@router.get("/revision", response_class=HTMLResponse)
def revision(request: Request, u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    pendientes = db.scalars(select(AnalisisConsulta).join(Consulta).join(Cita).where(
        Cita.medico_id == u.medico.id, AnalisisConsulta.estado_revision == "pendiente",
        Consulta.estado == "finalizada").order_by(AnalisisConsulta.creado_en.desc())).all()
    revisados = db.scalars(select(AnalisisConsulta).join(Consulta).join(Cita).where(
        Cita.medico_id == u.medico.id, AnalisisConsulta.estado_revision != "pendiente")
        .order_by(AnalisisConsulta.revisado_en.desc()).limit(10)).all()
    return render("medico/revision.html", ctx(
        request, u, db, seccion="revision", pendientes=pendientes, revisados=revisados,
    ))


@router.get("/analisis/{analisis_id}", response_class=HTMLResponse)
def analisis_detalle(analisis_id: int, request: Request,
                     u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    a = db.get(AnalisisConsulta, analisis_id)
    if not a or a.consulta.cita.medico_id != u.medico.id:
        raise HTTPException(404, "No encontrado")

    resultados = sorted(a.resultados, key=lambda r: r.item.orden)
    resumen = cargar_resumen(a.resumen_aprobado or a.resumen)
    turnos = parsear_transcripcion(a.transcripcion or "")
    auditar(db, u, "reporte_qa_consultado", "analisis_consulta", a.id)

    return render("medico/analisis.html", ctx(
        request, u, db, seccion="revision", analisis=a, consulta=a.consulta, cita=a.consulta.cita,
        resultados=resultados, resumen=resumen, turnos=turnos,
        secciones=SECCIONES_RESUMEN,
        no_detectados=[r for r in resultados if r.aplica and not r.detectado],
        criticos=[r for r in resultados if r.aplica and not r.detectado and r.item.categoria == "critico"],
    ))


@router.post("/analisis/{analisis_id}/item/{item_id}")
def ajustar_item(
    analisis_id: int, item_id: int, detectado: str = Form("0"),
    u: Usuario = Depends(solo_medico), db: Session = Depends(get_db),
):
    """RF-34 — el médico revisa y ajusta la evidencia detectada por el motor."""
    a = db.get(AnalisisConsulta, analisis_id)
    if not a or a.consulta.cita.medico_id != u.medico.id:
        raise HTTPException(404, "No encontrado")
    res = db.scalar(select(ResultadoItemQA).where(
        ResultadoItemQA.analisis_id == a.id, ResultadoItemQA.item_id == item_id))
    if res:
        res.detectado = detectado == "1"
        res.ajustado_por_medico = True
        db.flush()
        aplicables = [r for r in a.resultados if r.aplica]
        cumplidos = [r for r in aplicables if r.detectado]
        a.criterios_aplicables = len(aplicables)
        a.criterios_cumplidos = len(cumplidos)
        a.icp = round(len(cumplidos) / len(aplicables) * 100, 2) if aplicables else 0.0
        db.commit()
        auditar(db, u, "resultado_qa_ajustado", "resultado_item_qa", res.id,
                f"detectado={res.detectado}")
    return redirect(f"/medico/analisis/{analisis_id}")


@router.post("/analisis/{analisis_id}/revision")
async def revisar(analisis_id: int, request: Request,
                  u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    """RF-34 / 6.1 — ningún contenido generado por IA se vuelve información clínica
    validada sin una acción explícita del profesional."""
    a = db.get(AnalisisConsulta, analisis_id)
    if not a or a.consulta.cita.medico_id != u.medico.id:
        raise HTTPException(404, "No encontrado")

    form = await request.form()
    accion = form.get("accion", "aprobar")
    # Solo se avisa al paciente la primera vez que el resumen queda disponible.
    ya_notificado = a.estado_revision in ("aprobado", "modificado")

    if accion == "rechazar":
        a.estado_revision = "rechazado"
        a.resumen_aprobado = None
    else:
        import json
        data = {clave: (form.get(f"seccion_{clave}") or "").strip() for clave, _ in SECCIONES_RESUMEN}
        original = cargar_resumen(a.resumen)
        cambio = any((form.get(f"seccion_{clave}") or "").strip() != contenido
                     for clave, _t, contenido in original)
        a.resumen_aprobado = json.dumps(data, ensure_ascii=False, indent=2)
        a.estado_revision = "modificado" if cambio else "aprobado"

    a.revisado_por = u.medico.id
    a.revisado_en = datetime.now()
    db.commit()
    auditar(db, u, f"resumen_{a.estado_revision}", "analisis_consulta", a.id)
    if a.estado_revision in ("aprobado", "modificado") and not ya_notificado:
        notificaciones.resumen_disponible(db, a.consulta.cita)
    return redirect(f"/medico/analisis/{analisis_id}")


@router.get("/reportes", response_class=HTMLResponse)
def reportes(request: Request, u: Usuario = Depends(solo_medico), db: Session = Depends(get_db)):
    analisis = db.scalars(select(AnalisisConsulta).join(Consulta).join(Cita)
                          .where(Cita.medico_id == u.medico.id, Consulta.estado == "finalizada")
                          .order_by(AnalisisConsulta.creado_en.desc())).all()
    icps = [float(a.icp) for a in analisis if a.icp is not None]
    criticos = sum(len(a.criticos_no_detectados) for a in analisis)
    return render("medico/reportes.html", ctx(
        request, u, db, seccion="reportes", analisis=analisis,
        icp_promedio=round(sum(icps) / len(icps), 1) if icps else None,
        criticos=criticos,
        duracion_promedio=round(sum(a.consulta.duracion_segundos or 0 for a in analisis)
                                / len(analisis) / 60, 1) if analisis else None,
    ))
