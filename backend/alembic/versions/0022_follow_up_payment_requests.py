"""Keep payment request history after a partial payment."""

from alembic import op
import sqlalchemy as sa

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None

TABLE = "buyer_payment_requests"
OLD_UNIQUE = "buyer_payment_requests_organization_id_invoice_id_key"
ACTIVE_INDEX = "uq_active_buyer_payment_request"


def change_sqlite(upgrading):
    # SQLite must replace the parent table while leaving receipt foreign keys intact.
    with op.get_context().autocommit_block():
        op.execute("PRAGMA foreign_keys=OFF")
        try:
            op.execute("BEGIN IMMEDIATE")
            if not upgrading:
                op.drop_index(ACTIVE_INDEX, table_name=TABLE)
            with op.batch_alter_table(TABLE, naming_convention={"uq": "%(table_name)s_%(column_0_N_name)s_key"}) as batch:
                if upgrading:
                    batch.drop_constraint(OLD_UNIQUE, type_="unique")
                    batch.add_column(sa.Column("superseded_at", sa.Integer(), nullable=True))
                else:
                    batch.drop_column("superseded_at")
                    batch.create_unique_constraint(OLD_UNIQUE, ["organization_id", "invoice_id"])
            if upgrading:
                create_active_index()
            op.execute("COMMIT")
        except Exception:
            op.execute("ROLLBACK")
            raise
        finally:
            op.execute("PRAGMA foreign_keys=ON")


def create_active_index():
    active = sa.text("superseded_at IS NULL")
    op.create_index(ACTIVE_INDEX, TABLE, ["organization_id", "invoice_id"], unique=True,
                    sqlite_where=active, postgresql_where=active)


def upgrade():
    if op.get_bind().dialect.name == "sqlite":
        change_sqlite(True)
    else:
        op.add_column(TABLE, sa.Column("superseded_at", sa.Integer(), nullable=True))
        op.drop_constraint(OLD_UNIQUE, TABLE, type_="unique")
        create_active_index()


def downgrade():
    if op.get_bind().dialect.name == "sqlite":
        change_sqlite(False)
    else:
        op.create_unique_constraint(OLD_UNIQUE, TABLE, ["organization_id", "invoice_id"])
        op.drop_index(ACTIVE_INDEX, table_name=TABLE)
        op.drop_column(TABLE, "superseded_at")
