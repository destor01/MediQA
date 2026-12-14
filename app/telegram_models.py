"""Modelo de datos de la integración con Telegram (conversaciones del bot)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


class TelegramChat(Base):
    """Una persona que le escribió al bot (chat privado)."""

    __tablename__ = "telegram_chat"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)  # id en Telegram
    username: Mapped[str | None] = mapped_column(String(80))
    nombre: Mapped[str] = mapped_column(String(160), default="Sin nombre")
    ultimo_texto: Mapped[str | None] = mapped_column(Text)
    ultimo_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    no_leidos: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    archivado: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Paciente vinculado a este chat (enlace /start <token> generado en su portal).
    # Habilita recordatorios y la consulta de citas, recetas e historial desde el bot.
    paciente_id: Mapped[int | None] = mapped_column(
        ForeignKey("paciente.id", ondelete="SET NULL"), index=True, nullable=True
    )
    # Médico vinculado (recibe el análisis previo de sus citas y consulta su agenda).
    medico_id: Mapped[int | None] = mapped_column(
        ForeignKey("medico.id", ondelete="SET NULL"), index=True, nullable=True
    )
    vinculado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    mensajes: Mapped[list["TelegramMensaje"]] = relationship(
        back_populates="chat", cascade="all, delete-orphan", order_by="TelegramMensaje.id"
    )
    paciente = relationship("Paciente", foreign_keys=[paciente_id])
    medico = relationship("Medico", foreign_keys=[medico_id])


class TelegramMensaje(Base):
    __tablename__ = "telegram_mensaje"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    chat_id: Mapped[int] = mapped_column(
        ForeignKey("telegram_chat.id", ondelete="CASCADE"), index=True
    )
    direccion: Mapped[str] = mapped_column(String(10))  # 'entrante' | 'saliente'
    texto: Mapped[str] = mapped_column(Text)
    update_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)  # dedupe de entrantes
    telegram_msg_id: Mapped[int | None] = mapped_column(BigInteger)
    enviado_por: Mapped[int | None] = mapped_column(ForeignKey("usuario.id", ondelete="SET NULL"))
    automatico: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    error: Mapped[str | None] = mapped_column(String(300))  # si Telegram rechazó el envío
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    chat: Mapped[TelegramChat] = relationship(back_populates="mensajes")
