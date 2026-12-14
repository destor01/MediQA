"""Motor de aseguramiento de la calidad (QA).

Implementa el flujo del documento (5.1):

    Teleconsulta → Audio → Speech-to-Text → Transcripción
                → Motor de reglas + análisis de IA → Reporte QA → Revisión

Este módulo cubre las tres etapas posteriores a la transcripción:

  1. `evaluar_protocolo`  — motor de reglas parametrizable (5.2.1). Determinista,
     trazable y configurable desde el panel de administración. No depende de la
     respuesta libre de un modelo de lenguaje.
  2. `calcular_indicadores` — indicadores de calidad de interacción QI-01 … QI-08 (5.10).
  3. `generar_borrador_resumen` — borrador estructurado (5.12) que SIEMPRE queda en
     estado `pendiente` hasta que un médico lo revisa (RF-34, 6.1).

Sustitución por servicios reales
--------------------------------
`transcribir_audio()` y `analizar_con_llm()` son los dos puntos de extensión.
Hoy devuelven resultados a partir de la transcripción almacenada; en el prototipo
final se conectan a Whisper / faster-whisper y al motor LLM respectivamente, sin
cambiar el resto del flujo ni el modelo de datos.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field

# --------------------------------------------------------------------------
# Utilidades de texto
# --------------------------------------------------------------------------


def normalizar(texto: str) -> str:
    """Minúsculas sin acentos, para que los patrones no dependan de la tilde."""
    texto = texto.lower()
    texto = unicodedata.normalize("NFD", texto)
    return "".join(c for c in texto if unicodedata.category(c) != "Mn")


@dataclass
class Turno:
    hablante: str  # medico | paciente | otro
    texto: str
    segundos: float = 0.0
    interrupcion: bool = False


def parsear_transcripcion(transcripcion: str) -> list[Turno]:
    """Convierte la transcripción diarizada en turnos.

    Formato esperado por línea:  `MÉDICO: texto…`  /  `PACIENTE: texto…`
    Un `[interrupción]` al final de una línea marca solapamiento detectado (QI-03).
    """
    turnos: list[Turno] = []
    for linea in (transcripcion or "").splitlines():
        linea = linea.strip()
        if not linea or ":" not in linea:
            continue
        etiqueta, _, texto = linea.partition(":")
        etiqueta_n = normalizar(etiqueta).strip()
        if etiqueta_n.startswith("medic") or etiqueta_n.startswith("dr"):
            hablante = "medico"
        elif etiqueta_n.startswith("pacient"):
            hablante = "paciente"
        else:
            hablante = "otro"
        interrupcion = "[interrupcion]" in normalizar(texto)
        texto = re.sub(r"\[interrupci[oó]n\]", "", texto, flags=re.I).strip()
        # Estimación de tiempo de habla: ~2.6 palabras por segundo. Mientras no haya
        # diarización con marcas de tiempo (Whisper), QI-02 es una aproximación por
        # número de palabras, no tiempo medido.
        segundos = max(1.0, len(texto.split()) / 2.6)
        turnos.append(Turno(hablante, texto, segundos, interrupcion))
    return turnos


# --------------------------------------------------------------------------
# 1 · Speech-to-Text (punto de extensión)
# --------------------------------------------------------------------------


def transcribir_audio(audio_ref: str | None, transcripcion_existente: str | None = None) -> str:
    """Punto de extensión para Whisper / faster-whisper.

    En el prototipo actual devuelve la transcripción ya asociada a la consulta.
    Al integrar el servicio real basta con reemplazar el cuerpo de esta función:
    el contrato (referencia de audio → texto diarizado) no cambia.
    """
    if transcripcion_existente:
        return transcripcion_existente
    return ""


# --------------------------------------------------------------------------
# 2 · Motor de reglas parametrizable
# --------------------------------------------------------------------------


def dividir_patrones(texto: str | None) -> list[str]:
    """Separa los patrones de un criterio por `|`, pero solo en el nivel superior.

    Antes se usaba `texto.split("|")`, que rompía las alternativas agrupadas: el
    patrón `cuando\\s+se\\s+lo\\s+(hizo|realizo)` quedaba partido en dos expresiones
    inválidas y el criterio nunca se detectaba. Aquí un `|` dentro de paréntesis o
    corchetes se conserva como parte de la expresión regular.
    """
    if not texto:
        return []
    partes, actual, nivel, escape = [], [], 0, False
    for ch in texto:
        if escape:
            actual.append(ch)
            escape = False
            continue
        if ch == "\\":
            actual.append(ch)
            escape = True
            continue
        if ch in "([":
            nivel += 1
        elif ch in ")]" and nivel > 0:
            nivel -= 1
        if ch == "|" and nivel == 0:
            partes.append("".join(actual))
            actual = []
        else:
            actual.append(ch)
    partes.append("".join(actual))
    return [p for p in partes if p.strip()]


@dataclass
class EvaluacionItem:
    item_id: int
    codigo: str
    detectado: bool
    aplica: bool
    evidencia: str | None
    confianza: float


@dataclass
class ReporteQA:
    items: list[EvaluacionItem] = field(default_factory=list)
    criterios_aplicables: int = 0
    criterios_cumplidos: int = 0
    icp: float = 0.0
    pct_medico: float = 0.0
    pct_paciente: float = 0.0
    duracion_segundos: int = 0
    indicadores: list[dict] = field(default_factory=list)


def _buscar_evidencia(turnos: list[Turno], patrones: list[str],
                      hablantes: tuple[str, ...] | None = ("medico",)) -> tuple[str | None, float]:
    """Devuelve la primera frase que coincide con algún patrón.

    Por defecto solo se buscan los turnos del MÉDICO: el checklist evalúa lo que el
    profesional hizo (preguntó, explicó, verificó). Si el paciente dice «soy alérgico
    a la penicilina» sin que el médico lo haya preguntado, el criterio de alergias NO
    debe darse por cumplido. Con `hablantes=None` se busca en toda la conversación;
    se usa para las condiciones de aplicabilidad (`patron_aplica`), que describen la
    consulta y no la conducta del médico.

    La confianza refleja cuántos patrones distintos del criterio aparecieron, de modo
    que un criterio evidenciado por varias señales se reporta con mayor certeza.
    """
    if not patrones:
        return None, 0.0
    encontrados = set()
    evidencia = None
    for turno in turnos:
        if hablantes is not None and turno.hablante not in hablantes:
            continue
        texto_n = normalizar(turno.texto)
        for patron in patrones:
            patron_n = normalizar(patron).strip()
            if not patron_n:
                continue
            try:
                hallado = re.search(patron_n, texto_n) is not None
            except re.error:
                hallado = patron_n in texto_n
            if hallado:
                encontrados.add(patron_n)
                if evidencia is None:
                    etiqueta = {"medico": "Médico", "paciente": "Paciente"}.get(turno.hablante, "—")
                    frase = turno.texto if len(turno.texto) <= 220 else turno.texto[:217] + "…"
                    evidencia = f"{etiqueta}: “{frase}”"
    if not encontrados:
        return None, 0.0
    confianza = min(0.95, 0.60 + 0.12 * (len(encontrados) - 1))
    return evidencia, round(confianza, 3)


def evaluar_protocolo(transcripcion: str, items) -> list[EvaluacionItem]:
    """Aplica cada criterio del protocolo sobre la transcripción.

    Regla de redacción del documento (4.3): la ausencia de evidencia se reporta como
    «criterio no identificado», nunca como incumplimiento del profesional.
    """
    turnos = parsear_transcripcion(transcripcion)
    resultados: list[EvaluacionItem] = []
    for item in items:
        patrones = dividir_patrones(item.patrones)
        evidencia, confianza = _buscar_evidencia(turnos, patrones)
        detectado = evidencia is not None

        # Aplicabilidad de los criterios «según aplique».
        if not item.segun_aplica:
            aplica = True
        elif item.patron_aplica:
            # La condición se evalúa sobre toda la consulta (médico y paciente): p. ej.
            # el criterio de alergias es exigible porque sí se consideró tratamiento
            # farmacológico.
            cond = dividir_patrones(item.patron_aplica)
            aplica = _buscar_evidencia(turnos, cond, hablantes=None)[0] is not None
        else:
            # LIMITACIÓN CONOCIDA (documentada en el README): un criterio «según aplique»
            # sin `patron_aplica` solo entra al denominador del ICP cuando hay evidencia
            # de él, así que nunca puede restar. Para que pueda contar como «no
            # identificado», el coordinador debe definirle una condición en el panel de
            # protocolos.
            aplica = detectado
        resultados.append(
            EvaluacionItem(
                item_id=item.id,
                codigo=item.codigo,
                detectado=detectado,
                aplica=aplica,
                evidencia=evidencia,
                confianza=confianza,
            )
        )
    return resultados


def calcular_icp(resultados: list[EvaluacionItem]) -> tuple[float, int, int]:
    """ICP = (criterios cumplidos / criterios aplicables) × 100  (documento 5.4)."""
    aplicables = [r for r in resultados if r.aplica]
    cumplidos = [r for r in aplicables if r.detectado]
    if not aplicables:
        return 0.0, 0, 0
    icp = round(len(cumplidos) / len(aplicables) * 100, 2)
    return icp, len(aplicables), len(cumplidos)


# --------------------------------------------------------------------------
# 3 · Indicadores de calidad de interacción (QI-01 … QI-08)
# --------------------------------------------------------------------------

_PREGUNTA_ABIERTA = [
    r"\bcomo\b", r"\bque\s+tal\b", r"\bcuenteme\b", r"\bdescribame\b", r"\bpor\s+que\b",
    r"\ben\s+que\b", r"\bde\s+que\s+manera\b", r"\bqu[eé]\s+m[aá]s\b", r"\bexpliqueme\b",
]
_COMPRENSION = [
    r"me\s+puede\s+repetir", r"rep[ií]tame", r"como\s+(lo\s+)?va\s+a\s+tomar",
    r"cada\s+cuanto\s+.*va\s+a\s+tomar", r"conf[ií]rmeme", r"entendi[oó]\s+bien",
    r"me\s+repite\s+(la|las)\s+(dosis|indicaci)",
]
_PROXIMOS_PASOS = [r"proxim", r"seguimiento", r"volver\s+a\s+consult", r"control\s+en", r"si\s+no\s+mejora"]
_CIERRE = [r"nos\s+vemos", r"que\s+este\s+bien", r"hasta\s+luego", r"cualquier\s+duda", r"gracias\s+a\s+usted"]


def _cuenta(turnos: list[Turno], patrones: list[str], hablante: str = "medico") -> int:
    total = 0
    for turno in turnos:
        if turno.hablante != hablante:
            continue
        texto_n = normalizar(turno.texto)
        if any(re.search(p, texto_n) for p in patrones):
            total += 1
    return total


def calcular_indicadores(transcripcion: str, duracion_segundos: int | None) -> tuple[list[dict], float, float]:
    turnos = parsear_transcripcion(transcripcion)
    t_medico = sum(t.segundos for t in turnos if t.hablante == "medico")
    t_paciente = sum(t.segundos for t in turnos if t.hablante == "paciente")
    total = t_medico + t_paciente

    pct_medico = round(t_medico / total * 100, 1) if total else 0.0
    pct_paciente = round(t_paciente / total * 100, 1) if total else 0.0

    dur = duracion_segundos or int(total)
    interrupciones = sum(1 for t in turnos if t.interrupcion)
    abiertas = _cuenta(turnos, _PREGUNTA_ABIERTA)
    comprension = _cuenta(turnos, _COMPRENSION)
    pasos = _cuenta(turnos, _PROXIMOS_PASOS)
    cierre = _cuenta(turnos, _CIERRE)

    # Claridad de instrucciones: indicaciones concretas sobre qué, cómo o cuándo.
    claridad = _cuenta(turnos, [r"cada\s+\d+\s+hora", r"durante\s+\d+\s+dia", r"\d+\s*(mg|ml|comprimid|tablet)", r"tome\b", r"aplique\b"])

    indicadores = [
        {"codigo": "QI-01", "nombre": "Duración total de la consulta",
         "valor": f"{dur // 60} min {dur % 60:02d} s",
         "detalle": "Tiempo transcurrido entre inicio y finalización del segmento analizado.",
         "detectado": None},
        {"codigo": "QI-02", "nombre": "Participación médico/paciente",
         "valor": f"{pct_medico:.0f}% / {pct_paciente:.0f}%",
         "detalle": "Porcentaje aproximado de tiempo de habla de cada interlocutor.",
         "detectado": None},
        {"codigo": "QI-03", "nombre": "Interrupciones",
         "valor": str(interrupciones),
         "detalle": "Eventos de solapamiento detectables técnicamente en la transcripción.",
         "detectado": interrupciones == 0},
        {"codigo": "QI-04", "nombre": "Preguntas abiertas",
         "valor": str(abiertas),
         "detalle": "Preguntas que permiten al paciente desarrollar información.",
         "detectado": abiertas > 0},
        {"codigo": "QI-05", "nombre": "Confirmación de comprensión",
         "valor": "Detectada" if comprension else "No identificada",
         "detalle": "Evidencia de que el médico verifica la comprensión del paciente.",
         "detectado": comprension > 0},
        {"codigo": "QI-06", "nombre": "Claridad de instrucciones",
         "valor": "Detectada" if claridad else "No identificada",
         "detalle": "Indicaciones concretas sobre qué hacer, cómo hacerlo o cuándo buscar ayuda.",
         "detectado": claridad > 0},
        {"codigo": "QI-07", "nombre": "Próximos pasos",
         "valor": "Detectados" if pasos else "No identificados",
         "detalle": "Definición de seguimiento, control o condiciones para nueva atención.",
         "detectado": pasos > 0},
        {"codigo": "QI-08", "nombre": "Cierre",
         "valor": "Detectado" if cierre else "No identificado",
         "detalle": "Cierre explícito de la consulta y oportunidad de resolver dudas finales.",
         "detectado": cierre > 0},
    ]
    return indicadores, pct_medico, pct_paciente


# --------------------------------------------------------------------------
# 4 · Borrador de resumen estructurado (punto de extensión LLM)
# --------------------------------------------------------------------------

SECCIONES_RESUMEN = [
    ("motivo", "Motivo de consulta"),
    ("sintomas", "Síntomas y evolución mencionados"),
    ("antecedentes", "Antecedentes relevantes mencionados"),
    ("medicamentos", "Medicamentos y alergias mencionados"),
    ("evaluacion", "Información de evaluación registrada durante la interacción"),
    ("indicaciones", "Indicaciones proporcionadas"),
    ("seguimiento", "Seguimiento o próxima acción"),
]

_MARCADORES = {
    "motivo": [r"\bmotivo\b", r"que\s+lo\s+trae", r"en\s+que\s+puedo\s+ayudar", r"vengo\s+por", r"me\s+siento"],
    "sintomas": [r"\bdolor\b", r"\bfiebre\b", r"\btos\b", r"\bmalestar\b", r"\bdesde\s+hace\b", r"\bsintoma"],
    "antecedentes": [r"antecedent", r"\bcronic", r"\bcirugi", r"ya\s+le\s+han\s+diagnostic", r"padece"],
    "medicamentos": [r"\balergi", r"\bmedicament", r"\btoma\s+alg", r"\bmg\b", r"esta\s+tomando"],
    "evaluacion": [r"signos\s+de\s+alarma", r"\bpresion\b", r"\btemperatura\b", r"impresion", r"parece\s+ser"],
    "indicaciones": [r"\btome\b", r"\baplique\b", r"cada\s+\d+\s+hora", r"durante\s+\d+\s+dia", r"le\s+voy\s+a\s+indicar"],
    "seguimiento": [r"proxim", r"seguimiento", r"control\s+en", r"si\s+no\s+mejora", r"volver\s+a\s+consult"],
}


def analizar_con_llm(transcripcion: str) -> dict:
    """Punto de extensión para el motor LLM (generación del borrador de resumen).

    Implementación actual: extracción por marcadores sobre la transcripción. Es
    conservadora a propósito — cuando no hay evidencia suficiente devuelve
    «No se identificó en la transcripción», tal como exige el documento (5.2.2).
    Para conectar el motor real se reemplaza el cuerpo de esta función manteniendo
    la forma del diccionario de retorno.
    """
    turnos = parsear_transcripcion(transcripcion)
    resultado: dict[str, str] = {}
    for clave, _titulo in SECCIONES_RESUMEN:
        frases = []
        for turno in turnos:
            texto_n = normalizar(turno.texto)
            if any(re.search(p, texto_n) for p in _MARCADORES[clave]):
                frases.append(turno.texto.strip())
        if frases:
            resultado[clave] = " ".join(frases[:3])
        else:
            resultado[clave] = "No se identificó en la transcripción."
    return resultado


def generar_borrador_resumen(transcripcion: str) -> str:
    return json.dumps(analizar_con_llm(transcripcion), ensure_ascii=False, indent=2)


def cargar_resumen(resumen_json: str | None) -> list[tuple[str, str, str]]:
    """Devuelve [(clave, título, contenido)] listo para renderizar."""
    if not resumen_json:
        return []
    try:
        data = json.loads(resumen_json)
    except (json.JSONDecodeError, TypeError):
        return []
    return [(clave, titulo, data.get(clave, "")) for clave, titulo in SECCIONES_RESUMEN]


# --------------------------------------------------------------------------
# Orquestación
# --------------------------------------------------------------------------


def ejecutar_analisis(transcripcion: str, items, duracion_segundos: int | None) -> ReporteQA:
    """Ejecuta el pipeline completo posterior a la transcripción."""
    resultados = evaluar_protocolo(transcripcion, items)
    icp, aplicables, cumplidos = calcular_icp(resultados)
    indicadores, pct_medico, pct_paciente = calcular_indicadores(transcripcion, duracion_segundos)
    return ReporteQA(
        items=resultados,
        criterios_aplicables=aplicables,
        criterios_cumplidos=cumplidos,
        icp=icp,
        pct_medico=pct_medico,
        pct_paciente=pct_paciente,
        duracion_segundos=duracion_segundos or 0,
        indicadores=indicadores,
    )
