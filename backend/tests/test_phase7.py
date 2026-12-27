"""Cross-service lifecycle against an isolated PostgreSQL schema and Redis queue."""
import os
import socket
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import date
from time import monotonic, sleep
from uuid import uuid4

import pytest
from celery.contrib.testing.worker import TestWorkController, start_worker
from fastapi.testclient import TestClient
from redis import Redis
from redis.exceptions import ConnectionError as RedisUnavailable
from redis.exceptions import TimeoutError as RedisTimeout
from sqlalchemy import event, select, text, update

from app.db import Session, database, worker_workspace
from app.modules.automation.application import dispatch
from app.modules.automation.models import Delivery
from app.modules.collections_service import collections_sweep
from app.modules.identity.router import origin
from app.workers import celery, run_foundation_check
from test_collections import API, approve, buyer, fixture, invoice, items, policy, sandbox_app
from test_foundation import isolated_db, register  # noqa: F401
from test_live_buyer_payments import activate
from test_recovery import BASE, evidence_pdf, propose, upload, verify


class BoundedWorker(TestWorkController):
    def ensure_started(self):
        assert self._on_started.wait(15), "Redis task consumer did not start within 15 seconds"


@pytest.fixture
def restricted_api(isolated_db):  # noqa: F811
    role = "p7_api_" + uuid4().hex
    with Session.begin() as db:
        schema = db.scalar(text("SELECT current_schema()"))
        db.execute(text(f"CREATE ROLE {role} NOLOGIN NOBYPASSRLS"))
        db.execute(text(f'GRANT USAGE ON SCHEMA "{schema}" TO {role}'))
        db.execute(text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA "{schema}" TO {role}'))
    # Exercise non-owner access for both HTTP requests and worker transactions.
    def enter_role(session, transaction, connection):
        connection.execute(text(f"SET LOCAL ROLE {role}"))

    def worker_role(session, transaction, connection):
        if worker_workspace.get():
            enter_role(session, transaction, connection)

    def scoped_database():
        with Session() as db:
            event.listen(db, "after_begin", enter_role)
            yield db

    sandbox_app.dependency_overrides[database] = scoped_database
    event.listen(Session, "after_begin", worker_role)
    try:
        yield
    finally:
        event.remove(Session, "after_begin", worker_role)
        del sandbox_app.dependency_overrides[database]
        with Session.begin() as db:
            db.execute(text(f"DROP OWNED BY {role}"))
            db.execute(text(f"DROP ROLE {role}"))


@pytest.mark.skipif(not (os.getenv("PAYRECOVER_TEST_POSTGRES_URL") and os.getenv("PAYRECOVER_TEST_REDIS_URL")),
                    reason="Requires isolated PostgreSQL and Redis")
def test_invoice_to_settlement_across_services(restricted_api, monkeypatch):
    queue = "phase7-" + uuid4().hex
    monkeypatch.setattr(celery.conf, "broker_url", os.environ["PAYRECOVER_TEST_REDIS_URL"])

    def publish(event_id):
        run_foundation_check.apply_async(args=[event_id, org], queue=queue)

    def worker():
        return start_worker(celery, pool="solo", queues=[queue], perform_ping_check=False,
                            shutdown_timeout=30, WorkController=BoundedWorker)

    with TestClient(sandbox_app, headers={"Origin": origin}) as client, ExitStack() as services:
        services.enter_context(worker())
        owner = register(client, "phase7-owner")
        org = client.get(API + "/auth/me", headers=owner).json()["organization"]["id"]
        outsider = register(client, "phase7-outsider")
        email = "phase7-buyer@example.com"
        buyer_id = buyer(client, owner, email)
        customer = activate(client, owner, buyer_id, email)
        pdf = evidence_pdf("Invoice P7-100 | Grand Total INR 1000.00")
        doc = client.post(API + "/invoice-documents", headers={**owner, "Content-Type": "application/pdf"}, content=pdf)
        assert doc.status_code == 202, doc.text
        document = doc.json()
        # Reserve an unused port without listening, to exercise a real refused
        # broker connection between the database claim and message publication.
        with socket.socket() as unavailable:
            unavailable.bind(("127.0.0.1", 0))
            with Redis(host="127.0.0.1", port=unavailable.getsockname()[1], socket_connect_timeout=1) as offline:
                with pytest.raises((RedisUnavailable, RedisTimeout)):
                    dispatch(lambda event: offline.lpush(queue, event))
        with Session.begin() as db:
            claimed = db.scalars(select(Delivery)).one()
            assert claimed.attempts == 1 and not claimed.completed_at
            assert run_foundation_check.run(claimed.event_id, str(uuid4())) is False
            # Advance the retry deadline without waiting three minutes.
            db.execute(update(Delivery).where(Delivery.event_id == claimed.event_id).values(next_attempt_at=0))
        def wait_for(path, predicate):
            deadline = monotonic() + 45
            while monotonic() < deadline:
                dispatch(publish)
                response = client.get(path, headers=owner)
                assert response.is_success, response.text
                if predicate(response.json()):
                    return response.json()
                sleep(.2)
            pytest.fail(f"Worker did not advance {path}")

        wait_for(API + "/jobs/" + document["job_id"], lambda row: row["status"] == "succeeded")
        extracted = client.get(API + "/invoice-documents/" + document["id"], headers=owner).json()
        assert extracted["status"] == "needs_review" and "INR 1000.00" in extracted["extraction"]["text"]
        key = invoice(client, owner, buyer_id, "P7-100", date(2025, 2, 1), document["id"])
        dashboard = API + "/dashboard/ageing"
        assert client.get(dashboard, headers=owner).json()["overdue"] == "1000.00"
        policy(client, owner)
        assert fixture(client, owner, email, "P7-100", "Please send the invoice copy.").is_success
        reply, = items(client, owner, "queue")
        assert approve(client, owner, reply).is_success
        collections_sweep()
        delivered, = items(client, owner, "sandbox")
        assert delivered["recipient"] == email
        reminder, = [task for task in items(client, owner, "queue") if task["kind"] == "reminder"]
        assert approve(client, owner, reminder).is_success
        created = client.post(API + "/ap/workflows/" + key, headers=owner)
        assert created.status_code == 202, created.text
        workflow = created.json()["id"]
        wait_for(API + "/ap/workflows", lambda rows: rows[0]["status"] == "awaiting_approval")
        services.close()
        services.enter_context(worker())
        approved = client.post(API + "/ap/workflows/" + workflow + "/decision", headers=owner,
                               json={"version": 1, "decision": "approve"})
        assert approved.status_code == 202
        receipt = wait_for(API + "/ap/submissions", lambda data: bool(data["items"]))["items"][0]
        decision = API + f"/buyer-portal/inboxes/{buyer_id}/submissions/{receipt['receipt_id']}/decision"
        assert client.post(decision, headers=customer, json={"status": "rejected", "reason": "PO total differs"}).is_success
        case = client.get(BASE + "/disputes", headers=owner).json()["items"][0]
        path = BASE + "/disputes/" + case["id"]
        po, _ = upload(client, owner, path, "purchase_order", "PO-7 INR 900.00")
        verify(client, owner, path, po, reference="PO-7", total="900", currency="INR")
        wait_for(path, lambda row: any(run["state"] in ("waiting_evidence", "completed") for run in row["runs"]))
        report = propose(client, owner, path, "escalation")
        assert client.get(report + "/report", headers=owner).status_code == 409
        assert client.post(report + "/decision", headers=owner, json={"decision":"approved","explanation":"Verified PO discrepancy"}).is_success
        assert client.get(report + "/report?format=package", headers=owner).content.startswith(b"PK")
        assert client.get(report + "/report", headers=outsider).status_code == 404
        csv = f"buyer_id,reference,received_date,amount,invoice_number\n{buyer_id},BANK-7,2025-03-01,1000.00,P7-100\n"
        imported = client.post(API + "/imports/payments?confirm=true", headers={**owner, "Content-Type":"text/csv"}, content=csv)
        assert imported.is_success and not imported.json()["errors"]
        payment = client.get(API + "/payments", headers=owner).json()["items"][0]
        def allocate(_):
            return client.post(API + f"/payments/{payment['id']}/allocations", headers=owner,
                               json={"invoice_id": key, "amount": "1000.00", "request_id": str(uuid4())}).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(allocate, range(2))) == [201, 409]
        assert client.get(path, headers=owner).json()["status"] == "closed_paid"
        assert client.get(report + "/report", headers=owner).status_code == 409
        assert client.get(dashboard, headers=owner).json()["outstanding"] == "0.00"
        collections_sweep()
        assert len(items(client, owner, "sandbox")) == 1
        blocked = next(task for task in items(client, owner, "queue") if task["id"] == reminder["id"])
        assert blocked["status"] == "blocked" and blocked["reason"] == "Invoice is paid."


