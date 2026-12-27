"""Store updates initiated by buyers."""

from alembic import op
import sqlalchemy as sa

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "buyer_portal_updates",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), nullable=False),
        sa.Column("buyer_id", sa.String(36), nullable=False),
        sa.Column("author_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("kind", sa.String(25), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("requested_date", sa.Date(), nullable=True),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id", "buyer_id"], ["buyers.organization_id", "buyers.id"]),
    )
    op.create_index("ix_buyer_portal_updates_organization_id", "buyer_portal_updates", ["organization_id"])
    op.create_index("ix_buyer_portal_updates_buyer_id", "buyer_portal_updates", ["buyer_id"])


def downgrade():
    op.drop_index("ix_buyer_portal_updates_buyer_id", table_name="buyer_portal_updates")
    op.drop_index("ix_buyer_portal_updates_organization_id", table_name="buyer_portal_updates")
    op.drop_table("buyer_portal_updates")
