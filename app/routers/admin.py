"""Panel de administración — RF-30, 31, 32 y gobierno de la información."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from datetime import date, time

from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import redirect, solo_admin
from .. import control_qa, gcal, notificaciones
from .. import telegram_bot as tg
from ..bot_comandos import llm_configurado
from ..models import (
    Notificacion,
    AnalisisConsulta,
    Auditoria,
    Cita,
    Consulta,
    Disponibilidad,
    Medico,
    Paciente,
    ProtocoloItem,
    ProtocoloQA,
    ResultadoItemQA,
    TipoConsulta,
    Usuario,
)
from ..security import auditar, hash_password
from ..templating import render

router = APIRouter(prefix="/admin", tags=["admin"])


def ctx(request: Request, u: Usuario, **extra):
    base = {"request": request, "usuario": u, "seccion": extra.pop("seccion", "")}
    base.update(extra)
    return base


# --------------------------------------------------------------------------
# Indicadores
# --------------------------------------------------------------------------


@router.get("", response_class=HTMLResponse)
def dashboard(request: Request, u: Usuario = Depends(solo_admin), db: Session = Depends(get_db)):
    analisis = db.scalars(select(AnalisisConsulta).order_by(AnalisisConsulta.creado_en.desc())).all()
    icps = [float(a.icp) for a in analisis if a.icp is not None]

    # Criterios no identificados con mayor frecuencia — insumo para capacitación (3.9).
    faltantes = db.execute(
        select(ProtocoloItem.codigo, ProtocoloItem.texto, ProtocoloItem.categoria,
               func.count(ResultadoItemQA.id).label("n"))
        .join(ResultadoItemQA, ResultadoItemQA.item_id == ProtocoloItem.id)
        .where(ResultadoItemQA.detectado.is_(False), ResultadoItemQA.aplica.is_(True))
        .group_by(ProtocoloItem.codigo, ProtocoloItem.texto, ProtocoloItem.categoria)
        .order_by(func.count(ResultadoItemQA.id).desc()).limit(6)
    ).all()

    por_tipo = db.execute(
        select(TipoConsulta.codigo, TipoConsulta.nombre,
               func.count(AnalisisConsulta.id), func.avg(AnalisisConsulta.icp))
        .select_from(AnalisisConsulta).join(Consulta).join(Cita).join(TipoConsulta)
        .group_by(TipoConsulta.codigo, TipoConsulta.nombre).order_by(TipoConsulta.codigo)
    ).all()

    return render("admin/dashboard.html", ctx(
        request, u, seccion="dashboard",
        total_consultas=db.scalar(select(func.count()).select_from(Consulta)
                                  .where(Consulta.estado == "finalizada")) or 0,
        total_pacientes=db.scalar(select(func.count()).select_from(Paciente)) or 0,
        total_medicos=db.scalar(select(func.count()).select_from(Medico)) or 0,
        total_citas=db.scalar(select(func.count()).select_from(Cita)) or 0,
        icp_promedio=round(sum(icps) / len(icps), 1) if icps else None,
        analisis=analisis[:8],
        pendientes_revision=sum(1 for a in analisis if a.estado_revision == "pendiente"),
        criticos=sum(len(a.criticos_no_detectados) for a in analisis),
        faltantes=faltantes, por_tipo=por_tipo,
    ))


# --------------------------------------------------------------------------
# Control estadístico del ICP (gráfica I-MR)
# --------------------------------------------------------------------------


@router.get("/control-qa", response_class=HTMLResponse)
def control_qa_panel(request: Request, medico: int | None = None, tipo: int | None = None,
                     u: Usuario = Depends(solo_admin),
                     db: Session = Depends(get_db)):
    fecha = func.coalesce(Consulta.inicio_real, AnalisisConsulta.creado_en)
    q = (select(AnalisisConsulta, Consulta, Cita)
         .join(Consulta, AnalisisConsulta.consulta_id == Consulta.id)
         .join(Cita, Consulta.cita_id == Cita.id)
         .where(AnalisisConsulta.icp.is_not(None)))
    if medico:
        q = q.where(Cita.medico_id == medico)
    if tipo:
        q = q.where(Cita.tipo_consulta_id == tipo)
    filas = []
    for a, c, cita in db.execute(q.order_by(fecha, AnalisisConsulta.id)).all():
        filas.append(dict(
            analisis_id=a.id, consulta_id=c.id,
            fecha=c.inicio_real or a.creado_en.replace(tzinfo=None),
            medico=f"{cita.medico.nombres} {cita.medico.apellidos}",
            tipo=cita.tipo_consulta.codigo if cita.tipo_consulta else "—",
            icp=float(a.icp)))

    serie = control_qa.calcular(filas)
    puntos = serie.puntos
    return render("admin/control_qa.html", ctx(
        request, u, seccion="control",
        serie=serie, puntos=puntos, senales=[p for p in puntos if p.reglas],
        svg_i=control_qa.svg_individuales(serie) if puntos else "",
        svg_mr=control_qa.svg_rangos(serie) if len(puntos) > 1 else "",
        reglas=control_qa.REGLAS, minimo=control_qa.MIN_PUNTOS_FIABLES,
        medicos=db.scalars(select(Medico).order_by(Medico.apellidos)).all(),
        tipos=db.scalars(select(TipoConsulta).order_by(TipoConsulta.codigo)).all(),
        f_medico=medico, f_tipo=tipo,
    ))


# --------------------------------------------------------------------------
# Tipos de consulta (RF-30)
# --------------------------------------------------------------------------


@router.get("/tipos-consulta", response_class=HTMLResponse)
def tipos(request: Request, u: Usuario = Depends(solo_admin), db: Session = Depends(get_db)):
    lista = db.scalars(select(TipoConsulta).order_by(TipoConsulta.codigo)).all()
    return render("admin/tipos.html", ctx(
        request, u, seccion="tipos", tipos=lista,
    ))


@router.post("/tipos-consulta")
def crear_tipo(
    codigo: str = Form(...), nombre: str = Form(...), descripcion: str = Form(""),
    u: Usuario = Depends(solo_admin), db: Session = Depends(get_db),
):
    if db.scalar(select(TipoConsulta).where(TipoConsulta.codigo == codigo.strip().upper())):
        return redirect("/admin/tipos-consulta?error=duplicado")
    t = TipoConsulta(codigo=codigo.strip().upper(), nombre=nombre.strip(),
                     descripcion=descripcion.strip() or None, activo=True)
    db.add(t)
    db.flush()
    prot = ProtocoloQA(nombre=f"Protocolo {t.codigo} · {t.nombre}", tipo_consulta_id=t.id,
                       version=1, activo=True,
                       descripcion="Protocolo creado junto con el tipo de consulta. "
                                   "Agregue los criterios que deben verificarse.")
    db.add(prot)
    db.commit()
    auditar(db, u, "tipo_consulta_creado", "tipo_consulta", t.id, t.codigo)
    return redirect(f"/admin/protocolos/{prot.id}")


@router.post("/tipos-consulta/{tipo_id}/estado")
def cambiar_estado_tipo(tipo_id: int, u: Usuario = Depends(solo_admin), db: Session = Depends(get_db)):
    t = db.get(TipoConsulta, tipo_id)
    if t:
        t.activo = not t.activo
        db.commit()
        auditar(db, u, "tipo_consulta_actualizado", "tipo_consulta", t.id,
                f"activo={t.activo}")
    return redirect("/admin/tipos-consulta")


# --------------------------------------------------------------------------
# Protocolos de QA (RF-31, RF-32)
# --------------------------------------------------------------------------


@router.get("/protocolos", response_class=HTMLResponse)
def protocolos(request: Request, u: Usuario = Depends(solo_admin), db: Session = Depends(get_db)):
    lista = db.scalars(select(ProtocoloQA).order_by(ProtocoloQA.tipo_consulta_id.nulls_first(),
                                                    ProtocoloQA.nombre)).all()
    return render("admin/protocolos.html", ctx(
        request, u, seccion="protocolos", protocolos=lista,
    ))


@router.get("/protocolos/{protocolo_id}", response_class=HTMLResponse)
def protocolo_detalle(protocolo_id: int, request: Request,
                      u: Usuario = Depends(solo_admin), db: Session = Depends(get_db)):
    p = db.get(ProtocoloQA, protocolo_id)
    if not p:
        raise HTTPException(404, "No encontrado")
    usos = db.scalar(select(func.count()).select_from(AnalisisConsulta)
                     .where(AnalisisConsulta.protocolo_id == p.id)) or 0
    return render("admin/protocolo.html", ctx(
        request, u, seccion="protocolos", protocolo=p, items=p.items, usos=usos,
    ))


@router.post("/protocolos/{protocolo_id}/items")
def agregar_item(
    protocolo_id: int,
    codigo: str = Form(...), bloque: str = Form(""), texto: str = Form(...),
    categoria: str = Form("obligatorio"), segun_aplica: str = Form(""),
    patrones: str = Form(""), patron_aplica: str = Form(""),
    u: Usuario = Depends(solo_admin), db: Session = Depends(get_db),
):
    p = db.get(ProtocoloQA, protocolo_id)
    if not p:
        raise HTTPException(404, "No encontrado")
    orden = (max((i.orden for i in p.items), default=0)) + 1
    db.add(ProtocoloItem(
        protocolo_id=p.id, codigo=codigo.strip().upper(), bloque=bloque.strip() or None,
        texto=texto.strip(), categoria=categoria, segun_aplica=segun_aplica == "1",
        obligatorio=(categoria != "opcional"),
        patrones=patrones.strip() or None, patron_aplica=patron_aplica.strip() or None,
        orden=orden,
    ))
    db.commit()
    auditar(db, u, "criterio_qa_creado", "protocolo_qa", p.id, f"{codigo} ({categoria})")
    return redirect(f"/admin/protocolos/{protocolo_id}")


@router.post("/protocolos/{protocolo_id}/items/{item_id}/editar")
def editar_item(
    protocolo_id: int, item_id: int,
    texto: str = Form(...), categoria: str = Form("obligatorio"),
    segun_aplica: str = Form(""), patrones: str = Form(""), patron_aplica: str = Form(""),
    u: Usuario = Depends(solo_admin), db: Session = Depends(get_db),
):
    it = db.get(ProtocoloItem, item_id)
    if not it or it.protocolo_id != protocolo_id:
        raise HTTPException(404, "No encontrado")
    it.texto = texto.strip()
    it.categoria = categoria
    it.segun_aplica = segun_aplica == "1"
    it.obligatorio = categoria != "opcional"
    it.patrones = patrones.strip() or None
    it.patron_aplica = patron_aplica.strip() or None
    db.commit()
    auditar(db, u, "criterio_qa_modificado", "protocolo_item", it.id, it.codigo)
    return redirect(f"/admin/protocolos/{protocolo_id}")


@router.post("/protocolos/{protocolo_id}/items/{item_id}/quitar")
def quitar_item(protocolo_id: int, item_id: int,
                u: Usuario = Depends(solo_admin), db: Session = Depends(get_db)):
    it = db.get(ProtocoloItem, item_id)
    if it and it.protocolo_id == protocolo_id:
        codigo = it.codigo
        db.delete(it)
        db.commit()
        auditar(db, u, "criterio_qa_eliminado", "protocolo_item", item_id, codigo)
    return redirect(f"/admin/protocolos/{protocolo_id}")


@router.post("/protocolos/{protocolo_id}/nueva-version")
def nueva_version(protocolo_id: int, u: Usuario = Depends(solo_admin), db: Session = Depends(get_db)):
    """Versionado: los análisis ya emitidos siguen apuntando a la versión con la
    que fueron evaluados, de modo que el reporte histórico permanece trazable."""
    p = db.get(ProtocoloQA, protocolo_id)
    if not p:
        raise HTTPException(404, "No encontrado")
    p.activo = False
    nuevo = ProtocoloQA(nombre=p.nombre, tipo_consulta_id=p.tipo_consulta_id,
                        version=p.version + 1, activo=True, descripcion=p.descripcion)
    db.add(nuevo)
    db.flush()
    for it in p.items:
        db.add(ProtocoloItem(
            protocolo_id=nuevo.id, codigo=it.codigo, bloque=it.bloque, texto=it.texto,
            categoria=it.categoria, segun_aplica=it.segun_aplica, obligatorio=it.obligatorio,
            evidencia_esperada=it.evidencia_esperada, patrones=it.patrones,
            patron_aplica=it.patron_aplica, orden=it.orden))
    db.commit()
    auditar(db, u, "protocolo_versionado", "protocolo_qa", nuevo.id,
            f"v{p.version} → v{nuevo.version}")
    return redirect(f"/admin/protocolos/{nuevo.id}")


# --------------------------------------------------------------------------
# Usuarios y auditoría
# --------------------------------------------------------------------------


@router.get("/usuarios", response_class=HTMLResponse)
def usuarios(request: Request, creado: str = "", u: Usuario = Depends(solo_admin),
             db: Session = Depends(get_db)):
    lista = db.scalars(select(Usuario).order_by(Usuario.rol, Usuario.correo)).all()
    return render("admin/usuarios.html", ctx(
        request, u, seccion="usuarios", usuarios=lista, creado=creado,
    ))


DIAS_SEMANA = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]


def _form_usuario(request: Request, u: Usuario, rol: str, error: str | None = None,
                  datos: dict | None = None, status_code: int = 200):
    return render("admin/usuario_nuevo.html", ctx(
        request, u, seccion="usuarios", rol=rol, error=error, datos=datos or {},
        dias_semana=DIAS_SEMANA,
    ), status_code=status_code)


@router.get("/usuarios/nuevo", response_class=HTMLResponse)
def usuario_nuevo_form(request: Request, rol: str = "paciente", u: Usuario = Depends(solo_admin)):
    return _form_usuario(request, u, "medico" if rol == "medico" else "paciente")


def _hora(valor: str, defecto: str) -> time:
    try:
        return time.fromisoformat(valor or defecto)
    except ValueError:
        return time.fromisoformat(defecto)


@router.post("/usuarios/nuevo")
async def usuario_nuevo(request: Request, u: Usuario = Depends(solo_admin),
                        db: Session = Depends(get_db)):
    """Alta de médicos y pacientes desde el panel (el registro público solo crea pacientes)."""
    form = await request.form()
    datos = {k: (form.get(k) or "").strip() for k in (
        "rol", "nombres", "apellidos", "correo", "password", "telefono", "fecha_nacimiento",
        "direccion", "especialidad", "num_colegiado", "manana_ini", "manana_fin",
        "tarde_ini", "tarde_fin")}
    datos["dias"] = [int(d) for d in form.getlist("dias") if str(d).isdigit()]
    datos["manana"] = form.get("manana") == "1"
    datos["tarde"] = form.get("tarde") == "1"
    rol = "medico" if datos["rol"] == "medico" else "paciente"
    correo = datos["correo"].lower()

    error = None
    if not (datos["nombres"] and datos["apellidos"] and correo):
        error = "Nombres, apellidos y correo son obligatorios."
    elif len(datos["password"]) < 8:
        error = "La contraseña debe tener al menos 8 caracteres."
    elif db.scalar(select(Usuario).where(Usuario.correo == correo)):
        error = "Ya existe un usuario con ese correo."
    elif rol == "medico" and not (datos["especialidad"] and datos["num_colegiado"]):
        error = "Especialidad y número de colegiado son obligatorios para un médico."
    elif rol == "medico" and datos["dias"] and not (datos["manana"] or datos["tarde"]):
        error = "Marque al menos un bloque de horario (mañana o tarde) para los días elegidos."
    if not error and rol == "medico":
        for clave, ini, fin in (("manana", "manana_ini", "manana_fin"), ("tarde", "tarde_ini", "tarde_fin")):
            if datos[clave] and _hora(datos[ini], "08:00") >= _hora(datos[fin], "12:00"):
                error = "En cada bloque, la hora de inicio debe ser menor que la de fin."
    if error:
        datos.pop("password", None)
        return _form_usuario(request, u, rol, error, datos, status_code=400)

    nuevo = Usuario(correo=correo, password_hash=hash_password(datos["password"]), rol=rol)
    db.add(nuevo)
    db.flush()
    if rol == "medico":
        m = Medico(usuario_id=nuevo.id, nombres=datos["nombres"], apellidos=datos["apellidos"],
                   correo=correo, telefono=datos["telefono"] or None,
                   especialidad=datos["especialidad"], num_colegiado=datos["num_colegiado"])
        db.add(m)
        db.flush()
        for dia in sorted(set(datos["dias"])):
            if datos["manana"]:
                db.add(Disponibilidad(medico_id=m.id, dia_semana=dia, activo=True,
                                      hora_inicio=_hora(datos["manana_ini"], "08:00"),
                                      hora_fin=_hora(datos["manana_fin"], "12:00")))
            if datos["tarde"]:
                db.add(Disponibilidad(medico_id=m.id, dia_semana=dia, activo=True,
                                      hora_inicio=_hora(datos["tarde_ini"], "14:00"),
                                      hora_fin=_hora(datos["tarde_fin"], "17:00")))
    else:
        try:
            fnac = date.fromisoformat(datos["fecha_nacimiento"]) if datos["fecha_nacimiento"] else None
        except ValueError:
            fnac = None
        db.add(Paciente(usuario_id=nuevo.id, nombres=datos["nombres"], apellidos=datos["apellidos"],
                        correo=correo, telefono=datos["telefono"] or None, fecha_nacimiento=fnac,
                        direccion=datos["direccion"] or None))
    db.commit()
    auditar(db, u, "usuario_creado", "usuario", nuevo.id, f"{rol}: {correo}",
            request.client.host if request.client else None)
    return redirect(f"/admin/usuarios?creado={correo}")


@router.post("/usuarios/{usuario_id}/estado")
def cambiar_estado_usuario(usuario_id: int, u: Usuario = Depends(solo_admin),
                           db: Session = Depends(get_db)):
    obj = db.get(Usuario, usuario_id)
    if obj and obj.id != u.id:
        obj.activo = not obj.activo
        db.commit()
        auditar(db, u, "usuario_actualizado", "usuario", obj.id, f"activo={obj.activo}")
    return redirect("/admin/usuarios")


@router.get("/auditoria", response_class=HTMLResponse)
def auditoria(request: Request, u: Usuario = Depends(solo_admin), db: Session = Depends(get_db)):
    eventos = db.scalars(select(Auditoria).order_by(Auditoria.creado_en.desc()).limit(200)).all()
    return render("admin/auditoria.html", ctx(
        request, u, seccion="auditoria", eventos=eventos,
    ))


# --------------------------------------------------------------------------
# Notificaciones e integraciones (Fase 4)
# --------------------------------------------------------------------------


@router.get("/notificaciones", response_class=HTMLResponse)
def notificaciones_panel(request: Request, probar_google: int = 0,
                         u: Usuario = Depends(solo_admin), db: Session = Depends(get_db)):
    lista = db.scalars(select(Notificacion).order_by(Notificacion.creado_en.desc()).limit(150)).all()
    pacientes = {p.id: p for p in db.scalars(select(Paciente).where(
        Paciente.id.in_({n.paciente_id for n in lista if n.paciente_id})))} if lista else {}
    conteo = dict(db.execute(select(Notificacion.estado_envio, func.count())
                             .group_by(Notificacion.estado_envio)).all())
    from ..telegram_models import TelegramChat
    vinculados = db.scalar(select(func.count()).select_from(TelegramChat)
                           .where(TelegramChat.paciente_id.is_not(None))) or 0
    google = gcal.estado() if probar_google else {"configurado": gcal.configurado(), "ok": None, "detalle": None}
    return render("admin/notificaciones.html", ctx(
        request, u, seccion="notificaciones", notificaciones=lista, pacientes=pacientes,
        conteo=conteo, vinculados=vinculados, tipos=notificaciones.TIPOS_UI,
        rec=notificaciones.estado_recordatorios, google=google,
        telegram={"configurado": tg.configurado(), "activo": tg.estado.activo,
                  "bot": tg.estado.bot_username, "error": tg.estado.ultimo_error},
        llm=llm_configurado(),
    ))


@router.post("/notificaciones/revisar")
def notificaciones_revisar(u: Usuario = Depends(solo_admin), db: Session = Depends(get_db)):
    """Ejecuta la revisión de recordatorios de inmediato (útil en la demostración)."""
    n = notificaciones.revisar_recordatorios(db)
    auditar(db, u, "recordatorios_revisados", "notificacion", None, f"{n} enviado(s)")
    return redirect("/admin/notificaciones")
