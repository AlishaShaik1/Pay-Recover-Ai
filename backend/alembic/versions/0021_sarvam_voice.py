"""Allow Sarvam agent and attempt identifiers in call history."""
from alembic import op
import sqlalchemy as sa

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def resize_identifiers(current, target):
    if op.get_bind().dialect.name == "sqlite":
        return  # SQLite does not enforce VARCHAR lengths.
    for name in ("provider_agent_id", "provider_execution_id"):
        op.alter_column("voice_sessions", name, existing_type=sa.String(current), type_=sa.String(target))


def upgrade():
    resize_identifiers(36, 128)


def downgrade():
    resize_identifiers(128, 36)
