"""Carga inicial de la base de datos con datos de demostración.

Uso:   python -m app.seed          (recrea el esquema y carga los datos)
"""
from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta
from time import sleep

from sqlalchemy import select

from .db import Base, SessionLocal, engine
from .models import (
    AnalisisConsulta,
    Auditoria,
    Cita,
    Consentimiento,
    Consulta,
    Disponibilidad,
    Medico,
    Notificacion,
    Paciente,
    ProtocoloItem,
    ProtocoloQA,
    Receta,
    RecetaMedicamento,
    RegistroClinico,
    ResultadoIndicador,
    ResultadoItemQA,
    TipoConsulta,
    Usuario,
)
from .citas import PROVEEDOR_INTEGRADO, nueva_consulta
from .protocolos_seed import GENERAL, TIPOS
from .qa_engine import ejecutar_analisis, generar_borrador_resumen
from .security import hash_password

# --------------------------------------------------------------------------
# Transcripciones de demostración
# --------------------------------------------------------------------------

TRANSCRIPCION_TC01 = """MÉDICO: Buenos días, señora Alvarado. Soy el doctor Ramírez. Antes de empezar, ¿me confirma su nombre completo y su fecha de nacimiento?
PACIENTE: Claro, doctor. Mariana Alvarado Pérez, doce de marzo de mil novecientos noventa y uno.
MÉDICO: Gracias. Cuénteme, ¿cuál es el motivo de la consulta de hoy? ¿Qué la trae?
PACIENTE: Tengo dolor de garganta y me ha subido la temperatura. Me siento muy decaída.
MÉDICO: ¿Desde hace cuántos días comenzaron los síntomas?
PACIENTE: Desde hace cuatro días, empezó el domingo por la noche.
MÉDICO: ¿Cómo han evolucionado desde entonces? ¿Ha ido mejorando o empeorando?
PACIENTE: Ha ido empeorando, sobre todo el dolor al tragar. [interrupción]
MÉDICO: Entiendo. ¿Qué tan intenso diría que es el dolor, del uno al diez, y con qué frecuencia le sube la fiebre?
PACIENTE: El dolor como un siete. La fiebre me sube sobre todo en la noche.
MÉDICO: ¿Ha notado otros síntomas asociados, tos, congestión nasal o dolor de oído?
PACIENTE: Tos seca y algo de congestión, sí.
MÉDICO: ¿Tiene algún antecedente relacionado con este cuadro, amigdalitis a repetición o alguna enfermedad crónica?
PACIENTE: Me han diagnosticado amigdalitis varias veces de niña, pero nada crónico.
MÉDICO: ¿Ha tomado algún medicamento o alguna medida para el malestar antes de esta consulta?
PACIENTE: Solo acetaminofén, dos veces.
MÉDICO: Bien. Quiero descartar signos de alarma. ¿Ha tenido dificultad para respirar, no puede tragar líquidos, o fiebre muy alta que no cede con nada?
PACIENTE: No, puedo tragar líquidos y respiro bien.
MÉDICO: Perfecto. Con lo que me describe, este caso puede continuar manejándose por telemedicina; no encuentro criterios que obliguen a valorarla de forma presencial hoy.
MÉDICO: Le voy a indicar lo siguiente: tome ibuprofeno de cuatrocientos miligramos cada ocho horas durante cinco días, siempre con alimentos. Además, haga gárgaras con agua tibia con sal dos veces al día y mantenga buena hidratación.
PACIENTE: Está bien, doctor.
MÉDICO: Si aparece dificultad para respirar, si no logra tragar saliva, o si la fiebre no baja con el medicamento, busque atención presencial de inmediato. Esas son las condiciones para volver a consultar antes de tiempo.
PACIENTE: Entendido.
MÉDICO: La agendo para un control en cinco días para revisar cómo evolucionó. Si no mejora antes, me avisa por el bot.
MÉDICO: ¿Le queda alguna duda con lo que conversamos?
PACIENTE: No, doctor, todo claro. Muchas gracias.
MÉDICO: Con gusto. Que esté bien y cuídese."""

