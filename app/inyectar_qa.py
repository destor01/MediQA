"""Inyección de consultas simuladas para la gráfica de control del ICP.

Uso:
    python -m app.inyectar_qa              agrega el escenario (borra antes una inyección previa)
    python -m app.inyectar_qa --limpiar    solo borra las consultas simuladas
    python -m app.inyectar_qa --semilla 7  otro sorteo del mismo escenario

No toca los datos del seed: se apoya en los médicos, tipos y protocolos que ya
existen y crea pacientes propios (correo @sim.mediqa.gt). Cada consulta se marca
con `consulta.audio_ref = "sim:inyectar_qa"` para poder borrarlas después.

El ICP de cada consulta NO se inventa: se parte de las transcripciones de
demostración (TC-01, TC-02, TC-03), se quitan algunas intervenciones del médico
(lo que en la vida real sería una pregunta o una indicación que no se dio) y la
transcripción resultante pasa por el mismo motor de reglas (`ejecutar_analisis`)
que usan las consultas reales.

Escenario (60 consultas en orden cronológico, ~12 semanas hábiles):
    1–20   Proceso normal.
    21     Caso especial: consulta apresurada, ICP muy bajo  → R1.
    22–30  Normal.
    31–38  Racha: 8 consultas por debajo del promedio          → R2.
    39–44  Tendencia: 6 consultas cada vez peor                → R3.
    45     Caso especial: omite signos de alarma, ICP muy bajo → R1.
    46–60  Proceso normal otra vez.
"""
from __future__ import annotations

import argparse
import random
from datetime import date, datetime, time, timedelta

from sqlalchemy import delete, select

from .db import SessionLocal
from .models import (
    AnalisisConsulta,
    Cita,
    Consentimiento,
    Consulta,
    Medico,
    Paciente,
    ProtocoloItem,
    ProtocoloQA,
    RegistroClinico,
    ResultadoIndicador,
    ResultadoItemQA,
    TipoConsulta,
)
from .citas import PROVEEDOR_INTEGRADO
from .qa_engine import ejecutar_analisis, generar_borrador_resumen
from .seed import TRANSCRIPCIONES_DEMO

MARCA = "sim:inyectar_qa"
DOMINIO = "@sim.mediqa.gt"

# Médico que aparece en cada transcripción de demostración.
MEDICO_POR_TIPO = {"TC-01": "aramirez@mediqa.gt", "TC-02": "lestrada@mediqa.gt",
                   "TC-03": "lestrada@mediqa.gt"}

REGISTRO_POR_TIPO = {
    "TC-01": dict(motivo="Dolor de garganta y fiebre.", diagnostico="Faringoamigdalitis aguda."),
    "TC-02": dict(motivo="Control de hipertensión arterial.", diagnostico="Hipertensión arterial esencial."),
    "TC-03": dict(motivo="Revisión de resultados de laboratorio.", diagnostico="Seguimiento de laboratorio."),
}

PACIENTES_SIM = [
    ("Sofía", "Méndez Ruiz"), ("Luis Fernando", "Cabrera Ochoa"), ("Gabriela", "Pineda Soto"),
    ("Héctor", "Ajú Tzoc"), ("Valeria", "Monzón Reyes"), ("Diego", "Herrera Paz"),
    ("Ana Lucía", "Quiñónez Lima"), ("Roberto", "Samayoa Cruz"),
]

# (descripción, ICP mínimo, ICP máximo) por tramo del escenario.
NORMAL = ("normal", 80.0, 100.0)
ESCENARIO = (
    [NORMAL] * 20
    + [("consulta apresurada", 0.0, 50.0)]
    + [NORMAL] * 9
    + [("racha bajo el promedio", 70.0, 79.0)] * 8
    + [("tendencia a la baja", None, None)] * 6
    + [("omite signos de alarma", 0.0, 50.0)]
    + [NORMAL] * 15
)
TENDENCIA = [100.0, 90.0, 84.0, 78.0, 70.0, 60.0]  # objetivos aproximados, estrictamente decrecientes
# Tramos que deben verse como variación común, con su valor central aproximado.
ESTABLES = {"normal": 87.0}


def _sin_patron(candidatos, previos: list[float], centro: float):
    """Evita que el azar fabrique una señal en los tramos normales.

    Descarta los valores que formarían más de 4 seguidos del mismo lado del centro
    o dos seguidos muy alejados (más de 8 puntos) del mismo lado.
    """
    lado = lambda v: (v > centro) - (v < centro)
    filtrados = candidatos
    if len(previos) >= 4 and len({lado(v) for v in previos[-4:]}) == 1:
        filtrados = [c for c in filtrados if lado(c[0]) != lado(previos[-1])]
    if previos and abs(previos[-1] - centro) > 8:
        filtrados = [c for c in filtrados
                     if not (abs(c[0] - centro) > 8 and lado(c[0]) == lado(previos[-1]))]
    return filtrados or candidatos