@pytest.mark.skipif(not os.getenv("PAYRECOVER_TEST_POSTGRES_URL"), reason="Requires disposable PostgreSQL")
def test_pooled_connection_row_security(isolated_db):  # noqa: F811
    with TestClient(sandbox_app, headers={"Origin": origin}) as client:
        workspaces = []
        for tag in ("first", "second"):
            owner = register(client, "rls-" + tag)
            org = client.get(API + "/auth/me", headers=owner).json()["organization"]["id"]
            buyer_id = buyer(client, owner, tag + "@example.com")
            invoice(client, owner, buyer_id, tag, date(2025, 2, 1))
            workspaces.append(org)

    role = "p7_reader_" + uuid4().hex
    with Session() as db, db.get_bind().connect() as conn:
        schema = conn.scalar(text("SELECT current_schema()"))
        conn.execute(text(f"CREATE ROLE {role} NOLOGIN NOBYPASSRLS"))
        try:
            conn.execute(text(f'GRANT USAGE ON SCHEMA "{schema}" TO {role}'))
            conn.execute(text(f'GRANT SELECT ON invoices, invoice_items TO {role}'))
            conn.commit()
            for org in workspaces:
                with conn.begin():
                    conn.execute(text(f"SET LOCAL ROLE {role}"))
                    assert conn.scalar(text("SELECT count(*) FROM invoices")) == 0
                    conn.execute(text("SELECT set_config('payrecover.workspace', :org, true)"), {"org": org})
                    assert conn.scalars(text("SELECT organization_id FROM invoices")).all() == [org]
        finally:
            conn.rollback()
            conn.execute(text(f"DROP OWNED BY {role}"))
            conn.execute(text(f"DROP ROLE {role}"))
            conn.commit()
