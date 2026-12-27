"""Record provider execution identity and destination for real calls."""

from alembic import op
import sqlalchemy as sa

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade():
    for name, size in (("provider_execution_id", 36), ("provider_agent_id", 36), ("dialed_phone", 16)):
        op.add_column("voice_sessions", sa.Column(name, sa.String(size), nullable=True))
    op.create_index("ix_voice_sessions_provider_execution_id", "voice_sessions", ["provider_execution_id"], unique=True)


def downgrade():
    if op.get_context().as_sql or op.get_bind().execute(sa.text(
        "SELECT 1 FROM voice_sessions WHERE mode = 'live' LIMIT 1"
    )).first():
        raise RuntimeError("Verify or retain existing live call records before dropping provider fields")
    op.drop_index("ix_voice_sessions_provider_execution_id", table_name="voice_sessions")
    for name in ("dialed_phone", "provider_agent_id", "provider_execution_id"):
        op.drop_column("voice_sessions", name)