def borrar(db) -> int:
    citas = db.scalars(select(Consulta.cita_id).where(Consulta.audio_ref == MARCA)).all()
    if citas:
        # Las tablas hijas (consulta, análisis, resultados, consentimiento) caen por ON DELETE CASCADE.
        db.execute(delete(Cita).where(Cita.id.in_(citas)))
    db.execute(delete(Paciente).where(Paciente.correo.like(f"%{DOMINIO}")))
    db.commit()
    return len(citas)


def _variantes(rng: random.Random, transcripcion: str, items, n: int = 500):
    """Genera transcripciones quitando intervenciones del médico y las evalúa."""
    lineas = transcripcion.strip().splitlines()
    del_medico = [i for i, l in enumerate(lineas) if l.startswith("MÉDICO")]
    salida = {}
    for _ in range(n):
        k = rng.choice([0, 0, 1, 1, 1, 2, 2, 3, 4, 5, 6, 7, 8])
        quitar = set(rng.sample(del_medico, min(k, len(del_medico))))
        for i in list(quitar):  # también la respuesta del paciente a esa intervención
            if i + 1 < len(lineas) and lineas[i + 1].startswith("PACIENTE"):
                quitar.add(i + 1)
        clave = frozenset(quitar)
        if clave in salida:
            continue
        texto = "\n".join(l for i, l in enumerate(lineas) if i not in quitar)
        salida[clave] = (ejecutar_analisis(texto, items, None).icp, texto)
    return list(salida.values())


