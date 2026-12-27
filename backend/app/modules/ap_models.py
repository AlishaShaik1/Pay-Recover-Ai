from sqlalchemy import ForeignKey, ForeignKeyConstraint, JSON, LargeBinary, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, new_id, now


class PortalConnection(Base):
    __tablename__ = "ap_portal_connections"
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), primary_key=True)
    mode: Mapped[str] = mapped_column(String(16), primary_key=True)
    instance_id: Mapped[str] = mapped_column(String(36))
    checked_at: Mapped[int]


class Workflow(Base):
    __tablename__ = "ap_workflows"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "invoice_id"], ["invoices.organization_id", "invoices.id"]),
        UniqueConstraint("organization_id", "invoice_id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(String(36), index=True)
    invoice_id: Mapped[str] = mapped_column(String(36))
    requested_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(30))
    version: Mapped[int]
    checkpoint: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[int] = mapped_column(default=now)


class AgentRun(Base):
    __tablename__ = "ap_agent_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    workflow_id: Mapped[str] = mapped_column(ForeignKey("ap_workflows.id"), index=True)
    agent: Mapped[str] = mapped_column(String(4))
    outcome: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[int] = mapped_column(default=now)


class Approval(Base):
    __tablename__ = "ap_approvals"
    __table_args__ = (UniqueConstraint("workflow_id", "version"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    workflow_id: Mapped[str] = mapped_column(ForeignKey("ap_workflows.id"))
    version: Mapped[int]
    proposal: Mapped[dict] = mapped_column(JSON)
    expires_at: Mapped[int]
    decision: Mapped[str | None] = mapped_column(String(10))
    decided_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[int | None]


class Operation(Base):
    __tablename__ = "ap_operations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    approval_id: Mapped[str] = mapped_column(ForeignKey("ap_approvals.id"), unique=True)
    status: Mapped[str] = mapped_column(String(20))
    fence: Mapped[str | None] = mapped_column(String(36))
    lease_until: Mapped[int | None]


class Submission(Base):
    __tablename__ = "ap_test_submissions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    workflow_id: Mapped[str] = mapped_column(ForeignKey("ap_workflows.id"), unique=True)
    operation_id: Mapped[str] = mapped_column(ForeignKey("ap_operations.id"), unique=True)
    status: Mapped[str] = mapped_column(String(15))
    contents: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    media_type: Mapped[str] = mapped_column(String(40))
    external_reference: Mapped[str | None] = mapped_column(String(36), unique=True, index=True)
    last_polled_at: Mapped[int | None]
    submitted_at: Mapped[int] = mapped_column(default=now)
    reviewed_at: Mapped[int | None]
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))


class Dispute(Base):
    __tablename__ = "ap_disputes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    workflow_id: Mapped[str] = mapped_column(ForeignKey("ap_workflows.id"), unique=True)
    reason: Mapped[str] = mapped_column(String(240))
    opened_at: Mapped[int] = mapped_column(default=now)
