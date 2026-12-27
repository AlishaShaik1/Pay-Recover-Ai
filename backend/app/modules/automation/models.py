from sqlalchemy import ForeignKey, ForeignKeyConstraint, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, new_id, now


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (UniqueConstraint("organization_id", "id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    requested_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    created_at: Mapped[int] = mapped_column(default=now)
    completed_at: Mapped[int | None]


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "job_id"], ["jobs.organization_id", "jobs.id"]),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(String(36))
    job_id: Mapped[str] = mapped_column(String(36), unique=True)
    kind: Mapped[str] = mapped_column(String(40))


class Delivery(Base):
    __tablename__ = "outbox_deliveries"
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id"), primary_key=True)
    handler: Mapped[str] = mapped_column(String(40), primary_key=True)
    next_attempt_at: Mapped[int] = mapped_column(default=now, index=True)
    attempts: Mapped[int] = mapped_column(default=0)
    completed_at: Mapped[int | None]


class ProcessedEvent(Base):
    __tablename__ = "processed_events"
    __table_args__ = (
        ForeignKeyConstraint(["event_id", "handler"], ["outbox_deliveries.event_id", "outbox_deliveries.handler"]),
    )
    event_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    handler: Mapped[str] = mapped_column(String(40), primary_key=True)
    processed_at: Mapped[int] = mapped_column(default=now)