TRANSCRIPCION_TC02 = """MÉDICO: Buenas tardes, don Julio. Soy la doctora Estrada. ¿Me confirma su nombre completo y su fecha de nacimiento, por favor?
PACIENTE: Julio Enrique Morales Sandoval, cinco de julio de mil novecientos sesenta y ocho.
MÉDICO: Gracias. Veníamos manejando su control de presión arterial; en la consulta anterior le había indicado losartán de cincuenta miligramos.
PACIENTE: Sí, doctora, eso es.
MÉDICO: ¿Se lo tomó todos los días o se le olvidó alguna dosis?
PACIENTE: Me lo tomé casi todos los días, se me olvidaron dos.
MÉDICO: Está bien que me lo diga. ¿Cómo se ha sentido desde la consulta anterior, ha mejorado el dolor de cabeza?
PACIENTE: Sí, mucho menos. Solo una vez en la semana.
MÉDICO: ¿Ha notado algún cambio o algo nuevo, mareos, visión borrosa?
PACIENTE: Nada nuevo, doctora.
MÉDICO: ¿Ha tenido algún efecto secundario con el medicamento, tos o hinchazón en los pies?
PACIENTE: No, ninguno.
MÉDICO: Voy a revisar signos de alarma. ¿Ha tenido dolor en el pecho o dificultad para respirar al caminar?
PACIENTE: No, nada de eso.
MÉDICO: Con esos valores vamos a continuar el mismo tratamiento sin ajustes por ahora, no es necesario que venga de forma presencial.
MÉDICO: Continúe con losartán cincuenta miligramos cada veinticuatro horas durante tres meses, en la mañana.
MÉDICO: Antes de terminar, ¿me puede repetir cómo va a tomar el medicamento?
PACIENTE: Losartán, una pastilla en la mañana, todos los días.
MÉDICO: Exactamente. La agendo para un control en tres meses con laboratorio de creatinina.
PACIENTE: Perfecto, doctora.
MÉDICO: Cualquier duda me escribe. Que esté bien."""


TRANSCRIPCION_TC03 = """MÉDICO: Buenos días, señor Castillo. Soy la doctora Estrada. ¿Me confirma su nombre completo y su fecha de nacimiento?
PACIENTE: Roberto Castillo Méndez, veinte de octubre de mil novecientos setenta y nueve.
MÉDICO: Gracias. Cuénteme, ¿cuál es el motivo de la consulta de hoy?
PACIENTE: Vengo a que me explique los resultados del laboratorio que me mandó hacer.
MÉDICO: Con gusto. ¿Recuerda por qué se lo pidieron?
PACIENTE: Por el cansancio, y porque mi papá es diabético.
MÉDICO: Así es: el motivo del examen fue descartar diabetes por sus antecedentes familiares. ¿Cuándo se lo hizo?
PACIENTE: Se lo hicieron el lunes, en ayunas.
MÉDICO: Bien, estoy viendo los resultados en el reporte del laboratorio.
MÉDICO: La glucosa en ayunas salió en ciento ocho y la hemoglobina glicosilada en cinco punto nueve. Esto significa que tiene prediabetes: el valor está por encima de lo normal, pero todavía no es diabetes.
PACIENTE: ¿Y eso es grave?
MÉDICO: No es una urgencia, pero sí es una señal para actuar. ¿Ha tenido mucha sed, orina muy seguido, visión borrosa o pérdida de peso sin explicación? Son signos de alarma que me interesa descartar.
PACIENTE: No, nada de eso, solo el cansancio.
MÉDICO: ¿Está tomando algún medicamento actualmente? ¿Y tiene alguna alergia a medicamentos?
PACIENTE: Ninguno, y no soy alérgico a nada.
MÉDICO: Con estos resultados lo podemos manejar por telemedicina; no es necesario que venga de forma presencial por ahora.
MÉDICO: Le voy a indicar cambios en la alimentación: reducir azúcares y harinas, y caminar treinta minutos al día. Además vamos a pedir un perfil de lípidos para completar la evaluación.
PACIENTE: Está bien.
MÉDICO: El siguiente paso es repetir el examen de hemoglobina glicosilada; la agendo para un control en tres meses con esos resultados.
MÉDICO: ¿Le queda alguna duda?
PACIENTE: No, doctora, gracias.
MÉDICO: Con gusto. Que esté bien."""


def limpiar_transcripcion(texto: str) -> str:
    """Se conserva por compatibilidad: normaliza espacios de cada línea."""
    return "\n".join(linea.strip() for linea in texto.strip().splitlines())


