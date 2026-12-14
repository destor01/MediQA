# MediQA

Prototipo funcional de plataforma de telemedicina para atención médica primaria con
aseguramiento de la calidad asistido por inteligencia artificial.

Seminario Profesional 2 · Universidad Galileo · Derek Tórtola · Edgar Cordón

---

## Qué es esto

No son mockups: es la aplicación corriendo. FastAPI + Jinja2 sobre PostgreSQL, con los tres
roles del documento (paciente, médico, administrador), el flujo completo de teleconsulta y el
motor de QA ejecutándose de verdad sobre transcripciones.

El diferenciador del proyecto está implementado end-to-end:

```
Teleconsulta → Audio → Speech-to-Text → Transcripción
             → Motor de reglas + análisis → Reporte QA → Revisión médica
```

---

## Arranque rápido en Windows (PowerShell)

```powershell
git clone <url-del-repo> mediqa
cd mediqa
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env          # y completar las claves (ASSEMBLYAI_API_KEY, etc.)
docker compose up -d            # PostgreSQL en el puerto 5433 (Docker Desktop abierto)
python -m app.seed              # primera vez: crea las tablas y los datos de demostración
python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Para probar la videollamada entre dos computadoras: `.\iniciar-tunel.ps1` (o doble clic en
`Iniciar MediQA con tunel.bat`), que abre un túnel https de Cloudflare.

Usuarios de demostración: `admin@mediqa.gt` / `admin123` · `aramirez@mediqa.gt` / `medico123` ·
`andrea@correo.gt` / `paciente123`.

## Contenido del repositorio

- `app/` — aplicación (FastAPI): modelos, rutas por rol, motor de QA, transcripción con
  AssemblyAI, bot de Telegram, plantillas y archivos estáticos.
- `docs/` — documento de propuesta, presentación y matriz comparativa del proyecto.
- `docker-compose.yml`, `Dockerfile` — base de datos (y app opcional) en contenedores.
- `.env.example` — variables de configuración; copiar a `.env` (que **no** se sube a GitHub).

---

## Arranque rápido

Requisitos: **Python 3.11 o superior** y PostgreSQL 14+ (o Docker).

> **macOS:** no uses el `python3` del sistema. Las Command Line Tools traen Python 3.9 y el
> proyecto no arranca con esa versión (ver *Problemas frecuentes* al final). Verifica con
> `python3 --version` antes de crear el entorno virtual.

**1 · Entorno y dependencias**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

**2 · Base de datos**

Con Docker:

```bash
docker compose up -d
```

El contenedor publica el puerto **5433**, no el 5432, para no chocar con un PostgreSQL
nativo que ya tengas en la máquina.

O contra un PostgreSQL propio, exportando la conexión:

```bash
export DATABASE_URL="postgresql+psycopg2://usuario:clave@127.0.0.1:5432/mediqa"
```

Usa `127.0.0.1` y no `localhost`: en macOS `localhost` suele resolverse primero por IPv6
(`::1`), y si hay más de un PostgreSQL en la máquina puedes terminar conectado al equivocado.

**3 · Esquema y datos de demostración**

```bash
python -m app.seed
```

**4 · Levantar**

```bash
./iniciar.sh
```

Si el sistema responde *permission denied* (el bit de ejecución se pierde al copiar el
archivo entre máquinas), usa cualquiera de estas dos:

```bash
bash iniciar.sh
```

```bash
chmod +x iniciar.sh
```

Abrir <http://localhost:8000>

**Alternativa: todo en Docker** (base + aplicación):

```bash
docker compose --profile app up -d --build
```

```bash
docker compose --profile app run --rm app python -m app.seed
```

Los comandos van en bloques separados a propósito: zsh (el shell por defecto de macOS) no
interpreta `#` como comentario en modo interactivo, así que pegar una línea con un comentario
al final la pasa como argumento.

### Credenciales de demostración

| Rol | Correo | Contraseña |
|---|---|---|
| Paciente | `mariana@correo.gt` | `paciente123` |
| Médico | `aramirez@mediqa.gt` | `medico123` |
| Administrador | `admin@mediqa.gt` | `admin123` |

