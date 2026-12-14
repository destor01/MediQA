"""Modelo de datos de MediQA — implementa el diagrama ER del documento base v4.0.

Dominios: PERSONAS · AGENDA · CONSULTA · RECETAS · IA Y CALIDAD (QA) · NOTIFICACIONES
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, time

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

# --------------------------------------------------------------------------
# PERSONAS
# --------------------------------------------------------------------------


class Usuario(Base):
    """Credencial local. En la arquitectura final este rol lo cumple Keycloak (OIDC);
    aquí se mantiene el mismo contrato: un sujeto (keycloak_id) con un rol asignado."""

    __tablename__ = "usuario"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    keycloak_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid.uuid4, unique=True)
    correo: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(Text)
    rol: Mapped[str] = mapped_column(String(20))  # paciente | medico | administrador
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    ultimo_acceso: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    paciente: Mapped["Paciente"] = relationship(back_populates="usuario", uselist=False)
    medico: Mapped["Medico"] = relationship(back_populates="usuario", uselist=False)

    @property
    def perfil(self):
        return self.paciente or self.medico

    @property
    def nombre_completo(self) -> str:
        p = self.perfil
        if p:
            return f"{p.nombres} {p.apellidos}".strip()
        return self.correo

    @property
    def iniciales(self) -> str:
        partes = self.nombre_completo.replace("Dr. ", "").replace("Dra. ", "").split()
        return "".join(p[0].upper() for p in partes[:2]) or "U"


class Paciente(Base):
    __tablename__ = "paciente"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuario.id", ondelete="SET NULL"))
    keycloak_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid.uuid4)
    nombres: Mapped[str] = mapped_column(String(120))
    apellidos: Mapped[str] = mapped_column(String(120))
    correo: Mapped[str] = mapped_column(String(160))
    telefono: Mapped[str | None] = mapped_column(String(40))
    fecha_nacimiento: Mapped[date | None] = mapped_column(Date)
    direccion: Mapped[str | None] = mapped_column(Text)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    usuario: Mapped[Usuario] = relationship(back_populates="paciente")
    citas: Mapped[list["Cita"]] = relationship(back_populates="paciente")

    @property
    def nombre_completo(self) -> str:
        return f"{self.nombres} {self.apellidos}"

    @property
    def edad(self) -> int | None:
        if not self.fecha_nacimiento:
            return None
        hoy = date.today()
        return hoy.year - self.fecha_nacimiento.year - (
            (hoy.month, hoy.day) < (self.fecha_nacimiento.month, self.fecha_nacimiento.day)
        )


class Medico(Base):
    __tablename__ = "medico"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuario.id", ondelete="SET NULL"))
    keycloak_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid.uuid4)
    nombres: Mapped[str] = mapped_column(String(120))
    apellidos: Mapped[str] = mapped_column(String(120))
    correo: Mapped[str] = mapped_column(String(160))
    telefono: Mapped[str | None] = mapped_column(String(40))
    especialidad: Mapped[str] = mapped_column(String(120))
    num_colegiado: Mapped[str] = mapped_column(String(40))
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    usuario: Mapped[Usuario] = relationship(back_populates="medico")
    disponibilidades: Mapped[list["Disponibilidad"]] = relationship(
        back_populates="medico", cascade="all, delete-orphan"
    )
    citas: Mapped[list["Cita"]] = relationship(back_populates="medico")

    @property
    def nombre_completo(self) -> str:
        return f"{self.nombres} {self.apellidos}"


# --------------------------------------------------------------------------
# AGENDA
# --------------------------------------------------------------------------

DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]


class Disponibilidad(Base):
    __tablename__ = "disponibilidad"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    medico_id: Mapped[int] = mapped_column(ForeignKey("medico.id", ondelete="CASCADE"))
    dia_semana: Mapped[int] = mapped_column(Integer)  # 0 = lunes
    hora_inicio: Mapped[time] = mapped_column(Time)
    hora_fin: Mapped[time] = mapped_column(Time)
    activo: Mapped[bool] = mapped_column(Boolean, default=True)

    medico: Mapped[Medico] = relationship(back_populates="disponibilidades")

    @property
    def dia_nombre(self) -> str:
        return DIAS[self.dia_semana]


class TipoConsulta(Base):
    """RF-30 — el administrador crea y administra los tipos de consulta."""

    __tablename__ = "tipo_consulta"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    codigo: Mapped[str] = mapped_column(String(10), unique=True)  # TC-01 …
    nombre: Mapped[str] = mapped_column(String(160))
    descripcion: Mapped[str | None] = mapped_column(Text)
    activo: Mapped[bool] = mapped_column(Boolean, default=True)

    protocolos: Mapped[list["ProtocoloQA"]] = relationship(back_populates="tipo_consulta")


class Cita(Base):
    __tablename__ = "cita"
    __table_args__ = (
        # RF-07 — evita reservas duplicadas para un mismo médico y franja horaria.
        UniqueConstraint("medico_id", "fecha_hora", name="uq_cita_medico_franja"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    paciente_id: Mapped[int] = mapped_column(ForeignKey("paciente.id", ondelete="CASCADE"))
    medico_id: Mapped[int] = mapped_column(ForeignKey("medico.id", ondelete="CASCADE"))
    tipo_consulta_id: Mapped[int | None] = mapped_column(ForeignKey("tipo_consulta.id"))
    fecha_hora: Mapped[datetime] = mapped_column(DateTime(timezone=False))
    estado: Mapped[str] = mapped_column(String(30), default="programada")
    # programada | en_curso | finalizada | cancelada
    motivo: Mapped[str | None] = mapped_column(Text)
    google_event_id: Mapped[str | None] = mapped_column(String(120))
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    paciente: Mapped[Paciente] = relationship(back_populates="citas")
    medico: Mapped[Medico] = relationship(back_populates="citas")
    tipo_consulta: Mapped[TipoConsulta | None] = relationship()
    consulta: Mapped["Consulta"] = relationship(back_populates="cita", uselist=False)
    consentimiento: Mapped["Consentimiento"] = relationship(back_populates="cita", uselist=False)
    cuestionario: Mapped["CuestionarioPrevio"] = relationship(back_populates="cita", uselist=False)

    ESTADOS_UI = {
        "programada": ("Programada", "info"),
        "en_curso": ("En curso", "live"),
        "finalizada": ("Finalizada", "ok"),
        "cancelada": ("Cancelada", "muted"),
    }

    @property
    def estado_label(self):
        return self.ESTADOS_UI.get(self.estado, (self.estado, "muted"))[0]

    @property
    def estado_tono(self):
        return self.ESTADOS_UI.get(self.estado, (self.estado, "muted"))[1]


class Consentimiento(Base):
    """RF-26 — consentimiento explícito para transcripción y análisis de la consulta."""

    __tablename__ = "consentimiento"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    cita_id: Mapped[int] = mapped_column(ForeignKey("cita.id", ondelete="CASCADE"), unique=True)
    paciente_id: Mapped[int] = mapped_column(ForeignKey("paciente.id", ondelete="CASCADE"))
    grabacion: Mapped[bool] = mapped_column(Boolean, default=False)
    transcripcion: Mapped[bool] = mapped_column(Boolean, default=False)
    analisis_qa: Mapped[bool] = mapped_column(Boolean, default=False)
    otorgado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revocado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    cita: Mapped[Cita] = relationship(back_populates="consentimiento")

    @property
    def vigente(self) -> bool:
        return bool(self.otorgado_en) and not self.revocado_en

    @property
    def permite_analisis(self) -> bool:
        return self.vigente and self.grabacion and self.transcripcion and self.analisis_qa


class CuestionarioPrevio(Base):
    """Cuestionario previo a la consulta (triaje asistido) y su análisis por IA.

    El paciente lo responde después de reservar; las preguntas dependen del tipo de
    consulta (ver `preconsulta.py`). El análisis es orientativo para el médico y
    nunca se guarda como información clínica validada.
    """

    __tablename__ = "cuestionario_previo"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    cita_id: Mapped[int] = mapped_column(ForeignKey("cita.id", ondelete="CASCADE"), unique=True)
    respuestas: Mapped[str] = mapped_column(Text)  # JSON {pregunta: respuesta}
    alarma: Mapped[bool] = mapped_column(Boolean, default=False)
    alarmas: Mapped[str | None] = mapped_column(Text)  # signos de alarma marcados, separados por "; "
    analisis: Mapped[str | None] = mapped_column(Text)  # JSON generado (IA o reglas)
    analisis_origen: Mapped[str | None] = mapped_column(String(20))  # claude | reglas
    analisis_estado: Mapped[str] = mapped_column(String(20), default="pendiente")
    # pendiente | listo | error
    completado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    analizado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    cita: Mapped[Cita] = relationship(back_populates="cuestionario")


# --------------------------------------------------------------------------
# CONSULTA
# --------------------------------------------------------------------------


class Consulta(Base):
    __tablename__ = "consulta"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    cita_id: Mapped[int] = mapped_column(ForeignKey("cita.id", ondelete="CASCADE"), unique=True)
    proveedor: Mapped[str] = mapped_column(String(40), default="Google Meet")
    enlace_sesion: Mapped[str | None] = mapped_column(Text)
    inicio_real: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    fin_real: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    audio_ref: Mapped[str | None] = mapped_column(Text)
    audio_eliminado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    estado: Mapped[str] = mapped_column(String(30), default="pendiente")
    # pendiente | en_curso | finalizada
    requiere_presencial: Mapped[bool] = mapped_column(Boolean, default=False)  # RF-19

    cita: Mapped[Cita] = relationship(back_populates="consulta")
    registro: Mapped["RegistroClinico"] = relationship(back_populates="consulta", uselist=False)
    analisis: Mapped["AnalisisConsulta"] = relationship(back_populates="consulta", uselist=False)

    @property
    def duracion_segundos(self) -> int | None:
        if self.inicio_real and self.fin_real:
            return int((self.fin_real - self.inicio_real).total_seconds())
        return None

    @property
    def duracion_texto(self) -> str:
        s = self.duracion_segundos
        if s is None:
            return "—"
        return f"{s // 60} min {s % 60:02d} s"


class RegistroClinico(Base):
    __tablename__ = "registro_clinico"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    consulta_id: Mapped[int] = mapped_column(ForeignKey("consulta.id", ondelete="CASCADE"), unique=True)
    motivo: Mapped[str | None] = mapped_column(Text)
    sintomas: Mapped[str | None] = mapped_column(Text)
    antecedentes: Mapped[str | None] = mapped_column(Text)
    diagnostico: Mapped[str | None] = mapped_column(Text)
    indicaciones: Mapped[str | None] = mapped_column(Text)
    seguimiento: Mapped[str | None] = mapped_column(Text)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    actualizado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), onupdate=func.now())

    consulta: Mapped[Consulta] = relationship(back_populates="registro")
    recetas: Mapped[list["Receta"]] = relationship(back_populates="registro", cascade="all, delete-orphan")


# --------------------------------------------------------------------------
# RECETAS
# --------------------------------------------------------------------------


class Receta(Base):
    __tablename__ = "receta"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    registro_clinico_id: Mapped[int] = mapped_column(ForeignKey("registro_clinico.id", ondelete="CASCADE"))
    codigo_qr: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    url_imagen: Mapped[str | None] = mapped_column(Text)
    estado: Mapped[str] = mapped_column(String(30), default="vigente")  # vigente | anulada
    indicaciones: Mapped[str | None] = mapped_column(Text)
    emitida_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    registro: Mapped[RegistroClinico] = relationship(back_populates="recetas")
    medicamentos: Mapped[list["RecetaMedicamento"]] = relationship(
        back_populates="receta", cascade="all, delete-orphan"
    )


class RecetaMedicamento(Base):
    __tablename__ = "receta_medicamento"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    receta_id: Mapped[int] = mapped_column(ForeignKey("receta.id", ondelete="CASCADE"))
    medicamento: Mapped[str] = mapped_column(String(160))
    dosis: Mapped[str | None] = mapped_column(String(120))
    frecuencia: Mapped[str | None] = mapped_column(String(120))
    duracion: Mapped[str | None] = mapped_column(String(120))

    receta: Mapped[Receta] = relationship(back_populates="medicamentos")


# --------------------------------------------------------------------------
# IA Y CALIDAD (QA)
# --------------------------------------------------------------------------


class ProtocoloQA(Base):
    """RF-31 — protocolo de QA asociado a un tipo de consulta, versionado."""

    __tablename__ = "protocolo_qa"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(160))
    tipo_consulta_id: Mapped[int | None] = mapped_column(ForeignKey("tipo_consulta.id"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    descripcion: Mapped[str | None] = mapped_column(Text)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    tipo_consulta: Mapped[TipoConsulta | None] = relationship(back_populates="protocolos")
    items: Mapped[list["ProtocoloItem"]] = relationship(
        back_populates="protocolo", cascade="all, delete-orphan", order_by="ProtocoloItem.orden"
    )


class ProtocoloItem(Base):
    """RF-32 — criterio clasificable como obligatorio, opcional o crítico.

    `patrones` alimenta el motor de reglas parametrizable (documento 5.2.1): son los
    términos que el motor busca como evidencia dentro de la transcripción, separados
    por `|`. No dependen de la respuesta libre de un modelo de lenguaje.
    """

    __tablename__ = "protocolo_item"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    protocolo_id: Mapped[int] = mapped_column(ForeignKey("protocolo_qa.id", ondelete="CASCADE"))
    codigo: Mapped[str] = mapped_column(String(12))  # G-01, EC-03 …
    bloque: Mapped[str | None] = mapped_column(String(60))
    texto: Mapped[str] = mapped_column(Text)
    categoria: Mapped[str] = mapped_column(String(20), default="obligatorio")
    # obligatorio | opcional | critico
    segun_aplica: Mapped[bool] = mapped_column(Boolean, default=False)
    obligatorio: Mapped[bool] = mapped_column(Boolean, default=True)
    evidencia_esperada: Mapped[str | None] = mapped_column(Text)
    patrones: Mapped[str | None] = mapped_column(Text)
    # Condición de aplicabilidad para criterios «según aplique»: si estos patrones
    # aparecen en la consulta, el criterio entra al denominador del ICP.
    # Ej.: alergias es exigible sólo si se consideró tratamiento farmacológico.
    patron_aplica: Mapped[str | None] = mapped_column(Text)
    orden: Mapped[int] = mapped_column(Integer, default=0)

    protocolo: Mapped[ProtocoloQA] = relationship(back_populates="items")

    CATEGORIA_UI = {
        "critico": ("Crítico", "critical"),
        "obligatorio": ("Obligatorio", "required"),
        "opcional": ("Según aplique", "optional"),
    }

    @property
    def categoria_label(self) -> str:
        base = self.CATEGORIA_UI.get(self.categoria, (self.categoria, "muted"))[0]
        if self.segun_aplica and self.categoria == "critico":
            return "Crítico según aplique"
        return base

    @property
    def categoria_tono(self) -> str:
        return self.CATEGORIA_UI.get(self.categoria, (self.categoria, "muted"))[1]


class AnalisisConsulta(Base):
    __tablename__ = "analisis_consulta"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    consulta_id: Mapped[int] = mapped_column(ForeignKey("consulta.id", ondelete="CASCADE"), unique=True)
    protocolo_id: Mapped[int | None] = mapped_column(ForeignKey("protocolo_qa.id"))
    transcripcion: Mapped[str | None] = mapped_column(Text)
    resumen: Mapped[str | None] = mapped_column(Text)  # borrador estructurado (JSON)
    pct_habla_paciente: Mapped[float | None] = mapped_column(Numeric(5, 2))
    pct_habla_medico: Mapped[float | None] = mapped_column(Numeric(5, 2))
    icp: Mapped[float | None] = mapped_column(Numeric(5, 2))
    criterios_aplicables: Mapped[int | None] = mapped_column(Integer)
    criterios_cumplidos: Mapped[int | None] = mapped_column(Integer)
    estado_revision: Mapped[str] = mapped_column(String(30), default="pendiente")
    # pendiente | aprobado | modificado | rechazado
    resumen_aprobado: Mapped[str | None] = mapped_column(Text)
    revisado_por: Mapped[int | None] = mapped_column(ForeignKey("medico.id"))
    revisado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    consulta: Mapped[Consulta] = relationship(back_populates="analisis")
    protocolo: Mapped[ProtocoloQA | None] = relationship()
    revisor: Mapped[Medico | None] = relationship()
    resultados: Mapped[list["ResultadoItemQA"]] = relationship(
        back_populates="analisis", cascade="all, delete-orphan"
    )
    indicadores: Mapped[list["ResultadoIndicador"]] = relationship(
        back_populates="analisis", cascade="all, delete-orphan"
    )

    @property
    def criticos_no_detectados(self):
        return [r for r in self.resultados if r.item.categoria == "critico" and not r.detectado]


class ResultadoItemQA(Base):
    __tablename__ = "resultado_item_qa"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    analisis_id: Mapped[int] = mapped_column(ForeignKey("analisis_consulta.id", ondelete="CASCADE"))
    item_id: Mapped[int] = mapped_column(ForeignKey("protocolo_item.id", ondelete="CASCADE"))
    detectado: Mapped[bool] = mapped_column(Boolean, default=False)
    aplica: Mapped[bool] = mapped_column(Boolean, default=True)
    evidencia: Mapped[str | None] = mapped_column(Text)
    confianza: Mapped[float | None] = mapped_column(Numeric(4, 3))
    ajustado_por_medico: Mapped[bool] = mapped_column(Boolean, default=False)  # RF-34

    analisis: Mapped[AnalisisConsulta] = relationship(back_populates="resultados")
    item: Mapped[ProtocoloItem] = relationship()


class ResultadoIndicador(Base):
    """Indicadores de calidad de interacción QI-01 … QI-08 (documento 5.10)."""

    __tablename__ = "resultado_indicador"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    analisis_id: Mapped[int] = mapped_column(ForeignKey("analisis_consulta.id", ondelete="CASCADE"))
    codigo: Mapped[str] = mapped_column(String(10))
    nombre: Mapped[str] = mapped_column(String(120))
    valor: Mapped[str | None] = mapped_column(String(80))
    detalle: Mapped[str | None] = mapped_column(Text)
    detectado: Mapped[bool | None] = mapped_column(Boolean)

    analisis: Mapped[AnalisisConsulta] = relationship(back_populates="indicadores")


# --------------------------------------------------------------------------
# NOTIFICACIONES Y AUDITORÍA
# --------------------------------------------------------------------------


class Notificacion(Base):
    __tablename__ = "notificacion"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    paciente_id: Mapped[int | None] = mapped_column(ForeignKey("paciente.id", ondelete="CASCADE"))
    medico_id: Mapped[int | None] = mapped_column(ForeignKey("medico.id", ondelete="CASCADE"))
    cita_id: Mapped[int | None] = mapped_column(ForeignKey("cita.id", ondelete="CASCADE"))
    canal: Mapped[str] = mapped_column(String(30), default="correo")  # correo | telegram
    tipo: Mapped[str] = mapped_column(String(40))
    mensaje: Mapped[str] = mapped_column(Text)
    estado_envio: Mapped[str] = mapped_column(String(20), default="pendiente")
    enviado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Auditoria(Base):
    """RF — trazabilidad de accesos y modificaciones relevantes (documento 6.1)."""

    __tablename__ = "auditoria"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuario.id", ondelete="SET NULL"))
    actor: Mapped[str | None] = mapped_column(String(160))
    rol: Mapped[str | None] = mapped_column(String(30))
    accion: Mapped[str] = mapped_column(String(80))
    entidad: Mapped[str | None] = mapped_column(String(60))
    entidad_id: Mapped[str | None] = mapped_column(String(40))
    detalle: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(String(60))
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# Integración con Telegram (se importa aquí para que create_all/drop_all lo incluyan).
from .telegram_models import TelegramChat, TelegramMensaje  # noqa: E402,F401
