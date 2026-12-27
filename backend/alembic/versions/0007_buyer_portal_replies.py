"""Persist buyer portal replies."""

from alembic import op
import sqlalchemy as sa

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "buyer_portal_replies",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("message_id", sa.String(36), sa.ForeignKey("buyer_mail.id", ondelete="CASCADE"), nullable=False),
        sa.Column("author_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
    )
    op.create_index("ix_buyer_portal_replies_message_id", "buyer_portal_replies", ["message_id"])


def downgrade():
    op.drop_index("ix_buyer_portal_replies_message_id", table_name="buyer_portal_replies")
    op.drop_table("buyer_portal_replies")
