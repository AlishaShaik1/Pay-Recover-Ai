from datetime import date

from sqlalchemy import BigInteger, ForeignKey, ForeignKeyConstraint, JSON, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, new_id, now

PORTAL_SOURCES = ("portal", "voice", "phone")


class CollectionsPolicy(Base):
    __tablename__ = "collections_policies"
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), primary_key=True)
    sandbox_address: Mapped[str] = mapped_column(String(254), default="collections@payrecover.example.com")
    delivery_mode: Mapped[str] = mapped_column(String(16), default="sandbox", server_default="sandbox")
    enabled: Mapped[bool] = mapped_column(default=False)
    first_after: Mapped[int] = mapped_column(default=1)
    interval_days: Mapped[int] = mapped_column(default=7)
    contact_cap: Mapped[int] = mapped_column(default=2)


class Communication(Base):
    __tablename__ = "collections_communications"
    __table_args__ = (UniqueConstraint("organization_id", "source", "external_id"),
                      ForeignKeyConstraint(["organization_id", "invoice_id"], ["invoices.organization_id", "invoices.id"]))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    source: Mapped[str] = mapped_column(String(20))
    external_id: Mapped[str] = mapped_column(String(160))
    thread_id: Mapped[str] = mapped_column(String(160))
    sender: Mapped[str] = mapped_column(String(254))
    subject: Mapped[str] = mapped_column(String(180))
    body: Mapped[str] = mapped_column(Text)
    invoice_reference: Mapped[str | None] = mapped_column(String(120))
    invoice_id: Mapped[str | None] = mapped_column(String(36))
    intents: Mapped[list] = mapped_column(JSON)
    context_status: Mapped[str] = mapped_column(String(24))
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[int | None]
    received_at: Mapped[int] = mapped_column(default=now)


class PaymentPromise(Base):
    __tablename__ = "collections_promises"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    communication_id: Mapped[str] = mapped_column(ForeignKey("collections_communications.id"), unique=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    invoice_id: Mapped[str] = mapped_column(ForeignKey("invoices.id"), index=True)
    promised_date: Mapped[date | None]
    amount_minor: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20))
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[int | None]


class CollectionCase(Base):
    __tablename__ = "collections_cases"
    __table_args__ = (UniqueConstraint("communication_id", "kind"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    communication_id: Mapped[str] = mapped_column(ForeignKey("collections_communications.id"))
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    invoice_id: Mapped[str] = mapped_column(ForeignKey("invoices.id"), index=True)
    kind: Mapped[str] = mapped_column(String(22))
    status: Mapped[str] = mapped_column(String(20))
    payment_references: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[int] = mapped_column(default=now)
    resolved_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[int | None]


class CollectionTask(Base):
    __tablename__ = "collections_tasks"
    __table_args__ = (UniqueConstraint("organization_id", "dedupe_key"),
                      ForeignKeyConstraint(["organization_id", "invoice_id"], ["invoices.organization_id", "invoices.id"]))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    invoice_id: Mapped[str] = mapped_column(String(36), index=True)
    communication_id: Mapped[str | None] = mapped_column(ForeignKey("collections_communications.id"))
    document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id"))
    dedupe_key: Mapped[str] = mapped_column(String(180))
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(20), index=True)
    delivery_mode: Mapped[str] = mapped_column(String(16), default="sandbox", server_default="sandbox")
    recipient: Mapped[str] = mapped_column(String(254))
    subject: Mapped[str] = mapped_column(String(180))
    body: Mapped[str] = mapped_column(Text)
    scheduled_day: Mapped[date]
    balance_minor: Mapped[int] = mapped_column(BigInteger)
    due_date: Mapped[date | None]
    reason: Mapped[str | None] = mapped_column(String(180))
    version: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[int] = mapped_column(default=now)
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[int | None]


class SandboxDelivery(Base):
    __tablename__ = "collections_sandbox_delivery"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    task_id: Mapped[str] = mapped_column(ForeignKey("collections_tasks.id"), unique=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    buyer_id: Mapped[str] = mapped_column(ForeignKey("buyers.id"))
    sender: Mapped[str] = mapped_column(String(254))
    recipient: Mapped[str] = mapped_column(String(254))
    subject: Mapped[str] = mapped_column(String(180))
    body: Mapped[str] = mapped_column(Text)
    thread_id: Mapped[str] = mapped_column(String(160))
    attachment: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    attachment_type: Mapped[str | None] = mapped_column(String(40))
    delivered_day: Mapped[date]
    delivered_at: Mapped[int] = mapped_column(default=now)
