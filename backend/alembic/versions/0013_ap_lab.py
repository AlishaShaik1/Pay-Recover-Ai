"""Preserve controlled AP portal receipt references and poll timestamps."""
import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ap_portal_connections",
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id"), primary_key=True),
        sa.Column("mode", sa.String(16), primary_key=True),
        sa.Column("instance_id", sa.String(36), nullable=False),
        sa.Column("checked_at", sa.Integer(), nullable=False),
    )
    op.add_column("ap_test_submissions", sa.Column("external_reference", sa.String(36), nullable=True))
    op.add_column("ap_test_submissions", sa.Column("last_polled_at", sa.Integer(), nullable=True))
    op.create_index("ix_ap_test_submissions_external_reference", "ap_test_submissions", ["external_reference"], unique=True)


def downgrade():
    op.drop_index("ix_ap_test_submissions_external_reference", table_name="ap_test_submissions")
    op.drop_column("ap_test_submissions", "last_polled_at")
    op.drop_column("ap_test_submissions", "external_reference")
    op.drop_table("ap_portal_connections")