En la pantalla de login hay botones que rellenan estos datos con un clic.

---

## Recorrido sugerido para la defensa

El guion que mejor muestra el proyecto, en unos 5 minutos:

1. **Paciente** → *Agendar consulta*. Elegir tipo TC-01, médico y franja. Las franjas salen de la
   disponibilidad real del médico y las ocupadas aparecen tachadas (RF-05, 06, 07, 08).
2. **Paciente** → en la cita creada, otorgar el **consentimiento**. Señalar que la consulta se
   realiza igual sin él, pero entonces no hay captura de audio ni análisis (RF-26, §6.1).
3. **Médico** → *Mi agenda* → abrir esa consulta. Mostrar el registro clínico con autoguardado,
   el **checklist en vivo** del protocolo a la derecha y la emisión de receta con QR.
4. **Médico** → botón *Simular Speech-to-Text (demo)* y luego **Finalizar consulta**. Aquí se
   dispara el pipeline completo.
5. **Reporte de QA** → es la pantalla clave. ICP, criterios con su evidencia textual citada,
   el criterio crítico destacado aparte del porcentaje, los indicadores QI-01…QI-08 y el
   borrador de resumen pendiente de aprobación.
6. **Aprobar el borrador** → volver al **paciente** y mostrar que el resumen ya aparece en su
   historial. Antes de aprobar no estaba.
7. **Administrador** → *Protocolos de QA* → abrir un criterio y cambiar sus patrones. Mostrar
   que el motor es parametrizable sin tocar código, y el versionado de protocolos.
8. **Escanear el QR** de una receta con el teléfono → página pública de verificación.

Para mostrar la Fase 4 y la videollamada (Avance 1 y 2):

- **Videollamada real:** abrir la sala del médico en un navegador y la del paciente en otro
  (o en una ventana privada). Al pulsar *Iniciar consulta* se conectan cámara y micrófono
  punto a punto, con el registro clínico y el checklist al lado.
- **Telegram:** en el portal del paciente → *Inicio* → *Vincular Telegram*. Desde ese momento
  reservar, cancelar, iniciar la consulta, emitir receta y aprobar el resumen generan avisos en
  el chat, y el bot responde `/citas`, `/recetas` (con el QR), `/historial` y `/resumen`.
- **Recordatorios:** *Administración → Notificaciones → Revisar recordatorios ahora*.
- **Calendario:** en la cita, *Agregar a mi calendario* descarga el `.ics`; con Google
  configurado la invitación con Meet llega sola al correo.

La consulta ya cargada de Mariana Alvarado da **ICP 85.71 %** con dos criterios no
identificados: *EC-08 alergias* (crítico) y *EC-13 comprensión confirmada*. Es exactamente el
escenario del ejemplo de reporte de la sección 5.11 del documento.

---

## Estructura

```
app/
├── main.py              Aplicación, autenticación, verificación pública de recetas y QR
├── config.py            Configuración (DATABASE_URL, retención de audio, llave de sesión)
├── db.py                Motor y sesión SQLAlchemy
├── models.py            Modelo de datos completo — implementa el diagrama ER
├── agenda.py            Generación de franjas a partir de la disponibilidad
├── security.py          Hash de contraseñas, cookie de sesión firmada, auditoría
├── deps.py              Dependencias de control de acceso por rol
├── qa_engine.py         ★ Motor de QA: reglas, ICP, indicadores QI, borrador de resumen
├── citas.py             Alta y cancelación de citas: calendario, sala y avisos en un solo lugar
├── gcal.py              Google Calendar (evento + Meet de respaldo) y archivo .ics
├── gcal_autorizar.py    Obtiene el refresh token de Google (se ejecuta una vez)
├── notificaciones.py    Avisos al paciente y recordatorios automáticos 24 h / 1 h
├── telegram_bot.py      Sondeo del bot, envío de mensajes e imágenes
├── bot_comandos.py      Roles del bot: vinculación, /citas, /recetas, /historial, /resumen, LLM, /agenda (médico)
├── preconsulta.py       Cuestionario previo por tipo de consulta y análisis asistido (Claude / reglas)
├── protocolos_seed.py   Checklists G, EC, SG, RR, RT transcritos del documento
├── seed.py              Carga de datos de demostración
├── templating.py        Jinja2 y filtros de formato en español
├── routers/
│   ├── paciente.py      Agenda, consentimiento, sala, historial, recetas
│   ├── medico.py        Agenda, sala de consulta, receta, revisión, reportes
│   ├── admin.py         Tipos de consulta, protocolos, usuarios, auditoría, notificaciones
│   ├── telegram_admin.py Bandeja de conversaciones del bot
│   └── sala_ws.py       Señalización WebRTC de la videollamada (WebSocket)
├── templates/           23 plantillas Jinja2
└── static/
    ├── css/mediqa.css   Design system completo
    ├── js/app.js        Interacciones (sin dependencias externas)
    └── js/videollamada.js  Videollamada WebRTC punto a punto
```

