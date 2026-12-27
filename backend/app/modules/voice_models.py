from sqlalchemy import Boolean, ForeignKey, ForeignKeyConstraint, Index, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, new_id, now


class VoiceSession(Base):
    __tablename__ = "voice_sessions"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "invoice_id"], ["invoices.organization_id", "invoices.id"]),
        ForeignKeyConstraint(["organization_id", "followup_job_id"], ["jobs.organization_id", "jobs.id"]),
        Index("ix_voice_sessions_queue", "mode", "status", "next_at"),
        Index("ix_voice_sessions_organization_created", "organization_id", "created_at"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    invoice_id: Mapped[str | None] = mapped_column(String(36))
    followup_job_id: Mapped[str | None] = mapped_column(String(36), unique=True)
    mode: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    scenario: Mapped[str | None] = mapped_column(String(24))
    created_at: Mapped[int] = mapped_column(default=now)
    finished_at: Mapped[int | None]
    next_at: Mapped[int | None]
    expires_at: Mapped[int]
    audio_consent: Mapped[bool] = mapped_column(Boolean)
    version: Mapped[int] = mapped_column(default=0)
    transcript: Mapped[list] = mapped_column(JSON, default=list)
    summary: Mapped[dict | None] = mapped_column(JSON)
    outcome: Mapped[str | None] = mapped_column(String(48))
    callback_done_at: Mapped[int | None]
    communication_id: Mapped[str | None] = mapped_column(ForeignKey("collections_communications.id"))
    provider_execution_id: Mapped[str | None] = mapped_column(String(128), unique=True, index=True)
    provider_agent_id: Mapped[str | None] = mapped_column(String(128))
    dialed_phone: Mapped[str | None] = mapped_column(String(16))
