"""Initialize the native LangGraph PostgreSQL checkpoint schema."""
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

CHECKPOINT_TABLES = ("checkpoint_writes", "checkpoint_blobs", "checkpoints", "checkpoint_migrations")


def upgrade():
    context = op.get_context()
    if context.dialect.name != "postgresql":
        return

    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg.rows import dict_row

    # LangGraph owns this schema, including concurrently built indexes.
    with context.autocommit_block():
        if context.as_sql:
            for version, migration in enumerate(PostgresSaver.MIGRATIONS):
                op.execute(migration)
                op.execute(f"INSERT INTO checkpoint_migrations (v) VALUES ({version}) ON CONFLICT DO NOTHING")
            return
        connection = op.get_bind().connection.driver_connection
        row_factory = connection.row_factory
        connection.row_factory = dict_row
        try:
            PostgresSaver(connection).setup()
        finally:
            connection.row_factory = row_factory


def downgrade():
    if op.get_context().dialect.name == "postgresql":
        for table in CHECKPOINT_TABLES:
            op.drop_table(table)
