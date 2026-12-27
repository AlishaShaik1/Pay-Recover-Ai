"""Record the time of new payment allocations."""

from alembic import op
import sqlalchemy as sa

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("payment_allocations", sa.Column("created_at", sa.Integer(), nullable=True))


def downgrade():
    op.drop_column("payment_allocations", "created_at")
