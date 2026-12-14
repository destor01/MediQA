"""Cuestionario previo a la consulta y análisis asistido para el médico.

Flujo:
  1. Tras reservar, el paciente responde un cuestionario corto. Las preguntas
     comunes se complementan con preguntas propias de cada tipo de consulta.
  2. Si marca algún signo de alarma, se le indica DE INMEDIATO que acuda a un
     servicio de emergencia (no se espera a la cita) y el aviso al médico va marcado.
  3. En segundo plano se genera el análisis previo: con Claude si hay
     ANTHROPIC_API_KEY, y si no, con un resumen por reglas (siempre disponible).
  4. El análisis aparece en la sala de consulta del médico y se le envía por
     Telegram si vinculó su cuenta.

El análisis es ORIENTATIVO: ayuda al médico a preparar la consulta, no es un
diagnóstico y no se guarda como información clínica validada (misma regla que el
resumen post-consulta, documento 6.1).
"""
from __future__ import annotations

import json
import logging
import re
import threading
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .db import Base, SessionLocal, engine
from .models import Cita, CuestionarioPrevio

log = logging.getLogger("mediqa.preconsulta")

# --------------------------------------------------------------------------
# Definición de preguntas
# --------------------------------------------------------------------------
# Tipos: texto | parrafo | opcion | multiple | escala | fecha
# `requerida` solo se valida en el servidor para las marcadas.

SIGNOS_ALARMA = [
    "Dificultad para respirar o falta de aire",
    "Dolor, presión u opresión en el pecho",
    "Desmayo o pérdida de conciencia",
    "Confusión, dificultad para hablar o debilidad de un lado del cuerpo",
    "Sangrado abundante que no se detiene",
    "Fiebre mayor de 39.5 °C que no baja con medicamento",
    "No puede tragar líquidos o vomita todo lo que toma",
    "Dolor muy intenso y repentino",
    "Pensamientos de hacerse daño",
]

COMUNES_INICIO = [
    {"id": "sintoma_principal", "tipo": "parrafo", "requerida": True,
     "texto": "¿Qué es lo que más le molesta o el motivo principal de su consulta?",
     "ayuda": "Con sus palabras. Ej.: dolor de garganta y fiebre."},
    {"id": "desde_cuando", "tipo": "opcion", "texto": "¿Desde cuándo?",
     "opciones": ["Hoy", "1 a 3 días", "4 a 7 días", "1 a 4 semanas", "Más de un mes", "No aplica"]},
    {"id": "intensidad", "tipo": "escala", "texto": "¿Qué tan fuerte es la molestia? (0 = nada, 10 = la peor)"},
    {"id": "evolucion", "tipo": "opcion", "texto": "¿Cómo ha evolucionado?",
     "opciones": ["Mejorando", "Igual", "Empeorando", "Va y viene", "No aplica"]},
    {"id": "sintomas_asociados", "tipo": "multiple", "texto": "¿Tiene alguno de estos síntomas?",
     "opciones": ["Fiebre", "Tos", "Dolor de garganta", "Congestión nasal", "Dolor de cabeza",
                  "Náuseas o vómitos", "Diarrea", "Dolor abdominal", "Mareo", "Erupción en la piel",
                  "Cansancio", "Dolor muscular"]},
]

