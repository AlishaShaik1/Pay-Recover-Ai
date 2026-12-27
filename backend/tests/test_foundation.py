import logging
from pathlib import Path
import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, update
from sqlalchemy.schema import CreateSchema, DropSchema

from app import db
from app.main import app
from app.modules.automation import application
from app.modules.automation.models import Delivery, ProcessedEvent
from app.modules.identity import router as identity
from app.modules.identity.models import Membership

PREFIX = "/api/v1"
PASSWORD = "synthetic-password-2026"


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path / "private-documents"))
    monkeypatch.delenv("S3_ENDPOINT", raising=False)
    postgres_url = os.getenv("PAYRECOVER_TEST_POSTGRES_URL")
    controller = None
    if postgres_url:
        controller = create_engine(postgres_url)
        if controller.dialect.name != "postgresql":
            raise ValueError("PAYRECOVER_TEST_POSTGRES_URL must point to a PostgreSQL test database")
        schema = "payrecover_test_" + uuid4().hex
        with controller.begin() as connection:
            connection.execute(CreateSchema(schema))
        test_engine = create_engine(postgres_url, connect_args={"options": "-c search_path=" + schema})
    else:
        test_engine = create_engine(f"sqlite:///{tmp_path / 'phase1.db'}")
    monkeypatch.setattr(db, "engine", test_engine)
    db.Session.configure(bind=test_engine)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    try:
        command.upgrade(config, "head")
        yield
    finally:
        db.Session.configure(bind=application_engine)
        test_engine.dispose()
        if controller:
            with controller.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
            controller.dispose()


application_engine = db.engine


def register(client, tag):
    result = client.post(PREFIX + "/auth/register", json={
        "name": tag, "organization": tag + " Workshop",
        "email": tag + "@example.com", "password": PASSWORD,
    })
    assert result.status_code == 201, result.text
    return {"Authorization": "Bearer " + result.json()["access_token"]}


def test_polling_logs_keep_counts_and_show_errors(isolated_db, caplog):
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    route = "/portal-notifications/workspace"
    path = PREFIX + route
    with TestClient(app, headers={"Origin": identity.origin}) as client:
        headers = register(client, "poll-logger")
        assert logging.getLogger("uvicorn.access").disabled
        for _ in range(3):
            response = client.get(path, headers=headers)
            assert response.status_code == 200
            assert response.headers["X-Request-ID"]
        assert client.get(path).status_code == 401

    entries = [record.getMessage() for record in caplog.records if route in record.getMessage()]
    assert len(entries) == 2
    assert "status=401" in entries[0] and "request_id=" in entries[0]
    assert "status=200 requests=3 (poll summary)" in entries[1]


def test_session_rotation_and_logout(isolated_db):
    with TestClient(app, headers={"Origin": identity.origin}) as client:
        assert client.get("/ready").status_code == 200
        auth = register(client, "alice")
        assert client.get(PREFIX + "/auth/me", headers=auth).json()["role"] == "owner"
        original = client.cookies.get(identity.cookie)
        refreshed = client.post(PREFIX + "/auth/refresh")
        assert refreshed.status_code == 200
        rotated = client.cookies.get(identity.cookie)
        assert rotated != original
        with TestClient(app, headers={"Origin": identity.origin}) as stale:
            stale.cookies.set(identity.cookie, original)
            assert stale.post(PREFIX + "/auth/refresh").status_code == 401
        assert client.post(PREFIX + "/auth/logout", headers={"Origin": "https://example.com"}).status_code == 403
        assert client.post(PREFIX + "/auth/logout").status_code == 204
        assert client.get(PREFIX + "/auth/me", headers=auth).status_code == 401
        assert client.post(PREFIX + "/auth/login", json={
            "email": "alice@example.com", "password": PASSWORD,
        }).status_code == 200


def test_buyers_settings_and_tenant_isolation(isolated_db):
    with TestClient(app, headers={"Origin": identity.origin}) as one, TestClient(app, headers={"Origin": identity.origin}) as two:
        owner = register(one, "owner")
        other = register(two, "other")
        profile = one.get(PREFIX + "/auth/me", headers=owner).json()
        org = profile["organization"]["id"]
        assert two.get(PREFIX + "/buyers", headers={**other, "X-Organization-ID": org}).status_code == 403
        created = one.post(PREFIX + "/buyers", headers=owner, json={"name": "Synthetic Buyer"})
        assert created.status_code == 201, created.text
        path = PREFIX + "/buyers/" + created.json()["id"]
        assert two.get(path, headers=other).status_code == 404
        assert two.patch(path, headers=other, json={"name": "Other buyer"}).status_code == 404
        assert two.delete(path, headers=other).status_code == 404
        assert two.get(PREFIX + "/buyers", headers=other).json()["total"] == 0
        assert one.patch(path, headers=owner, json={"name": "Updated Buyer", "payment_terms_days": 45}).json()["payment_terms_days"] == 45
        assert one.get(PREFIX + "/dashboard/summary", headers=owner).json() == {"buyers": 1}
        assert one.patch(PREFIX + "/organizations/current", headers=owner, json={
            "name": "Renamed Workshop", "timezone": "Asia/Kolkata",
        }).json()["name"] == "Renamed Workshop"
        with db.Session.begin() as session:
            session.execute(update(Membership).where(Membership.organization_id == org).values(role="viewer"))
        assert one.delete(path, headers=owner).status_code == 403
        with db.Session.begin() as session:
            session.execute(update(Membership).where(Membership.organization_id == org).values(role="owner"))
        assert one.delete(path, headers=owner).status_code == 204
        assert one.get(path, headers=owner).status_code == 404


def test_outbox_survives_lost_delivery_and_duplicate_execution(isolated_db, monkeypatch):
    with TestClient(app, headers={"Origin": identity.origin}) as one, TestClient(app, headers={"Origin": identity.origin}) as two:
        owner = register(one, "jobs")
        other = register(two, "another")
        created = one.post(PREFIX + "/jobs/foundation-check", headers=owner)
        assert created.status_code == 202, created.text
        path = PREFIX + "/jobs/" + created.json()["id"]
        assert two.get(path, headers=other).status_code == 404
        publications = []
        application.dispatch(publications.append)
        assert len(publications) == 1
        assert one.get(path, headers=owner).json()["status"] == "queued"
        after_lease = db.now() + 31
        monkeypatch.setattr(application, "now", lambda: after_lease)
        application.dispatch(publications.append)
        assert publications == [publications[0]] * 2
        assert application.complete(publications[0])
        assert not application.complete(publications[1])
        assert one.get(path, headers=owner).json()["status"] == "succeeded"
        with db.Session() as session:
            assert len(session.scalars(select(ProcessedEvent)).all()) == 1
            assert session.scalar(select(Delivery)).attempts == 2