# Transcripción de demostración por tipo de consulta (botón «Simular Speech-to-Text»).
# TC-04 (renovación) reutiliza el seguimiento de hipertensión, que incluye la
# decisión de continuar el tratamiento.
TRANSCRIPCIONES_DEMO = {
    "TC-01": TRANSCRIPCION_TC01,
    "TC-02": TRANSCRIPCION_TC02,
    "TC-03": TRANSCRIPCION_TC03,
    "TC-04": TRANSCRIPCION_TC02,
}


# --------------------------------------------------------------------------


def esperar_base_de_datos(intentos: int = 20, espera: float = 1.5) -> None:
    """Espera a que PostgreSQL acepte conexiones antes de tocar el esquema.

    `docker compose up -d` devuelve el control en cuanto el contenedor arranca, no
    cuando la base está lista, así que sin esto el primer `seed` tras levantar
    Docker falla por una carrera. Si la conexión falla por una causa que no es de
    arranque, se explica en vez de reintentar a ciegas.
    """
    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError

    from .config import settings

    destino = settings.DATABASE_URL.split("@")[-1]
    for intento in range(1, intentos + 1):
        try:
            with engine.connect() as con:
                con.execute(text("select 1"))
            return
        except OperationalError as e:
            detalle = str(e.orig if e.orig else e)

            if "does not exist" in detalle:
                raise SystemExit(
                    f"\n✖ Hay un PostgreSQL escuchando en {destino}, pero no tiene la base «mediqa».\n\n"
                    "  Casi siempre significa que la aplicación se conectó a otro PostgreSQL de la\n"
                    "  máquina y no al contenedor de este proyecto. Para comprobarlo:\n\n"
                    "      docker compose ps\n"
                    "      lsof -nP -iTCP:5432 -sTCP:LISTEN\n"
                    "      lsof -nP -iTCP:5433 -sTCP:LISTEN\n\n"
                    "  Si el contenedor está arriba, levántalo de nuevo con la configuración actual:\n\n"
                    "      docker compose down\n"
                    "      docker compose up -d\n\n"
                    f"  O bien apunta DATABASE_URL al servidor que sí quieres usar, creando antes\n"
                    "  la base:  createdb mediqa\n"
                ) from None

            if "password authentication failed" in detalle or "role" in detalle:
                raise SystemExit(
                    f"\n✖ Credenciales rechazadas por el PostgreSQL de {destino}.\n"
                    "  Revisa DATABASE_URL o las credenciales de docker-compose.yml.\n"
                ) from None

            if intento == 1:
                print(f"→ Esperando a PostgreSQL en {destino}…")
            if intento == intentos:
                raise SystemExit(
                    f"\n✖ No hay respuesta de PostgreSQL en {destino} tras {intentos} intentos.\n\n"
                    "  Levanta la base con:\n\n"
                    "      docker compose up -d\n\n"
                    "  y vuelve a ejecutar:  python -m app.seed\n"
                ) from None
            sleep(espera)