POR_TIPO = {
    "TC-02": [
        {"id": "diagnostico_previo", "tipo": "texto",
         "texto": "¿Qué le diagnosticaron o por qué le dan seguimiento?"},
        {"id": "adherencia", "tipo": "opcion", "texto": "¿Ha seguido las indicaciones o el tratamiento?",
         "opciones": ["Sí, todos los días", "Olvidé algunas dosis", "Lo dejé de tomar", "No me indicaron tratamiento"]},
        {"id": "cambios", "tipo": "parrafo", "texto": "¿Ha notado algo nuevo o diferente desde la última consulta?"},
    ],
    "TC-03": [
        {"id": "examen", "tipo": "texto", "requerida": True,
         "texto": "¿Qué examen o estudio quiere revisar?", "ayuda": "Ej.: hematología, glucosa, rayos X de tórax."},
        {"id": "fecha_examen", "tipo": "fecha", "texto": "¿Cuándo se lo hizo?"},
        {"id": "motivo_examen", "tipo": "texto", "texto": "¿Por qué se lo pidieron?"},
        {"id": "resultado_texto", "tipo": "parrafo",
         "texto": "Si lo tiene a mano, copie los valores principales del resultado (opcional)"},
    ],
    "TC-04": [
        {"id": "tratamiento_renovar", "tipo": "texto", "requerida": True,
         "texto": "¿Qué tratamiento desea continuar o renovar? (nombre, dosis y frecuencia)"},
        {"id": "tiempo_tratamiento", "tipo": "opcion", "texto": "¿Hace cuánto lo toma?",
         "opciones": ["Menos de 1 mes", "1 a 6 meses", "6 meses a 1 año", "Más de 1 año"]},
        {"id": "adherencia", "tipo": "opcion", "texto": "¿Lo ha tomado como se lo indicaron?",
         "opciones": ["Sí, todos los días", "Olvidé algunas dosis", "Lo dejé de tomar"]},
        {"id": "efectos_adversos", "tipo": "texto", "texto": "¿Le ha causado alguna molestia o efecto secundario?"},
    ],
}

COMUNES_FIN = [
    {"id": "medicamentos", "tipo": "parrafo", "texto": "¿Qué medicamentos toma actualmente (incluidos los que tomó para esta molestia)?",
     "ayuda": "Escriba «ninguno» si no toma."},
    {"id": "alergias", "tipo": "texto", "requerida": True, "texto": "¿Es alérgico/a a algún medicamento o alimento?",
     "ayuda": "Escriba «ninguna» si no tiene."},
    {"id": "cronicas", "tipo": "multiple", "texto": "¿Tiene alguna de estas condiciones?",
     "opciones": ["Hipertensión", "Diabetes", "Asma o EPOC", "Enfermedad del corazón", "Enfermedad renal",
                  "Embarazo o posible embarazo", "Otra condición crónica"]},
    {"id": "alarmas", "tipo": "multiple", "texto": "¿Tiene AHORA alguno de estos signos?",
     "ayuda": "Si marca alguno, le indicaremos qué hacer de inmediato.", "opciones": SIGNOS_ALARMA, "alarma": True},
    {"id": "comentario", "tipo": "parrafo", "texto": "¿Algo más que quiera que sepa su médico? (opcional)"},
]


def preguntas_para(cita: Cita) -> list[dict]:
    codigo = cita.tipo_consulta.codigo if cita.tipo_consulta else "TC-01"
    return COMUNES_INICIO + POR_TIPO.get(codigo, []) + COMUNES_FIN


def leer_formulario(cita: Cita, form) -> tuple[dict, list[str]]:
    """Convierte el formulario en {id: respuesta} y devuelve también los faltantes requeridos."""
    respuestas: dict = {}
    faltantes: list[str] = []
    for p in preguntas_para(cita):
        if p["tipo"] == "multiple":
            valor = [v for v in form.getlist(p["id"]) if v in p["opciones"]]
        else:
            valor = (form.get(p["id"]) or "").strip()[:2000]
            if p["tipo"] == "opcion" and valor and valor not in p["opciones"]:
                valor = ""
            if p["tipo"] == "escala" and valor and not (valor.isdigit() and 0 <= int(valor) <= 10):
                valor = ""
        respuestas[p["id"]] = valor
        if p.get("requerida") and not valor:
            faltantes.append(p["texto"])
    return respuestas, faltantes


