"""Add contact numbers and durable voice sessions."""

from alembic import op
import sqlalchemy as sa

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("users", "buyers"):
        op.add_column(table, sa.Column("phone", sa.String(16), nullable=True))
    op.create_table(
        "voice_sessions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("invoice_id", sa.String(36), nullable=True),
        sa.Column("followup_job_id", sa.String(36), nullable=True, unique=True),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("scenario", sa.String(24), nullable=True),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.Column("finished_at", sa.Integer(), nullable=True),
        sa.Column("next_at", sa.Integer(), nullable=True),
        sa.Column("expires_at", sa.Integer(), nullable=False),
        sa.Column("audio_consent", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("transcript", sa.JSON(), nullable=False),
        sa.Column("summary", sa.JSON(), nullable=True),
        sa.Column("outcome", sa.String(48), nullable=True),
        sa.Column("callback_done_at", sa.Integer(), nullable=True),
        sa.Column("communication_id", sa.String(36), sa.ForeignKey("collections_communications.id"), nullable=True),
        sa.ForeignKeyConstraint(["organization_id", "invoice_id"], ["invoices.organization_id", "invoices.id"]),
        sa.ForeignKeyConstraint(["organization_id", "followup_job_id"], ["jobs.organization_id", "jobs.id"]),
    )
    op.create_index("ix_voice_sessions_queue", "voice_sessions", ["mode", "status", "next_at"])
    op.create_index("ix_voice_sessions_organization_created", "voice_sessions", ["organization_id", "created_at"])


def downgrade():
    op.drop_table("voice_sessions")
    for table in ("buyers", "users"):
        op.drop_column(table, "phone")