---

## Design system

Los tokens salen del logotipo. Están todos en `:root` dentro de `static/css/mediqa.css`, así que
cambiar la identidad visual es cambiar seis variables.

| Token | Valor | Uso |
|---|---|---|
| `--navy-800` | `#0d1b3e` | Texto principal, barra lateral |
| `--blue-600` | `#1560e0` | Acción primaria, participación del médico |
| `--cyan-500` | `#17bedc` | Acento, participación del paciente |
| `--violet-600` | `#7b37e0` | Todo lo relacionado con IA |

Convenciones que conviene sostener al seguir construyendo:

- **El violeta es de la IA.** Cualquier salida generada automáticamente lleva el bloque
  `.ia-note` violeta. El usuario nunca debe confundir un borrador con información validada.
- **Lo crítico no se promedia.** Un criterio crítico sin evidencia se muestra en su propio
  bloque rojo, separado del ICP, tal como exige §5.4.
- **Redacción de la ausencia.** Nunca «el médico no hizo X», siempre «no se identificó evidencia
  de X en la transcripción» (regla 4.3).
- Tipografía: Inter con fallback al stack del sistema. Escala 11 / 12.5 / 13.5 / 15 / 18 / 24 px.
- Radios 6 / 10 / 14 / 20 px. Tres niveles de sombra. Sin sombras de colores.
- Responsive con barra lateral colapsable bajo 860 px. Reportes y recetas tienen hoja de impresión.

---

## El motor de QA

`qa_engine.py` es el corazón del proyecto. Cuatro etapas:

**1 · Speech-to-Text** — `transcribir_audio(audio_ref, transcripcion)`. Hoy devuelve la
transcripción almacenada. Para integrar Whisper o faster-whisper se reemplaza el cuerpo de esa
única función: el contrato (referencia de audio → texto diarizado) no cambia.

**2 · Motor de reglas parametrizable** — `evaluar_protocolo()`. Determinista y trazable. Cada
criterio del protocolo tiene un campo `patrones` con las expresiones que el motor busca en los
turnos del médico, separadas por `|`. No depende de la respuesta libre de un modelo.

Los criterios «según aplique» tienen además `patron_aplica`: la condición que los vuelve
exigibles. Ejemplo real del prototipo — *EC-08 verificar alergias* sólo entra al denominador del
ICP si en la consulta hubo tratamiento farmacológico (`mg|miligramo|tome|receta`). Por eso en la
consulta de demostración cuenta como criterio crítico incumplido y no como «no aplicable».

**3 · Indicadores de interacción** — `calcular_indicadores()` produce QI-01 a QI-08: duración,
proporción de habla por interlocutor, interrupciones, preguntas abiertas, confirmación de
comprensión, claridad de instrucciones, próximos pasos y cierre.

**4 · Borrador de resumen** — `analizar_con_llm(transcripcion)`. Extracción por marcadores sobre
las siete secciones de §5.12. Es deliberadamente conservador: sin evidencia suficiente escribe
«No se identificó en la transcripción». Aquí se conecta el motor LLM manteniendo la forma del
diccionario de retorno.