def respuestas_legibles(cita: Cita, respuestas: dict) -> list[tuple[str, str]]:
    """[(pregunta, respuesta en texto)] en el orden del cuestionario, sin vacíos."""
    salida = []
    for p in preguntas_para(cita):
        v = respuestas.get(p["id"])
        if isinstance(v, list):
            v = ", ".join(v)
        if v:
            salida.append((p["texto"], str(v)))
    return salida


def cargar(c: CuestionarioPrevio | None) -> tuple[dict, dict | None]:
    if not c:
        return {}, None
    try:
        resp = json.loads(c.respuestas or "{}")
    except json.JSONDecodeError:
        resp = {}
    try:
        analisis = json.loads(c.analisis) if c.analisis else None
    except json.JSONDecodeError:
        analisis = None
    return resp, analisis


# --------------------------------------------------------------------------
# Guardado
# --------------------------------------------------------------------------


def guardar(db: Session, cita: Cita, respuestas: dict) -> CuestionarioPrevio:
    c = cita.cuestionario or CuestionarioPrevio(cita_id=cita.id)
    alarmas = respuestas.get("alarmas") or []
    c.respuestas = json.dumps(respuestas, ensure_ascii=False)
    c.alarma = bool(alarmas)
    c.alarmas = "; ".join(alarmas) or None
    c.completado_en = datetime.now().astimezone()
    c.analisis_estado = "pendiente"
    c.analisis = None
    db.add(c)
    db.commit()
    db.refresh(c)
    return c


# --------------------------------------------------------------------------
# Análisis
# --------------------------------------------------------------------------

SISTEMA_IA = """Eres un asistente clínico de apoyo para médicos de atención primaria en una plataforma de teleconsulta (MediQA, Guatemala).
Recibes el cuestionario previo que respondió el paciente. Tu objetivo es ayudar al médico a PREPARAR la consulta en menos de un minuto de lectura.

Reglas:
- Te diriges al MÉDICO, en español, con lenguaje clínico conciso.
- Básate solo en lo que respondió el paciente; no inventes datos. Si algo importante falta, inclúyelo en "datos_faltantes".
- "hipotesis" son posibilidades a valorar por el médico, nunca un diagnóstico. Máximo 4, de la más a la menos probable, con una justificación breve basada en las respuestas.
- Señala en "alertas" cualquier signo de alarma, combinación de riesgo (p. ej. embarazo + medicamento, fiebre alta + enfermedad crónica) o motivo que podría no ser apto para teleconsulta.
- "preguntas_sugeridas": preguntas concretas para hacer durante la consulta.
- Si el motivo encaja con un tipo de consulta distinto al agendado, menciónalo en "observaciones".

Responde SOLO con un objeto JSON válido, sin texto adicional, con esta forma exacta:
{"resumen": "2-3 frases", "alertas": ["..."], "hipotesis": [{"nombre": "...", "justificacion": "..."}], "preguntas_sugeridas": ["..."], "datos_faltantes": ["..."], "apto_teleconsulta": "si" | "dudoso" | "no", "observaciones": "..."}"""


def _contexto_paciente(cita: Cita, respuestas: dict) -> str:
    p = cita.paciente
    lineas = [
        f"Tipo de consulta agendada: {cita.tipo_consulta.codigo} — {cita.tipo_consulta.nombre}" if cita.tipo_consulta else "Tipo de consulta: no especificado",
        f"Paciente: {p.edad} años" if p.edad else "Paciente: edad no registrada",
        f"Motivo escrito al reservar: {cita.motivo or '—'}",
        "",
        "Respuestas del cuestionario:",
    ]
    for pregunta, valor in respuestas_legibles(cita, respuestas):
        lineas.append(f"- {pregunta} → {valor}")
    return "\n".join(lineas)


def _extraer_json(texto: str) -> dict:
    m = re.search(r"\{.*\}", texto, re.S)
    if not m:
        raise ValueError("La respuesta no contiene JSON")
    data = json.loads(m.group(0))
    if not isinstance(data, dict) or "resumen" not in data:
        raise ValueError("JSON sin el formato esperado")
    return data


