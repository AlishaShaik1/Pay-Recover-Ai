from datetime import date

from sqlalchemy import (
    BigInteger, CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, JSON, LargeBinary, String, UniqueConstraint, select,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, new_id, now


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "buyer_id"], ["buyers.organization_id", "buyers.id"]),
        UniqueConstraint("organization_id", "buyer_id", "fiscal_year", "number"),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint("total_minor > 0 AND paid_minor >= 0 AND paid_minor <= total_minor"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(String(36), index=True)
    buyer_id: Mapped[str] = mapped_column(String(36))
    number: Mapped[str] = mapped_column(String(120))
    fiscal_year: Mapped[int]
    issue_date: Mapped[date]
    due_date: Mapped[date | None]
    total_minor: Mapped[int] = mapped_column(BigInteger)
    paid_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    inr_rate: Mapped[str | None] = mapped_column(String(32))
    rate_date: Mapped[date | None]
    rate_source: Mapped[str | None] = mapped_column(String(120))
    po_reference: Mapped[str | None] = mapped_column(String(120))
    po_total_minor: Mapped[int | None] = mapped_column(BigInteger)


class InvoiceItem(Base):
    __tablename__ = "invoice_items"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    invoice_id: Mapped[str] = mapped_column(ForeignKey("invoices.id"), index=True)
    description: Mapped[str] = mapped_column(String(240))
    amount_minor: Mapped[int] = mapped_column(BigInteger)


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("organization_id", "sha256"),
        ForeignKeyConstraint(["organization_id", "invoice_id"], ["invoices.organization_id", "invoices.id"]),
        ForeignKeyConstraint(["organization_id", "job_id"], ["jobs.organization_id", "jobs.id"]),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    invoice_id: Mapped[str | None] = mapped_column(String(36))
    job_id: Mapped[str] = mapped_column(String(36), unique=True)
    sha256: Mapped[str] = mapped_column(String(64))
    media_type: Mapped[str] = mapped_column(String(32), server_default="application/pdf")
    vision_consent: Mapped[bool] = mapped_column(server_default="0")
    status: Mapped[str] = mapped_column(String(24), default="queued")
    contents: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    extraction: Mapped[dict] = mapped_column(JSON, default=dict)


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "buyer_id"], ["buyers.organization_id", "buyers.id"]),
        UniqueConstraint("organization_id", "reference"),
        UniqueConstraint("organization_id", "id"),
        CheckConstraint("amount_minor > 0 AND allocated_minor >= 0 AND allocated_minor <= amount_minor"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(String(36), index=True)
    buyer_id: Mapped[str] = mapped_column(String(36))
    reference: Mapped[str] = mapped_column(String(120))
    invoice_number: Mapped[str | None] = mapped_column(String(120))
    received_date: Mapped[date]
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    allocated_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    currency: Mapped[str] = mapped_column(String(3), server_default="INR")


class Allocation(Base):
    __tablename__ = "payment_allocations"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "invoice_id"], ["invoices.organization_id", "invoices.id"]),
        ForeignKeyConstraint(["organization_id", "payment_id"], ["payments.organization_id", "payments.id"]),
        UniqueConstraint("payment_id", "request_id"),
        Index("ux_payment_allocations_organization_id_id", "organization_id", "id", unique=True),
        CheckConstraint("amount_minor > 0"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(String(36))
    payment_id: Mapped[str] = mapped_column(String(36), index=True)
    invoice_id: Mapped[str] = mapped_column(String(36), index=True)
    approved_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    request_id: Mapped[str] = mapped_column(String(36))
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[int | None] = mapped_column(default=now)

    @classmethod
    def is_active(cls):
        return ~select(AllocationReversal.id).where(
            AllocationReversal.organization_id == cls.organization_id,
            AllocationReversal.allocation_id == cls.id,
        ).correlate(cls).exists()


class AllocationReversal(Base):
    __tablename__ = "payment_allocation_reversals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "allocation_id"], ["payment_allocations.organization_id", "payment_allocations.id"],
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(String(36))
    allocation_id: Mapped[str] = mapped_column(String(36), unique=True)
    reversed_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    request_id: Mapped[str] = mapped_column(String(36))
    reason: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[int] = mapped_column(default=now)


class RecoveryCase(Base):
    __tablename__ = "recovery_cases"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "invoice_id"], ["invoices.organization_id", "invoices.id"]),
        UniqueConstraint("organization_id", "invoice_id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(String(36))
    invoice_id: Mapped[str] = mapped_column(String(36))
    status: Mapped[str] = mapped_column(String(24))
