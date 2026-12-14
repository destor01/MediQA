"""Speech-to-Text real con AssemblyAI (etapa 1 del pipeline de QA, documento 5.1).

Dos modos:
  * En vivo (principal): el navegador del médico envía el audio de las dos pistas a
    Universal-Streaming v3 durante la llamada y manda aquí cada frase terminada.
    La transcripción se va armando mientras se habla.
  * Por lotes (respaldo): si la conexión en vivo no produjo nada, se suben las
    pistas grabadas al finalizar y se transcriben con la API /v2/transcript.

El navegador del médico graba dos pistas de audio por separado durante la
videollamada: su micrófono (MÉDICO) y el audio que recibe del paciente (PACIENTE).
Cada pista se transcribe aparte, así que no hace falta diarización: el hablante lo
da la pista. Luego se ordenan las frases por tiempo y se arma la transcripción en
el formato que usa el motor de reglas:

    MÉDICO: …
    PACIENTE: …

API REST (sin SDK, solo biblioteca estándar):
    POST /v2/upload            bytes del archivo        → upload_url
    POST /v2/transcript        {audio_url, language_code, …} → id
    GET  /v2/transcript/{id}   hasta status = completed | error
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .config import settings

log = logging.getLogger("mediqa.assemblyai")

API = "https://api.assemblyai.com/v2"
ESPERA_MAX_S = 600
INTERVALO_S = 3

ETIQUETA = {"medico": "MÉDICO", "paciente": "PACIENTE"}


class ErrorTranscripcion(Exception):
    pass


@dataclass
class Pista:
    rol: str            # medico | paciente
    archivo: Path
    offset_ms: int = 0  # inicio de la pista respecto del inicio de la grabación


def configurado() -> bool:
    return bool(settings.ASSEMBLYAI_API_KEY)


def _peticion(metodo: str, url: str, datos: bytes | None = None,
              tipo: str = "application/json", timeout: int = 120) -> dict:
    req = urllib.request.Request(url, data=datos, method=metodo, headers={
        "authorization": settings.ASSEMBLYAI_API_KEY,
        "content-type": tipo,
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detalle = e.read().decode("utf-8", "replace")[:300]
        raise ErrorTranscripcion(f"AssemblyAI respondió {e.code}: {detalle}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ErrorTranscripcion(f"No se pudo conectar con AssemblyAI: {e}") from e


def _transcribir_archivo(archivo: Path) -> list[dict]:
    """Devuelve [{start, end, text}] (milisegundos) de un archivo de audio."""
    subida = _peticion("POST", f"{API}/upload", archivo.read_bytes(),
                       tipo="application/octet-stream", timeout=300)
    pedido = _peticion("POST", f"{API}/transcript", json.dumps({
        "audio_url": subida["upload_url"],
        "language_code": settings.ASSEMBLYAI_IDIOMA,
        "punctuate": True,
        "format_text": True,
        # Solo para que la respuesta venga segmentada en frases (utterances);
        # el hablante real lo da la pista.
        "speaker_labels": True,
    }).encode("utf-8"))
    limite = time.monotonic() + ESPERA_MAX_S
    while True:
        r = _peticion("GET", f"{API}/transcript/{pedido['id']}")
        if r.get("status") == "completed":
            break
        if r.get("status") == "error":
            raise ErrorTranscripcion(f"AssemblyAI no pudo transcribir: {r.get('error')}")
        if time.monotonic() > limite:
            raise ErrorTranscripcion("AssemblyAI tardó demasiado en transcribir.")
        time.sleep(INTERVALO_S)

    frases = [{"start": u["start"], "end": u["end"], "text": u["text"].strip()}
              for u in (r.get("utterances") or []) if u.get("text", "").strip()]
    if not frases and (r.get("text") or "").strip():
        frases = [{"start": 0, "end": 0, "text": r["text"].strip()}]
    return frases


def transcribir_pistas(pistas: list[Pista]) -> str:
    """Transcribe las pistas y las intercala por tiempo. Lanza ErrorTranscripcion."""
    if not configurado():
        raise ErrorTranscripcion("Falta ASSEMBLYAI_API_KEY en el .env.")
    linea_tiempo: list[tuple[int, str, str]] = []
    for p in pistas:
        if not p.archivo.exists() or p.archivo.stat().st_size < 2000:
            continue  # pista vacía o de unos milisegundos
        for f in _transcribir_archivo(p.archivo):
            linea_tiempo.append((p.offset_ms + f["start"], p.rol, f["text"]))
        log.info("Pista %s transcrita (%s)", p.rol, p.archivo.name)
    if not linea_tiempo:
        raise ErrorTranscripcion("El audio grabado no contiene voz reconocible.")

    linea_tiempo.sort(key=lambda x: x[0])
    turnos: list[list[str]] = []  # [rol, texto] — se juntan frases seguidas del mismo hablante
    for _, rol, texto in linea_tiempo:
        if turnos and turnos[-1][0] == rol:
            turnos[-1][1] += " " + texto
        else:
            turnos.append([rol, texto])
    return "\n".join(f"{ETIQUETA.get(rol, 'OTRO')}: {texto}" for rol, texto in turnos)


# --------------------------------------------------------------------------
# Transcripción en vivo (Universal-Streaming v3)
# --------------------------------------------------------------------------

import threading as _threading

_candado = _threading.Lock()


def token_streaming() -> str:
    """Token temporal (10 min para conectarse) que usa el navegador; la clave no sale del servidor."""
    r = _peticion("POST", settings.ASSEMBLYAI_TOKEN_URL, json.dumps({
        "product": "streaming",
        "expires_in_seconds": 600,
        "max_session_duration_seconds": 10800,
    }).encode("utf-8"), timeout=20)
    if not r.get("token"):
        raise ErrorTranscripcion("AssemblyAI no devolvió un token de streaming.")
    return r["token"]


def url_streaming() -> str:
    """URL del WebSocket con los parámetros de audio y de idioma (el token lo agrega el navegador)."""
    from urllib.parse import urlencode

    return settings.ASSEMBLYAI_STREAMING_URL + "?" + urlencode({
        "speech_model": settings.ASSEMBLYAI_STREAMING_MODELO,
        "language_codes": settings.ASSEMBLYAI_IDIOMA,
        "encoding": "pcm_s16le",
        "sample_rate": 16000,
    })


def _archivo_vivo(consulta_id: int) -> Path:
    return Path(settings.AUDIO_DIR).parent / "transcripciones" / f"consulta-{consulta_id}.json"


def _leer_vivo(consulta_id: int) -> list[dict]:
    f = _archivo_vivo(consulta_id)
    if not f.exists():
        return []
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return []


def guardar_turno(consulta_id: int, rol: str, sesion: str, orden: int, t: int, texto: str) -> None:
    """Agrega (o reemplaza, si llega la versión con formato) una frase final."""
    with _candado:
        turnos = [x for x in _leer_vivo(consulta_id)
                  if not (x["rol"] == rol and x["sesion"] == sesion and x["orden"] == orden)]
        turnos.append({"rol": rol, "sesion": sesion, "orden": orden, "t": t, "texto": texto})
        f = _archivo_vivo(consulta_id)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(turnos, ensure_ascii=False), encoding="utf-8")


def transcripcion_en_vivo(consulta_id: int) -> str:
    """Las frases ordenadas por tiempo, juntando las seguidas del mismo hablante."""
    with _candado:
        frases = sorted(_leer_vivo(consulta_id), key=lambda x: (x["t"], x["orden"]))
    turnos: list[list[str]] = []
    for x in frases:
        if turnos and turnos[-1][0] == x["rol"]:
            turnos[-1][1] += " " + x["texto"]
        else:
            turnos.append([x["rol"], x["texto"]])
    return "\n".join(f"{ETIQUETA.get(rol, 'OTRO')}: {texto}" for rol, texto in turnos)


def borrar_en_vivo(consulta_id: int) -> None:
    with _candado:
        _archivo_vivo(consulta_id).unlink(missing_ok=True)