def _fechas(n: int, hasta: date) -> list[datetime]:
    """n horarios en días hábiles (dos por día) que terminan dos días antes de `hasta`."""
    horas = [time(8, 30), time(10, 0), time(11, 15), time(14, 30), time(16, 0)]
    dias, d = [], hasta - timedelta(days=2)
    while len(dias) < (n + 1) // 2:
        if d.weekday() < 5:
            dias.append(d)
        d -= timedelta(days=1)
    dias.reverse()
    return [datetime.combine(dias[i // 2], horas[(i % 2) * 2 + (i // 2) % 2]) for i in range(n)]


def inyectar(semilla: int = 2026) -> None:
    rng = random.Random(semilla)
    db = SessionLocal()
    previas = borrar(db)
    if previas:
        print(f"→ Se borraron {previas} consultas simuladas anteriores.")

    tipos, items, protocolos, medicos = {}, {}, {}, {}
    for codigo in MEDICO_POR_TIPO:
        t = db.scalar(select(TipoConsulta).where(TipoConsulta.codigo == codigo))
        p = db.scalar(select(ProtocoloQA).where(ProtocoloQA.tipo_consulta_id == t.id,
                                                ProtocoloQA.activo.is_(True)))
        m = db.scalar(select(Medico).where(Medico.correo == MEDICO_POR_TIPO[codigo]))
        if not (t and p and m):
            raise SystemExit("Faltan datos base: ejecute primero  python -m app.seed")
        tipos[codigo], protocolos[codigo], medicos[codigo] = t, p, m
        items[codigo] = db.scalars(select(ProtocoloItem).where(ProtocoloItem.protocolo_id == p.id)
                                   .order_by(ProtocoloItem.orden)).all()

    print("→ Generando variantes de transcripción y evaluándolas con el motor de QA…")
    pool = [(icp, codigo, texto) for codigo in MEDICO_POR_TIPO
            for icp, texto in _variantes(rng, TRANSCRIPCIONES_DEMO[codigo], items[codigo])]

    pacientes = []
    for i, (nombres, apellidos) in enumerate(PACIENTES_SIM):
        p = Paciente(nombres=nombres, apellidos=apellidos,
                     correo=f"{nombres.split()[0].lower()}.{i}{DOMINIO}",
                     fecha_nacimiento=date(1960 + i * 5, 1 + i, 10 + i))
        db.add(p)
        pacientes.append(p)
    db.flush()

    recientes = {d: [] for d in ESTABLES}
    ocupadas = {(m, f) for m, f in db.execute(select(Cita.medico_id, Cita.fecha_hora))}
    fechas = _fechas(len(ESCENARIO), date.today())
    anterior = None
    for n, ((desc, lo, hi), inicio) in enumerate(zip(ESCENARIO, fechas), start=1):
        if lo is None:  # tendencia: el más cercano al objetivo y menor que el anterior
            paso = n - (ESCENARIO.index(("tendencia a la baja", None, None)) + 1)
            objetivo = TENDENCIA[paso]
            if paso == 0:
                anterior = None  # la tendencia arranca desde arriba
            candidatos = [c for c in pool if anterior is None or c[0] < anterior]
            candidatos.sort(key=lambda c: (abs(c[0] - objetivo), rng.random()))
            icp, codigo, texto = candidatos[0]
        else:
            candidatos = [c for c in pool if lo <= c[0] <= hi]
            if desc in ESTABLES:
                candidatos = _sin_patron(candidatos, recientes[desc], ESTABLES[desc])
            icp, codigo, texto = rng.choice(candidatos)
            if desc in ESTABLES:
                recientes[desc].append(icp)
        anterior = icp

        medico, tipo, protocolo = medicos[codigo], tipos[codigo], protocolos[codigo]
        # Un médico no puede tener dos citas en la misma franja (uq_cita_medico_franja):
        # si el horario ya está ocupado por una cita real, se corre 20 minutos.
        while (medico.id, inicio) in ocupadas:
            inicio += timedelta(minutes=20)
        ocupadas.add((medico.id, inicio))
        paciente = rng.choice(pacientes)
        cita = Cita(paciente_id=paciente.id, medico_id=medico.id, tipo_consulta_id=tipo.id,
                    fecha_hora=inicio, estado="finalizada", motivo=REGISTRO_POR_TIPO[codigo]["motivo"])
        db.add(cita)
        db.flush()
        db.add(Consentimiento(cita_id=cita.id, paciente_id=paciente.id, grabacion=True,
                              transcripcion=True, analisis_qa=True,
                              otorgado_en=inicio - timedelta(minutes=5)))
        fin = inicio + timedelta(seconds=len(texto.splitlines()) * 42 + rng.randint(60, 240))
        consulta = Consulta(cita_id=cita.id, proveedor=PROVEEDOR_INTEGRADO,
                            enlace_sesion=f"/paciente/consulta/{cita.id}",
                            inicio_real=inicio, fin_real=fin, estado="finalizada",
                            audio_ref=MARCA, audio_eliminado_en=fin + timedelta(minutes=4))
        db.add(consulta)
        db.flush()
        db.add(RegistroClinico(consulta_id=consulta.id, **REGISTRO_POR_TIPO[codigo]))

        reporte = ejecutar_analisis(texto, items[codigo], consulta.duracion_segundos)
        revisado = n < len(ESCENARIO) - 3
        analisis = AnalisisConsulta(
            consulta_id=consulta.id, protocolo_id=protocolo.id, transcripcion=texto,
            resumen=generar_borrador_resumen(texto),
            pct_habla_medico=reporte.pct_medico, pct_habla_paciente=reporte.pct_paciente,
            icp=reporte.icp, criterios_aplicables=reporte.criterios_aplicables,
            criterios_cumplidos=reporte.criterios_cumplidos,
            estado_revision="aprobado" if revisado else "pendiente",
            revisado_por=medico.id if revisado else None,
            revisado_en=fin + timedelta(minutes=20) if revisado else None,
            creado_en=fin + timedelta(minutes=2),
        )
        if revisado:
            analisis.resumen_aprobado = analisis.resumen
        db.add(analisis)
        db.flush()
        for ev in reporte.items:
            db.add(ResultadoItemQA(analisis_id=analisis.id, item_id=ev.item_id, detectado=ev.detectado,
                                   aplica=ev.aplica, evidencia=ev.evidencia, confianza=ev.confianza))
        for ind in reporte.indicadores:
            db.add(ResultadoIndicador(analisis_id=analisis.id, **ind))
        marca = "" if desc == "normal" else f"   ← {desc}"
        print(f"   {n:>2}. {inicio:%d/%m %H:%M}  {codigo}  ICP {reporte.icp:6.2f}%{marca}")

    db.commit()
    print(f"\n✔ {len(ESCENARIO)} consultas simuladas agregadas.")
    print("  Ábralas en Administración › Gráfica de control.")
    print("  Para quitarlas:  python -m app.inyectar_qa --limpiar")
    db.close()


def main() -> None:
    ap = argparse.ArgumentParser(description="Consultas simuladas para la gráfica de control del ICP.")
    ap.add_argument("--limpiar", action="store_true", help="solo borra las consultas simuladas")
    ap.add_argument("--semilla", type=int, default=2026, help="semilla del sorteo (reproducible)")
    args = ap.parse_args()
    if args.limpiar:
        db = SessionLocal()
        print(f"✔ Se borraron {borrar(db)} consultas simuladas.")
        db.close()
    else:
        inyectar(args.semilla)


if __name__ == "__main__":
    main()
