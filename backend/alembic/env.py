from alembic import context

from app.db import Base, engine
from app.modules import ap_models  # noqa: F401
from app.modules import buyer_mail  # noqa: F401
from app.modules import buyer_payments_models  # noqa: F401
from app.modules import buyer_access  # noqa: F401
from app.modules import collections_models  # noqa: F401
from app.modules import recovery_models  # noqa: F401
from app.modules import voice_models  # noqa: F401
from app.modules.automation import models as automation_models  # noqa: F401
from app.modules.identity import models as identity_models  # noqa: F401
from app.modules.receivables import invoice_models  # noqa: F401
from app.modules.receivables import models as receivables_models  # noqa: F401


def include_object(obj, name, type_, reflected, compare_to):
    return type_ != "table" or name not in {
        "checkpoint_writes", "checkpoint_blobs", "checkpoints", "checkpoint_migrations", "recovery_legal_vectors",
    }


def compare_type(migration_context, inspected_column, metadata_column, inspected_type, metadata_type):
    # Revision 0021 widened these provider IDs on PostgreSQL. SQLite stores
    # longer strings in the existing columns without enforcing VARCHAR(36).
    if (migration_context.dialect.name == "sqlite" and metadata_column.table.name == "voice_sessions"
            and metadata_column.name in {"provider_agent_id", "provider_execution_id"}
            and getattr(inspected_type, "length", None) == 36 and getattr(metadata_type, "length", None) == 128):
        return False
    return None


if context.is_offline_mode():
    context.configure(url=engine.url, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata, include_object=include_object,
                          compare_type=compare_type)
        with context.begin_transaction():
            context.run_migrations()
