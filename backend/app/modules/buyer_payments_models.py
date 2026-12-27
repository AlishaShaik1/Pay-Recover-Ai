from datetime import date

from sqlalchemy import BigInteger, ForeignKey, ForeignKeyConstraint, Index, LargeBinary, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, new_id, now


class BuyerPaymentSettings(Base):
    __tablename__ = "buyer_payment_settings"
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), primary_key=True)
    upi_id: Mapped[str] = mapped_column(String(100))


class BuyerPaymentRequest(Base):
    __tablename__ = "buyer_payment_requests"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "invoice_id"], ["invoices.organization_id", "invoices.id"]),
        Index("uq_active_buyer_payment_request", "organization_id", "invoice_id", unique=True,
              sqlite_where=text("superseded_at IS NULL"), postgresql_where=text("superseded_at IS NULL")),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(String(36))
    invoice_id: Mapped[str] = mapped_column(String(36))
    sent_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    message: Mapped[str] = mapped_column(Text)
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[int] = mapped_column(default=now)
    superseded_at: Mapped[int | None]
    accepted_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    accepted_at: Mapped[int | None]
    promised_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    promised_at: Mapped[int | None]
    promised_date: Mapped[date | None]
    promised_minor: Mapped[int | None] = mapped_column(BigInteger)


class BuyerPaymentEvidence(Base):
    __tablename__ = "buyer_payment_evidence"
    __table_args__ = (UniqueConstraint("request_id", "reference"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("buyer_payment_requests.id"), index=True)
    shared_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    reference: Mapped[str | None] = mapped_column(String(120))
    amount_minor: Mapped[int | None] = mapped_column(BigInteger)
    filename: Mapped[str] = mapped_column(String(160))
    media_type: Mapped[str] = mapped_column(String(32))
    contents: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    created_at: Mapped[int] = mapped_column(default=now)
