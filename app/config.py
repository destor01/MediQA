"""Configuración central de MediQA."""
import os

# Carga el archivo .env (si existe) para que las variables funcionen igual en
# Windows, macOS y Linux sin tener que exportarlas a mano.
try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # python-dotenv viene con uvicorn[standard]; si falta, se ignora
    pass


class Settings:
    APP_NAME = "MediQA"
    APP_TAGLINE = "Atención médica primaria. Acceso y calidad."

    # PostgreSQL — sobreescribir con la variable de entorno DATABASE_URL.
    #
    # Se usa 127.0.0.1 y no "localhost" de forma deliberada: en macOS y Linux
    # "localhost" puede resolverse primero por IPv6 (::1), y si la máquina tiene
    # otro PostgreSQL escuchando ahí, la aplicación se conecta al servidor
    # equivocado. El síntoma típico es `FATAL: database "mediqa" does not exist`.
    #
    # El puerto 5433 es el que publica docker-compose.yml, para no chocar con un
    # PostgreSQL nativo en el 5432.
    DATABASE_URL: str = os.getenv(
        "DATABASE_URL",
        "postgresql+psycopg2://postgres:mediqa@127.0.0.1:5433/mediqa",
    )

    SECRET_KEY: str = os.getenv("MEDIQA_SECRET_KEY", "cambia-esta-llave-en-produccion")
    SESSION_COOKIE = "mediqa_session"
    SESSION_MAX_AGE = 60 * 60 * 8  # 8 horas

    # Política de audio (documento 6.2): el audio se elimina tras el procesamiento.
    AUDIO_RETENCION_HORAS: int = int(os.getenv("MEDIQA_AUDIO_RETENCION_HORAS", "0"))

    # URL pública usada para construir el contenido del código QR de las recetas.
    BASE_URL: str = os.getenv("MEDIQA_BASE_URL", "http://localhost:8000")

    # Bot de Telegram (@MediQABot). El token se lee SOLO del entorno / .env; nunca va en el código.
    # Sin token la aplicación arranca igual, y la pestaña de Telegram avisa que falta configurarlo.
    TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    TELEGRAM_API_BASE: str = os.getenv("TELEGRAM_API_BASE", "https://api.telegram.org")
    TELEGRAM_BIENVENIDA: str = os.getenv(
        "TELEGRAM_BIENVENIDA",
        "Hola, bienvenido/a a MediQA. Escríbenos tu consulta y un miembro del equipo te responderá en breve.",
    )

    # Zona horaria de la clínica: las citas se guardan en hora local sin zona.
    ZONA_HORARIA: str = os.getenv("MEDIQA_ZONA_HORARIA", "America/Guatemala")

    # Recordatorios automáticos de citas (24 h y 1 h antes) por Telegram.
    RECORDATORIOS_ACTIVOS: bool = os.getenv("MEDIQA_RECORDATORIOS", "1") not in ("0", "false", "no")
    RECORDATORIOS_INTERVALO_S: int = int(os.getenv("MEDIQA_RECORDATORIOS_INTERVALO", "60"))

    # Google Calendar (RF-11). Cliente OAuth de tipo «Aplicación de escritorio» y un
    # refresh token obtenido con `python -m app.gcal_autorizar`. Sin estas tres
    # variables la agenda funciona igual y se ofrece la descarga .ics.
    GOOGLE_CLIENT_ID: str = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    GOOGLE_CLIENT_SECRET: str = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    GOOGLE_REFRESH_TOKEN: str = os.getenv("GOOGLE_REFRESH_TOKEN", "").strip()
    GOOGLE_CALENDAR_ID: str = os.getenv("GOOGLE_CALENDAR_ID", "primary").strip() or "primary"
    # Envía la invitación por correo a paciente y médico (all | none).
    GOOGLE_ENVIAR_INVITACIONES: str = os.getenv("GOOGLE_ENVIAR_INVITACIONES", "all")

    # Videoconferencia: la sala integrada usa WebRTC punto a punto (sin cuentas ni
    # llaves). Si Google Calendar está configurado, el evento trae además un enlace
    # de Google Meet que se ofrece como alternativa.
    STUN_SERVERS: list[str] = [
        s.strip() for s in os.getenv(
            "MEDIQA_STUN", "stun:stun.l.google.com:19302,stun:stun1.l.google.com:19302"
        ).split(",") if s.strip()
    ]
    # Servidor TURN (opcional): retransmite el audio/video cuando las dos redes no
    # permiten conexión directa (NAT estricto, redes universitarias o corporativas).
    # MEDIQA_TURN_URLS acepta varias URLs separadas por coma, p. ej.
    #   turn:global.relay.metered.ca:80,turn:global.relay.metered.ca:443?transport=tcp
    TURN_URLS: list[str] = [
        s.strip() for s in os.getenv("MEDIQA_TURN_URLS", "").split(",") if s.strip()
    ]
    TURN_USER: str = os.getenv("MEDIQA_TURN_USER", "").strip()
    TURN_PASS: str = os.getenv("MEDIQA_TURN_PASS", "").strip()

    # Transcripción real del audio de la videollamada con AssemblyAI (Speech-to-Text).
    # Sin clave se mantiene la transcripción simulada.
    ASSEMBLYAI_API_KEY: str = os.getenv("ASSEMBLYAI_API_KEY", "").strip()
    ASSEMBLYAI_IDIOMA: str = os.getenv("ASSEMBLYAI_IDIOMA", "es").strip() or "es"
    # Transcripción en vivo (Universal-Streaming v3): el navegador del médico abre la
    # conexión con un token temporal que genera el servidor.
    ASSEMBLYAI_STREAMING_URL: str = os.getenv("ASSEMBLYAI_STREAMING_URL", "wss://streaming.assemblyai.com/v3/ws")
    ASSEMBLYAI_TOKEN_URL: str = os.getenv("ASSEMBLYAI_TOKEN_URL", "https://token.assemblyai.com/v1/token")
    ASSEMBLYAI_STREAMING_MODELO: str = os.getenv("ASSEMBLYAI_STREAMING_MODELO", "universal-3-6-pro")
    # Carpeta temporal del audio; se borra en cuanto termina la transcripción (6.2).
    AUDIO_DIR: str = os.getenv("MEDIQA_AUDIO_DIR", "data/audio")

    # Agenda libre (demostraciones): el paciente puede reservar a cualquier hora y
    # cualquier día, sin depender de la disponibilidad del médico. MEDIQA_AGENDA_LIBRE=0
    # vuelve al comportamiento normal (solo franjas dentro de la disponibilidad).
    AGENDA_LIBRE: bool = os.getenv("MEDIQA_AGENDA_LIBRE", "1").lower() not in ("0", "false", "no")

    @property
    def ICE_SERVERS(self) -> list[dict]:
        servidores: list[dict] = [{"urls": u} for u in self.STUN_SERVERS]
        if self.TURN_URLS:
            servidores.append({"urls": self.TURN_URLS, "username": self.TURN_USER,
                               "credential": self.TURN_PASS})
        return servidores

    # Canal conversacional del bot (motor Claude). Sin llave, los mensajes libres
    # quedan en la bandeja del administrador como hasta ahora.
    ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "").strip()
    ANTHROPIC_MODEL: str = os.getenv("ANTHROPIC_MODEL", "claude-haiku-5-5")


settings = Settings()