def analisis_por_reglas(cita: Cita, respuestas: dict) -> dict:
    """Resumen determinista: siempre disponible, sin hipótesis diagnósticas."""
    r = respuestas
    partes = []
    if r.get("sintoma_principal"):
        partes.append(f"Consulta por: {r['sintoma_principal'].rstrip('.')}")
    if r.get("desde_cuando") and r["desde_cuando"] != "No aplica":
        partes.append(f"desde {r['desde_cuando'].lower()}")
    if r.get("intensidad"):
        partes.append(f"intensidad {r['intensidad']}/10")
    if r.get("evolucion") and r["evolucion"] != "No aplica":
        partes.append(f"evolución: {r['evolucion'].lower()}")
    resumen = ", ".join(partes) + "." if partes else "El paciente no describió el motivo."
    if r.get("sintomas_asociados"):
        resumen += f" Refiere además: {', '.join(r['sintomas_asociados'])}."
    if r.get("cronicas"):
        resumen += f" Condiciones: {', '.join(r['cronicas'])}."

    alertas = [f"Signo de alarma referido: {a}" for a in (r.get("alarmas") or [])]
    if r.get("intensidad", "").isdigit() and int(r["intensidad"]) >= 8:
        alertas.append(f"Intensidad referida alta ({r['intensidad']}/10).")
    if "Embarazo o posible embarazo" in (r.get("cronicas") or []):
        alertas.append("Embarazo o posible embarazo: considerar antes de indicar medicamentos.")
    if r.get("adherencia") in ("Olvidé algunas dosis", "Lo dejé de tomar"):
        alertas.append(f"Adherencia: {r['adherencia'].lower()}.")

    alergias = (r.get("alergias") or "").strip().lower()
    faltantes = []
    if not alergias:
        faltantes.append("Alergias no informadas: verificar antes de indicar medicamentos.")
    if not r.get("medicamentos"):
        faltantes.append("Medicamentos actuales no informados.")
    if not r.get("desde_cuando"):
        faltantes.append("Tiempo de evolución no informado.")

    preguntas = ["Confirmar identidad y motivo principal.",
                 "Explorar signos de alarma pertinentes al motivo."]
    if alergias and alergias not in ("ninguna", "ninguno", "no", "no tengo", "n/a"):
        preguntas.append(f"Confirmar alergia referida ({r['alergias']}) y tipo de reacción.")
    if r.get("examen"):
        preguntas.append(f"Revisar el resultado de: {r['examen']}.")

    return {
        "resumen": resumen,
        "alertas": alertas,
        "hipotesis": [],
        "preguntas_sugeridas": preguntas,
        "datos_faltantes": faltantes,
        "apto_teleconsulta": "dudoso" if r.get("alarmas") else "si",
        "observaciones": "Resumen automático por reglas. Las hipótesis clínicas se generan cuando el motor Claude está configurado.",
    }


def analizar(db: Session, c: CuestionarioPrevio) -> None:
    """Genera el análisis (Claude o reglas) y lo guarda."""
    from .bot_comandos import _llamar_claude, llm_configurado

    cita = c.cita
    respuestas, _ = cargar(c)
    data, origen = None, "reglas"
    if llm_configurado():
        try:
            texto = _llamar_claude(SISTEMA_IA, [{"role": "user", "content": _contexto_paciente(cita, respuestas)}],
                                   max_tokens=1200)
            data, origen = _extraer_json(texto), "claude"
        except Exception as e:
            log.warning("Análisis previo con Claude falló, se usa el de reglas: %s", e)
    if data is None:
        data = analisis_por_reglas(cita, respuestas)
    # Los signos de alarma marcados por el paciente siempre aparecen, aunque el modelo los omita.
    for a in respuestas.get("alarmas") or []:
        if not any(a.lower()[:20] in x.lower() for x in data.get("alertas", [])):
            data.setdefault("alertas", []).insert(0, f"Signo de alarma referido: {a}")
    c.analisis = json.dumps(data, ensure_ascii=False)
    c.analisis_origen = origen
    c.analisis_estado = "listo"
    c.analizado_en = datetime.now().astimezone()
    db.commit()


