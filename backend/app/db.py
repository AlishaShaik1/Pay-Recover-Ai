import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

load_dotenv()
_backend_dir = Path(__file__).resolve().parent.parent
load_dotenv(_backend_dir / ".env")
load_dotenv(_backend_dir.parent / ".env")

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./payrecover.db")
engine = create_engine(DATABASE_URL, pool_pre_ping=True)
if engine.dialect.name == "sqlite":
    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

Session = sessionmaker(engine, expire_on_commit=False)
worker_workspace = ContextVar("worker_workspace", default=None)


@contextmanager
def processing_workspace(org):
    token = worker_workspace.set(org)
    try:
        yield
    finally:
        worker_workspace.reset(token)


def _apply_workspace(connection, org):
    connection.execute(text("SELECT set_config('payrecover.workspace', :org, true)"), {"org": org})


def bind_workspace(session, org):
    """Set the verified workspace for this request, including later transactions."""
    if session.get_bind().dialect.name == "postgresql":
        connection = session.connection()
        session.info["workspace"] = org
        _apply_workspace(connection, org)


@event.listens_for(Session, "after_begin")
def restore_workspace(session, transaction, connection):
    org = session.info.get("workspace") or worker_workspace.get()
    if org and connection.dialect.name == "postgresql":
        _apply_workspace(connection, org)


class Base(DeclarativeBase):
    pass


def new_id():
    return str(uuid4())


def now():
    return int(time.time())


def database():
    with Session() as session:
        yield session