def cargar():
    esperar_base_de_datos()

    print("→ Recreando esquema…")
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)

    db = SessionLocal()
    hoy = date.today()

    # ---------------------------------------------------------------- roles
    print("→ Usuarios…")
    admin_u = Usuario(correo="admin@mediqa.gt", password_hash=hash_password("admin123"), rol="administrador")
    db.add(admin_u)
    db.flush()

    medicos_data = [
        ("Dr. Andrés", "Ramírez Solís", "aramirez@mediqa.gt", "Medicina general", "CM-14820", "5512-8890"),
        ("Dra. Lucía", "Estrada Nájera", "lestrada@mediqa.gt", "Medicina interna", "CM-20174", "4478-1120"),
    ]
    medicos = []
    for nombres, apellidos, correo, esp, col, tel in medicos_data:
        u = Usuario(correo=correo, password_hash=hash_password("medico123"), rol="medico")
        db.add(u)
        db.flush()
        m = Medico(usuario_id=u.id, nombres=nombres, apellidos=apellidos, correo=correo,
                   telefono=tel, especialidad=esp, num_colegiado=col)
        db.add(m)
        db.flush()
        medicos.append(m)

    pacientes_data = [
        ("Mariana", "Alvarado Pérez", "mariana@correo.gt", "5580-1122", date(1991, 3, 12), "Zona 15, Guatemala"),
        ("Julio Enrique", "Morales Sandoval", "julio@correo.gt", "4412-7788", date(1968, 7, 5), "Mixco, Guatemala"),
        ("Andrea", "Girón López", "andrea@correo.gt", "3390-4410", date(1997, 11, 23), "Zona 10, Guatemala"),
        ("Carlos", "Batz Xicó", "carlos@correo.gt", "5567-3301", date(1985, 1, 30), "Quetzaltenango"),
    ]
    pacientes = []
    for nombres, apellidos, correo, tel, fnac, dir_ in pacientes_data:
        u = Usuario(correo=correo, password_hash=hash_password("paciente123"), rol="paciente")
        db.add(u)
        db.flush()
        p = Paciente(usuario_id=u.id, nombres=nombres, apellidos=apellidos, correo=correo,
                     telefono=tel, fecha_nacimiento=fnac, direccion=dir_)
        db.add(p)
        db.flush()
        pacientes.append(p)

    # -------------------------------------------------------- disponibilidad
    print("→ Disponibilidad…")
    for m in medicos:
        for dia in range(0, 5):
            db.add(Disponibilidad(medico_id=m.id, dia_semana=dia,
                                  hora_inicio=time(8, 0), hora_fin=time(12, 0), activo=True))
            db.add(Disponibilidad(medico_id=m.id, dia_semana=dia,
                                  hora_inicio=time(14, 0), hora_fin=time(17, 0), activo=True))

    # ------------------------------------------- tipos de consulta y protocolos
    print("→ Tipos de consulta y protocolos de QA…")
    tipos: dict[str, TipoConsulta] = {}
    for codigo, nombre, desc, criterios in TIPOS:
        t = TipoConsulta(codigo=codigo, nombre=nombre, descripcion=desc, activo=True)
        db.add(t)
        db.flush()
        tipos[codigo] = t

        prot = ProtocoloQA(
            nombre=f"Protocolo {codigo} · {nombre}",
            tipo_consulta_id=t.id, version=1, activo=True,
            descripcion=f"Checklist de aseguramiento de la calidad para consultas de tipo {codigo}.",
        )
        db.add(prot)
        db.flush()
        for orden, (cod, bloque, texto, cat, seg, pat, pat_ap) in enumerate(criterios, start=1):
            db.add(ProtocoloItem(
                protocolo_id=prot.id, codigo=cod, bloque=bloque, texto=texto,
                categoria=cat, segun_aplica=seg, obligatorio=(cat != "opcional"),
                patrones=pat, patron_aplica=pat_ap, orden=orden,
                evidencia_esperada=f"Mención explícita en la transcripción relacionada con «{bloque.lower()}».",
            ))

    prot_gen = ProtocoloQA(
        nombre="Protocolo general de teleconsulta", tipo_consulta_id=None, version=1, activo=True,
        descripcion="Criterios transversales aplicables a toda teleconsulta, independientemente del tipo.",
    )
    db.add(prot_gen)
    db.flush()
    for orden, (cod, bloque, texto, cat, seg, pat, pat_ap) in enumerate(GENERAL, start=1):
        db.add(ProtocoloItem(
            protocolo_id=prot_gen.id, codigo=cod, bloque=bloque, texto=texto,
            categoria=cat, segun_aplica=seg, obligatorio=(cat != "opcional"),
            patrones=pat, patron_aplica=pat_ap, orden=orden,
            evidencia_esperada=f"Mención explícita relacionada con «{bloque.lower()}».",
        ))
    db.commit()

    # --------------------------------------------------------------- citas
    print("→ Citas, consultas y análisis de QA…")

    def crear_consulta_completa(paciente, medico, tipo_codigo, dias_atras, hora, transcripcion,
                                registro_kwargs, medicamentos=None, estado_revision="pendiente"):
        tipo = tipos[tipo_codigo]
        inicio = datetime.combine(hoy - timedelta(days=dias_atras), hora)
        cita = Cita(paciente_id=paciente.id, medico_id=medico.id, tipo_consulta_id=tipo.id,
                    fecha_hora=inicio, estado="finalizada", motivo=registro_kwargs.get("motivo"),
                    google_event_id=None)
        db.add(cita)
        db.flush()

        db.add(Consentimiento(cita_id=cita.id, paciente_id=paciente.id, grabacion=True,
                              transcripcion=True, analisis_qa=True,
                              otorgado_en=inicio - timedelta(minutes=6)))

        turnos = len(transcripcion.splitlines())
        fin = inicio + timedelta(seconds=int(turnos * 42 + 120))
        consulta = Consulta(cita_id=cita.id, proveedor=PROVEEDOR_INTEGRADO,
                            enlace_sesion=f"/paciente/consulta/{cita.id}",
                            inicio_real=inicio, fin_real=fin, estado="finalizada",
                            audio_ref=None, audio_eliminado_en=fin + timedelta(minutes=4))
        db.add(consulta)
        db.flush()

        registro = RegistroClinico(consulta_id=consulta.id, **registro_kwargs)
        db.add(registro)
        db.flush()

        if medicamentos:
            receta = Receta(registro_clinico_id=registro.id,
                            codigo_qr=f"RX-{hoy.year}-{random.randint(100000, 999999)}",
                            estado="vigente", indicaciones=registro_kwargs.get("indicaciones"))
            db.add(receta)
            db.flush()
            for med, dosis, frec, dur in medicamentos:
                db.add(RecetaMedicamento(receta_id=receta.id, medicamento=med, dosis=dosis,
                                         frecuencia=frec, duracion=dur))

        # --- pipeline de QA
        protocolo = db.scalar(select(ProtocoloQA).where(
            ProtocoloQA.tipo_consulta_id == tipo.id, ProtocoloQA.activo.is_(True)))
        items = db.scalars(select(ProtocoloItem).where(
            ProtocoloItem.protocolo_id == protocolo.id).order_by(ProtocoloItem.orden)).all()

        reporte = ejecutar_analisis(transcripcion, items, consulta.duracion_segundos)

        analisis = AnalisisConsulta(
            consulta_id=consulta.id, protocolo_id=protocolo.id, transcripcion=transcripcion,
            resumen=generar_borrador_resumen(transcripcion),
            pct_habla_medico=reporte.pct_medico, pct_habla_paciente=reporte.pct_paciente,
            icp=reporte.icp, criterios_aplicables=reporte.criterios_aplicables,
            criterios_cumplidos=reporte.criterios_cumplidos,
            estado_revision=estado_revision,
        )
        if estado_revision != "pendiente":
            analisis.revisado_por = medico.id
            analisis.revisado_en = fin + timedelta(minutes=18)
            analisis.resumen_aprobado = analisis.resumen
        db.add(analisis)
        db.flush()

        for ev in reporte.items:
            db.add(ResultadoItemQA(analisis_id=analisis.id, item_id=ev.item_id, detectado=ev.detectado,
                                   aplica=ev.aplica, evidencia=ev.evidencia, confianza=ev.confianza))
        for ind in reporte.indicadores:
            db.add(ResultadoIndicador(analisis_id=analisis.id, **ind))
        db.commit()
        print(f"   · {tipo_codigo} {paciente.nombres}: ICP {reporte.icp}% "
              f"({reporte.criterios_cumplidos}/{reporte.criterios_aplicables})")
        return cita

    crear_consulta_completa(
        pacientes[0], medicos[0], "TC-01", 6, time(9, 0), TRANSCRIPCION_TC01,
        dict(motivo="Dolor de garganta y fiebre de 4 días de evolución.",
             sintomas="Odinofagia progresiva, alza térmica vespertina, tos seca, congestión nasal.",
             antecedentes="Amigdalitis a repetición en la infancia. Sin enfermedades crónicas.",
             diagnostico="Faringoamigdalitis aguda, probablemente viral.",
             indicaciones="Ibuprofeno 400 mg VO cada 8 horas por 5 días con alimentos. Gárgaras con agua "
                          "tibia con sal 2 veces al día. Hidratación abundante.",
             seguimiento="Control en 5 días. Atención presencial inmediata si hay dificultad respiratoria, "
                         "imposibilidad de tragar saliva o fiebre que no cede."),
        medicamentos=[("Ibuprofeno 400 mg", "1 comprimido", "Cada 8 horas", "5 días")],
    )

    crear_consulta_completa(
        pacientes[1], medicos[1], "TC-02", 12, time(15, 0), limpiar_transcripcion(TRANSCRIPCION_TC02),
        dict(motivo="Control de hipertensión arterial.",
             sintomas="Cefalea ocasional, una vez por semana. Sin mareos ni visión borrosa.",
             antecedentes="Hipertensión arterial en tratamiento desde hace 2 años.",
             diagnostico="Hipertensión arterial esencial, controlada.",
             indicaciones="Continuar losartán 50 mg VO cada 24 horas por la mañana, por 3 meses.",
             seguimiento="Control en 3 meses con creatinina sérica."),
        medicamentos=[("Losartán 50 mg", "1 tableta", "Cada 24 horas", "3 meses")],
        estado_revision="aprobado",
    )

    # --- Citas próximas / en curso
    def crear_cita(paciente, medico, tipo_codigo, cuando, estado, motivo, con_consentimiento=True):
        cita = Cita(paciente_id=paciente.id, medico_id=medico.id,
                    tipo_consulta_id=tipos[tipo_codigo].id, fecha_hora=cuando,
                    estado=estado, motivo=motivo, google_event_id=None)
        db.add(cita)
        db.flush()
        if con_consentimiento:
            db.add(Consentimiento(cita_id=cita.id, paciente_id=paciente.id, grabacion=True,
                                  transcripcion=True, analisis_qa=True,
                                  otorgado_en=datetime.now() - timedelta(hours=2)))
        db.add(nueva_consulta(cita))
        # Las notificaciones y recordatorios ya no se simulan: los genera el
        # sistema real (notificaciones.py) a partir de estas citas.
        db.commit()
        return cita

    ahora = datetime.now()
    hoy_dt = datetime.combine(hoy, time(0, 0))

    crear_cita(pacientes[0], medicos[0], "TC-02", hoy_dt + timedelta(hours=ahora.hour + 1),
               "programada", "Control de faringoamigdalitis tras tratamiento.")
    crear_cita(pacientes[2], medicos[0], "TC-01", hoy_dt + timedelta(hours=ahora.hour + 2, minutes=30),
               "programada", "Dolor abdominal leve de 2 días.", con_consentimiento=False)
    crear_cita(pacientes[3], medicos[0], "TC-03", hoy_dt + timedelta(days=1, hours=10),
               "programada", "Revisión de resultados de laboratorio.")
    crear_cita(pacientes[1], medicos[1], "TC-04", hoy_dt + timedelta(days=2, hours=9),
               "programada", "Renovación de tratamiento antihipertensivo.")
    crear_cita(pacientes[2], medicos[1], "TC-01", hoy_dt + timedelta(days=3, hours=15),
               "programada", "Erupción cutánea leve.", con_consentimiento=False)

    # ------------------------------------------------------------ auditoría
    print("→ Auditoría…")
    eventos = [
        ("inicio_sesion", "usuario", admin_u.id, "Acceso al panel de administración"),
        ("crear_protocolo", "protocolo_qa", 1, "Alta del protocolo TC-01 versión 1"),
        ("consentimiento_otorgado", "cita", 1, "Paciente autorizó grabación, transcripción y análisis"),
        ("analisis_ejecutado", "analisis_consulta", 1, "Motor de reglas + análisis asistido ejecutados"),
        ("resumen_aprobado", "analisis_consulta", 2, "Borrador de resumen aprobado por el médico"),
        ("receta_emitida", "receta", 1, "Receta digital emitida con código QR"),
        ("audio_eliminado", "consulta", 1, "Audio eliminado tras el procesamiento según política"),
    ]
    base_t = datetime.now() - timedelta(days=3)
    for i, (accion, entidad, eid, detalle) in enumerate(eventos):
        db.add(Auditoria(usuario_id=admin_u.id, actor="Administrador MediQA", rol="administrador",
                         accion=accion, entidad=entidad, entidad_id=str(eid), detalle=detalle,
                         ip="192.168.1.24", creado_en=base_t + timedelta(hours=i * 7)))
    db.commit()
    db.close()

    print("\n✔ Base de datos lista.\n")
    print("  Credenciales de demostración")
    print("  ─────────────────────────────────────────────")
    print("  Paciente         mariana@correo.gt   paciente123")
    print("  Médico           aramirez@mediqa.gt  medico123")
    print("  Administrador    admin@mediqa.gt     admin123")
    print()


if __name__ == "__main__":
    cargar()
