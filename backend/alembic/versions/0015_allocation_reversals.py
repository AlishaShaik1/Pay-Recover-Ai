"""Retain payment allocation corrections as linked reversal entries."""

from alembic import op
import sqlalchemy as sa

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

ALLOCATION_INDEX = "ux_payment_allocations_organization_id_id"


def upgrade():
    op.create_index(ALLOCATION_INDEX, "payment_allocations", ["organization_id", "id"], unique=True)
    op.create_table(
        "payment_allocation_reversals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("allocation_id", sa.String(36), nullable=False, unique=True),
        sa.Column("reversed_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("request_id", sa.String(36), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id", "allocation_id"], ["payment_allocations.organization_id", "payment_allocations.id"],
        ),
    )


def downgrade():
    if op.get_context().as_sql:
        raise RuntimeError("Run this downgrade with a database connection to verify reversal history is empty")
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT 1 FROM payment_allocation_reversals LIMIT 1")).first():
        raise RuntimeError("Downgrading would erase posted payment reversal history")
    op.drop_table("payment_allocation_reversals")
    op.drop_index(ALLOCATION_INDEX, table_name="payment_allocations")
