"""Connect collections automation to authenticated buyer portals."""
from alembic import op
import sqlalchemy as sa
revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

def upgrade():
    for table in ("collections_policies", "collections_tasks"):
        op.add_column(table, sa.Column("delivery_mode", sa.String(16), nullable=False, server_default="sandbox"))

def downgrade():
    for table in ("collections_tasks", "collections_policies"):
        op.drop_column(table, "delivery_mode")