def mensaje_medico(c: CuestionarioPrevio, analisis: dict) -> str:
    cita = c.cita
    cab = "🚨 PRE-CONSULTA CON SIGNOS DE ALARMA" if c.alarma else "📝 Pre-consulta lista"
    tipo = f" · {cita.tipo_consulta.codigo}" if cita.tipo_consulta else ""
    lineas = [f"{cab}\n{cita.paciente.nombre_completo} · {cita.fecha_hora:%d/%m %H:%M}{tipo}", "",
              analisis.get("resumen", "")]
    if analisis.get("alertas"):
        lineas += ["", "⚠️ Alertas:"] + [f"• {a}" for a in analisis["alertas"]]
    if analisis.get("hipotesis"):
        lineas += ["", "Hipótesis a valorar (no diagnóstico):"] + [
            f"• {h.get('nombre')}" for h in analisis["hipotesis"] if isinstance(h, dict)]
    if analisis.get("datos_faltantes"):
        lineas += ["", "Falta confirmar:"] + [f"• {d}" for d in analisis["datos_faltantes"]]
    lineas += ["", f"Abrir sala: {settings.BASE_URL}/medico/consulta/{cita.id}",
               "Generado por IA · orientativo, requiere su valoración."]
    return "\n".join(lineas)[:4000]


def notificar_medico(db: Session, c: CuestionarioPrevio) -> None:
    from . import telegram_bot as tg
    from .models import Notificacion
    from .telegram_models import TelegramChat

    _, analisis = cargar(c)
    if not analisis:
        return
    cita = c.cita
    texto = mensaje_medico(c, analisis)
    n = Notificacion(medico_id=cita.medico_id, paciente_id=cita.paciente_id, cita_id=cita.id,
                     canal="telegram", tipo="preconsulta_medico", mensaje=texto, estado_envio="pendiente")
    db.add(n)
    db.flush()
    chat = db.scalar(select(TelegramChat).where(TelegramChat.medico_id == cita.medico_id)
                     .order_by(TelegramChat.vinculado_en.desc().nullslast()))
    if not chat or not tg.configurado():
        n.estado_envio = "sin_canal"
    else:
        m = tg.enviar(db, chat, texto, automatico=True)
        n.estado_envio = "error" if m.error else "enviado"
        if not m.error:
            n.enviado_en = datetime.now().astimezone()
    db.commit()


def _procesar(cuestionario_id: int) -> None:
    with SessionLocal() as db:
        c = db.get(CuestionarioPrevio, cuestionario_id)
        if not c:
            return
        try:
            analizar(db, c)
        except Exception:
            db.rollback()
            log.exception("No se pudo analizar el cuestionario %s", cuestionario_id)
            c = db.get(CuestionarioPrevio, cuestionario_id)
            c.analisis_estado = "error"
            db.commit()
            return
        try:
            notificar_medico(db, c)
        except Exception:
            db.rollback()
            log.exception("No se pudo avisar al médico del cuestionario %s", cuestionario_id)


def procesar_en_segundo_plano(cuestionario_id: int) -> None:
    """El análisis con Claude puede tardar unos segundos: no se bloquea al paciente."""
    threading.Thread(target=_procesar, args=(cuestionario_id,), name="preconsulta", daemon=True).start()


def asegurar_esquema() -> None:
    """Crea la tabla en bases ya existentes (sin tener que correr el seed)."""
    try:
        Base.metadata.create_all(engine, tables=[CuestionarioPrevio.__table__])
    except Exception as e:
        log.warning("No se pudo crear la tabla cuestionario_previo: %s", type(e).__name__)