**ICP** = criterios cumplidos ÷ criterios aplicables × 100. Nunca compensa un criterio crítico.

### Prevalencia de la marca del médico

Si el médico marca un criterio a mano durante la consulta, esa marca queda como
`ajustado_por_medico` y el motor **no la sobrescribe** al ejecutarse al finalizar. La evidencia
detectada se conserva como apoyo. El ICP se recalcula considerando las marcas manuales.

---

## Garantías implementadas

Estas son las que conviene poder señalar en la defensa, porque están en el código y no sólo en
el documento:

- **Sin consentimiento no hay análisis.** `finalizar()` verifica `permite_analisis` antes de
  ejecutar el pipeline; si falta, registra `analisis_omitido` en auditoría y redirige a un cierre
  sin reporte. El paciente puede revocar el consentimiento en cualquier momento.
- **El audio se elimina tras procesarse.** Al terminar el análisis se limpia `audio_ref` y se
  sella `audio_eliminado_en` (§6.2).
- **Nada generado por IA llega al historial sin aprobación.** El paciente sólo ve
  `resumen_aprobado`, que se llena cuando el médico aprueba. Los estados son *pendiente*,
  *aprobado*, *modificado* y *rechazado*; si el médico edita el texto antes de aprobar, queda
  registrado como *modificado*.
- **Mínimo privilegio.** Un acceso fuera de rol devuelve 404, no 403, para no revelar la
  existencia del recurso. Un paciente no puede leer citas ajenas ni por ID directo.
- **Doble reserva imposible.** Restricción única `(medico_id, fecha_hora)` en base de datos más
  verificación previa en la aplicación (RF-07).
- **Auditoría.** Consentimientos otorgados y revocados, accesos a historiales, ejecuciones del
  análisis, ajustes de criterios, aprobaciones de resumen, emisión de recetas, verificaciones de
  QR y eliminación de audio.
- **El QR no expone información clínica.** La página pública confirma existencia, vigencia,
  profesional y colegiado. Nada del paciente.
- **Protocolos versionados.** Crear una versión nueva desactiva la anterior, pero los análisis ya
  emitidos siguen apuntando a la versión con la que fueron evaluados.

---

## Cobertura de requerimientos

| Requerimiento | Dónde se ve |
|---|---|
| RF-01, 02 | `/registro`, `/entrar` |
| RF-03, 04 | `deps.py` · `/admin/usuarios` |
| RF-05 | Médico › Disponibilidad |
| RF-06, 07, 08, 09 | Paciente › Agendar · Mis citas |
| RF-10 | Médico › Mi agenda |
| RF-11 | `gcal.py` — evento en Google Calendar con invitación y Meet; `.ics` siempre disponible |
| RF-12, 13 | Videollamada WebRTC integrada en las salas de paciente y médico (`sala_ws.py`) |
| Notificaciones | `notificaciones.py` · Admin › Notificaciones · bot de Telegram |
| RF-14 a RF-19 | Registro clínico en la sala del médico |
| RF-20 a RF-23 | Receta digital · `/receta/{codigo}` |
| RF-24, 25 | Historial del paciente · Médico › Pacientes |
| RF-26 | Pantalla de consentimiento |
| RF-27, 28, 29 | `qa_engine.transcribir_audio` · `parsear_transcripcion` |
| RF-30, 31, 32 | Admin › Tipos de consulta · Protocolos de QA |
| RF-33, 34 | Reporte de QA con evidencia y ajuste manual |
| RF-35, 36 | ICP y bloque independiente de criterios críticos |
| RF-37, 38, 39 | Indicadores QI-01 a QI-08 |
| RF-40 | Reporte de QA |
| RF-41 | Borrador de resumen con flujo de aprobación |

---

## Notificaciones y bot de Telegram

El bot cumple los tres roles definidos en la propuesta:

1. **Notificaciones y recordatorios.** Cada aviso pasa por `notificaciones.notificar()`, que lo
   registra en la tabla `notificacion` y lo envía al chat vinculado. Eventos: cita confirmada,
   cita cancelada, médico en sala, receta emitida y resumen aprobado. Un hilo de segundo plano
   envía recordatorios 24 h y 1 h antes de cada cita (sin duplicar). Si el paciente no vinculó
   Telegram la notificación queda como *sin canal* en *Administración → Notificaciones*.
2. **Consulta de historial y recetas.** `/citas`, `/recetas` (envía el QR como imagen),
   `/historial` y `/resumen [n]`. Solo se muestra el resumen **aprobado por el médico**.
3. **Canal conversacional con Claude.** Con `ANTHROPIC_API_KEY`, los mensajes libres se
   responden con el contexto del propio paciente (citas, recetas, último resumen aprobado). El
   prompt prohíbe diagnósticos y orientación médica general: ante síntomas sugiere agendar y
   ante una urgencia indica acudir a emergencias. Sin la llave, el mensaje queda en la bandeja
   del administrador para respuesta humana.

**Vinculación:** el portal del paciente genera un enlace `t.me/<bot>?start=<token>`; el token
va firmado con `MEDIQA_SECRET_KEY`, así que nadie puede vincular la cuenta de otro paciente.

## Pre-consulta: cuestionario previo y análisis asistido

Al reservar, el paciente pasa a un cuestionario de 2–3 minutos (`preconsulta.py`): preguntas
comunes (síntoma principal, tiempo de evolución, intensidad 0–10, síntomas asociados,
medicamentos, alergias, condiciones crónicas) más preguntas propias del tipo de consulta
(TC-02 adherencia, TC-03 examen a revisar, TC-04 tratamiento a renovar). Puede modificarlo hasta
que empiece la consulta.

- **Signos de alarma:** si el paciente marca alguno (dificultad para respirar, dolor de pecho,
  desmayo…), la pantalla le indica de inmediato acudir a emergencias, sin esperar a la cita, y el
  aviso al médico llega marcado con 🚨.
- **Análisis para el médico:** en segundo plano se genera un resumen del caso, alertas, preguntas
  sugeridas, datos faltantes y aptitud para teleconsulta. Con `ANTHROPIC_API_KEY` lo hace Claude
  e incluye **hipótesis a valorar** (rotuladas «no diagnóstico»); sin la llave, un resumen por
  reglas. Aparece en la columna derecha de la sala del médico y en su agenda como insignia.
- **Telegram del médico:** en *Mi agenda → Avisos en Telegram* el médico vincula su chat; recibe el
  análisis en cuanto el paciente responde y puede pedir `/agenda`.
- El análisis es orientativo, va con el bloque violeta de IA y no se guarda en el historial.

## Google Calendar

Opcional. Sin configurarlo la agenda funciona igual y cada cita ofrece su archivo `.ics`.

1. Google Cloud Console → crear proyecto → habilitar **Google Calendar API**.
2. Pantalla de consentimiento OAuth (tipo *Externo*) y agregar la cuenta de la clínica como
   usuario de prueba.
3. Credenciales → **ID de cliente OAuth → Aplicación de escritorio**. Copiar el ID y el
   secreto a `GOOGLE_CLIENT_ID` y `GOOGLE_CLIENT_SECRET` en `.env`.
4. Ejecutar una vez y pegar en `.env` la línea que imprime:

```bash
python -m app.gcal_autorizar
```

Al reservar se crea el evento con paciente y médico invitados y una sala de Google Meet; al
cancelar se elimina y Google avisa. *Administración → Notificaciones → Probar conexión* verifica
las credenciales. Si Google falla, la reserva no se bloquea: el error queda en auditoría.

## Videollamada

La sala es **WebRTC punto a punto** dentro de la propia pantalla clínica: el servidor solo
intercambia la negociación por WebSocket (`/ws/sala/{cita}`) y el audio y video viajan directo
entre navegadores. No necesita cuentas ni llaves, funciona en localhost y Docker Compose, y deja
el audio disponible en el navegador (`window.MediQAStream`) para la captura de la Fase 6.

