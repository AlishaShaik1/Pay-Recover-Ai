from sqlalchemy import ForeignKey, ForeignKeyConstraint, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, new_id, now


class DisputeCase(Base):
    __tablename__ = "recovery_disputes"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "invoice_id"], ["invoices.organization_id", "invoices.id"]),
        UniqueConstraint("organization_id", "invoice_id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(String(36), index=True)
    invoice_id: Mapped[str] = mapped_column(String(36))
    status: Mapped[str] = mapped_column(String(24), default="open")
    opened_at: Mapped[int] = mapped_column(default=now)
    closed_at: Mapped[int | None]


class DisputeSource(Base):
    __tablename__ = "recovery_dispute_sources"
    __table_args__ = (UniqueConstraint("case_id", "channel", "reference"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    case_id: Mapped[str] = mapped_column(ForeignKey("recovery_disputes.id"), index=True)
    channel: Mapped[str] = mapped_column(String(24))
    reference: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(32))
    assertion: Mapped[str] = mapped_column(Text)
    received_at: Mapped[int] = mapped_column(default=now)


class DisputeEvidence(Base):
    __tablename__ = "recovery_evidence"
    __table_args__ = (UniqueConstraint("case_id", "kind", "sha256"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    case_id: Mapped[str] = mapped_column(ForeignKey("recovery_disputes.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    filename: Mapped[str] = mapped_column(String(160))
    media_type: Mapped[str] = mapped_column(String(32))
    sha256: Mapped[str] = mapped_column(String(64))
    pages: Mapped[int]
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[int] = mapped_column(default=now)
    review_state: Mapped[str] = mapped_column(String(16), default="pending")
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[int | None]
    facts: Mapped[dict] = mapped_column(JSON, default=dict)
    extraction: Mapped[dict] = mapped_column(JSON, default=dict)
    request_id: Mapped[str | None] = mapped_column(String(36))


class EvidenceRequest(Base):
    __tablename__ = "recovery_evidence_requests"
    __table_args__ = (UniqueConstraint("case_id", "kind"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    case_id: Mapped[str] = mapped_column(ForeignKey("recovery_disputes.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    made_at: Mapped[int] = mapped_column(default=now)
    fulfilled_at: Mapped[int | None]
    fulfilled_by_evidence: Mapped[str | None] = mapped_column(ForeignKey("recovery_evidence.id"))
    sent_at: Mapped[int | None]
    message_id: Mapped[str | None] = mapped_column(String(36))


class RecoveryRun(Base):
    __tablename__ = "recovery_runs"
    __table_args__ = (UniqueConstraint("case_id", "request_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    case_id: Mapped[str] = mapped_column(ForeignKey("recovery_disputes.id"), index=True)
    request_id: Mapped[str] = mapped_column(String(36))
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), unique=True)
    evidence_id: Mapped[str | None] = mapped_column(ForeignKey("recovery_evidence.id"))
    provider_consent: Mapped[bool] = mapped_column(default=False)
    fingerprint: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(24), default="queued")
    created_at: Mapped[int] = mapped_column(default=now)
    completed_at: Mapped[int | None]
    result: Mapped[dict] = mapped_column(JSON, default=dict)


class RecoveryApproval(Base):
    __tablename__ = "recovery_approvals"
    __table_args__ = (UniqueConstraint("case_id", "request_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    case_id: Mapped[str] = mapped_column(ForeignKey("recovery_disputes.id"), index=True)
    request_id: Mapped[str] = mapped_column(String(36))
    kind: Mapped[str] = mapped_column(String(24))
    snapshot: Mapped[dict] = mapped_column(JSON)
    fingerprint: Mapped[str] = mapped_column(String(64))
    requested_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    requested_at: Mapped[int] = mapped_column(default=now)
    decided_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[int | None]
    decision_note: Mapped[str | None] = mapped_column(String(500))
    state: Mapped[str] = mapped_column(String(16), default="pending")


class DisputeEvent(Base):
    __tablename__ = "recovery_dispute_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    case_id: Mapped[str] = mapped_column(ForeignKey("recovery_disputes.id"), index=True)
    action: Mapped[str] = mapped_column(String(30))
    note: Mapped[str] = mapped_column(String(500))
    actor: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[int] = mapped_column(default=now)

