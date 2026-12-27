"""Durable recovery runs and buyer evidence exchange.

Revision ID: 0019
Revises: 0018
"""
from alembic import op
import sqlalchemy as sa

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("recovery_evidence", sa.Column("extraction", sa.JSON(), nullable=False, server_default="{}"))
    op.add_column("recovery_evidence", sa.Column("request_id", sa.String(36)))
    op.add_column("recovery_evidence_requests", sa.Column("sent_at", sa.Integer()))
    op.add_column("recovery_evidence_requests", sa.Column("message_id", sa.String(36)))
    op.create_table("recovery_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("case_id", sa.String(36), sa.ForeignKey("recovery_disputes.id"), nullable=False),
        sa.Column("request_id", sa.String(36), nullable=False),
        sa.Column("job_id", sa.String(36), sa.ForeignKey("jobs.id"), nullable=False, unique=True),
        sa.Column("evidence_id", sa.String(36), sa.ForeignKey("recovery_evidence.id")),
        sa.Column("provider_consent", sa.Boolean(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.Column("completed_at", sa.Integer()),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.UniqueConstraint("case_id", "request_id"))
    op.create_index("ix_recovery_runs_case_id", "recovery_runs", ["case_id"])
    from alembic import context
    if not context.is_offline_mode():
        if op.get_bind().dialect.name == "postgresql":
            from app.modules.recovery_legal import enable_pgvector
            enable_pgvector(op.get_bind())
        from sqlalchemy.orm import Session
        from app.db import new_id
        from app.modules.identity.models import Membership
        from app.modules.receivables.invoice_models import Invoice
        from app.modules.recovery_models import DisputeCase
        from app.modules.recovery_service import queue_analysis, sync_requests
        with Session(bind=op.get_bind(), join_transaction_mode="rollback_only") as db:
            for case in db.scalars(sa.select(DisputeCase).where(DisputeCase.status == "open")):
                sync_requests(db, case)
                owner = db.scalar(sa.select(Membership.user_id).where(Membership.organization_id == case.organization_id,
                                                                     Membership.role.in_(("owner", "admin"))).limit(1))
                if owner:
                    queue_analysis(db, case, db.get(Invoice, case.invoice_id), owner, new_id())
            db.commit()


def downgrade():
    op.drop_table("recovery_runs")
    op.drop_column("recovery_evidence_requests", "message_id")
    op.drop_column("recovery_evidence_requests", "sent_at")
    op.drop_column("recovery_evidence", "request_id")
    op.drop_column("recovery_evidence", "extraction")