- Cámara y micrófono exigen **https o localhost**. Para probar desde otro dispositivo de la red
  hay que servir la app por https (por ejemplo con un túnel).
- Sin servidor TURN, dos redes con NAT simétrico pueden no conectarse; por eso, cuando Google
  Calendar está configurado, la cita trae además un enlace de **Google Meet de respaldo**.

## Transcripción con AssemblyAI

MediQA ya no usa transcripciones de ejemplo: lo que se muestra es lo que se dijo en la llamada.
Requiere `ASSEMBLYAI_API_KEY` en el `.env` y que el paciente haya autorizado grabación y
transcripción. Todo corre en el navegador **del médico** (`static/js/grabacion.js`), con dos
pistas separadas: su micrófono (MÉDICO) y el audio que recibe del paciente (PACIENTE).

1. **En vivo:** al conectarse la videollamada, cada pista se envía a AssemblyAI
   Universal-Streaming v3 (`universal-3-6-pro`, español, PCM 16 kHz) con un token temporal que
   genera el servidor (`/medico/consulta/{id}/stt-token`; la clave nunca llega al navegador).
   Las frases aparecen en el panel *Transcripción en vivo* y cada frase terminada se guarda
   (`data/transcripciones/`).
2. **Al finalizar:** se cierra el streaming, la transcripción se arma ordenando las frases por
   tiempo y pasa al motor de reglas. La pantalla de transcripción la muestra con la etiqueta
   *Audio real · AssemblyAI*.
3. **Respaldo:** también se graba el audio. Si el modo en vivo no produjo nada, se sube y se
   transcribe por lotes (`/v2/transcript`) mientras la pantalla muestra "Transcribiendo…".
   El audio y los archivos temporales se borran al terminar (6.2).

Sin clave, sin consentimiento o si la llamada no se conectó, la consulta queda sin
transcripción y el checklist se evalúa sin evidencia. El audio sale a un tercero
(AssemblyAI): mencionarlo en la sección de privacidad del documento.

## Gráfica de control del ICP

*Administración › Gráfica de control* (`/admin/control-qa`, `app/control_qa.py`) muestra una
gráfica **I-MR** (valores individuales y rango móvil) del ICP de cada consulta en orden
cronológico, con filtros por médico y tipo de consulta.

- Límites: LC = media, LCS/LCI = LC ± 2.66 · MR̄ (±3σ), LCS del MR = 3.267 · MR̄. Se fijan con
  las primeras 20 consultas (período base) y el resto se vigila contra ellos.
- Reglas de señal: R1 fuera de límites, R2 8 seguidos del mismo lado, R3 6 en tendencia,
  R4 2 de 3 más allá de 2σ y MR (salto brusco). Las consultas con señal se listan en una tabla.
- El dibujo es SVG generado en el servidor: no usa librerías externas ni Internet.

### Consultas simuladas para la demo

```bash
python -m app.inyectar_qa            # agrega 60 consultas (borra antes una inyección previa)
python -m app.inyectar_qa --limpiar  # las quita
```

Usa los médicos, tipos y protocolos del seed y crea 8 pacientes `@sim.mediqa.gt`. El ICP no se
inventa: se quitan intervenciones del médico de las transcripciones demo y el resultado pasa por
el mismo motor de reglas. El escenario trae proceso normal, una consulta apresurada (R1), una
racha bajo el promedio (R2), una tendencia a la baja (R3) y una consulta que omite signos de
alarma (R1), intercaladas con consultas normales.

## Limitaciones conocidas

- **Criterios «según aplique» sin `patron_aplica`** sólo entran al denominador del ICP cuando
  hay evidencia de ellos, así que nunca restan. Si un criterio debe poder contar como «no
  identificado», hay que definirle su condición de aplicabilidad en *Protocolos de QA*.
- **QI-02 (participación)** se estima por número de palabras (~2.6 por segundo), no por tiempo
  medido. Se vuelve exacto cuando Whisper entregue marcas de tiempo.
- Si el médico finaliza sin haber pulsado *Iniciar consulta*, se asume una duración nominal de
  **12 minutos** para QI-01.
- La evidencia de cada criterio se busca **sólo en los turnos del médico**; las condiciones de
  aplicabilidad, en toda la conversación.

## Lo que falta para el prototipo final

Ordenado por dependencia con el cronograma:

1. **Captura de audio** en la sala (MediaRecorder sobre `window.MediQAStream`) y almacenamiento
   cifrado temporal (MinIO/S3). Semana 10.
2. **Speech-to-Text real** (Whisper / faster-whisper) — sustituir `transcribir_audio()` y quitar
   la ruta `transcripcion-demo`. Semana 10.
3. **Motor LLM** para el resumen — sustituir `analizar_con_llm()` (puede reutilizar la llamada
   a Claude de `bot_comandos.py`). Semana 11.
4. **Keycloak / OIDC** — el campo `keycloak_id` ya existe en `usuario`, `paciente` y `medico`
   para migrar sin cambiar el modelo.
5. **Redis** si el análisis se vuelve asíncrono; hoy corre en línea al finalizar la consulta, lo
   cual es aceptable para el prototipo.

### Sobre HTMX

El proyecto está construido para HTMX: los endpoints que devuelven fragmentos ya existen (por
ejemplo `GET /paciente/agendar/franjas` devuelve `_franjas.html`). Las interacciones actuales se
resuelven con `fetch` en `static/js/app.js` para no depender de un CDN. Para migrar basta con
agregar el script de HTMX en `base.html` y poner `hx-get` / `hx-target` en los elementos.

---

## Problemas frecuentes

**`MappedAnnotationError: Could not resolve ... "Mapped[datetime | None]"`**

El entorno virtual se creó con Python 3.9. El modelo de datos usa anotaciones `X | None`
(PEP 604) que SQLAlchemy evalúa en tiempo de ejecución, y eso requiere 3.10 o superior.
En macOS ocurre porque `python3` apunta al Python de las Command Line Tools.

```bash
brew install python@3.12
rm -rf .venv
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

`app/__init__.py` verifica la versión al importar y muestra estas mismas instrucciones.

**`no such service: #`**

zsh pasó un comentario como argumento a `docker compose`. Ejecuta el comando solo, sin
comentario en la misma línea:

```bash
docker compose up -d
```

**`FATAL: database "mediqa" does not exist`**

Hay un PostgreSQL respondiendo, pero no es el del proyecto. Ocurre cuando la máquina ya
tenía otro PostgreSQL escuchando en el 5432 — típicamente instalado con Homebrew o dejado
por otro proyecto — y `localhost` se resolvió a ese en lugar de al contenedor.

Por eso el `docker-compose.yml` publica el **5433** y la configuración usa `127.0.0.1`.
Si ya habías levantado el contenedor con la configuración anterior:

```bash
docker compose down
docker compose up -d
python -m app.seed
```

Para ver qué hay escuchando en cada puerto:

```bash
lsof -nP -iTCP:5432 -sTCP:LISTEN
lsof -nP -iTCP:5433 -sTCP:LISTEN
```

**`connection refused` al correr `python -m app.seed`**

PostgreSQL no está levantado. El `seed` ahora espera hasta 30 segundos a que la base
responda, así que esto sólo aparece si el contenedor no arrancó:

```bash
docker compose ps
docker compose logs db
```

---

## Notas de desarrollo

- `DATABASE_URL` controla la conexión. Por defecto
  `postgresql+psycopg2://postgres:mediqa@127.0.0.1:5433/mediqa`.
- Todas las variables opcionales (Telegram, Google, Claude, recordatorios, STUN) están
  documentadas en `.env.example`.
- `python -m app.seed` **borra y recrea** el esquema. Útil para volver a un estado limpio antes
  de una demostración.
- `MEDIQA_BASE_URL` define la URL que se codifica en los QR. Para probar el escaneo desde el
  teléfono hay que poner la IP de la máquina en la red local.
- La documentación automática de la API está en `/api/docs`.
