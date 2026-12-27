import os
import socket
from threading import Thread
from time import monotonic, sleep

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from uvicorn import Config, Server

from app.ap_lab import app as lab_app, database
from app.db import Session, now
from app.main import app
from app.modules.ap import track_portals
from app.modules.ap_models import Operation
from app.modules.ap_transports import LabREST, PortalUnavailable
from app.modules.automation.application import complete, dispatch
from app.modules.identity.router import origin
from test_foundation import isolated_db, register  # noqa: F401

API = "/api/v1"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv("AP_LAB_DATABASE", str(tmp_path / "lab.sqlite"))
    monkeypatch.setenv("AP_LAB_SECRET", "controlled-fixture-secret-for-tests-only")
    with socket.socket() as bound:
        bound.bind(("127.0.0.1", 0))
        port = bound.getsockname()[1]
        monkeypatch.setenv("AP_LAB_ORIGIN", f"http://127.0.0.1:{port}")
        server = Server(Config(lab_app, log_level="error", lifespan="off"))
        thread = Thread(target=server.run, kwargs={"sockets": [bound]}, daemon=True)
        thread.start()
        until = monotonic() + 10
        try:
            while not server.started and thread.is_alive() and monotonic() < until:
                sleep(.025)
            assert server.started
            yield
        finally:
            server.should_exit = True
            thread.join(10)


def workflow(client, owner, mode):
    buyer = client.post(API + "/buyers", headers=owner, json={"name": "Test buyer"}).json()
    invoice = client.post(API + "/invoices", headers=owner, json={
        "number": "LAB-42", "buyer_id": buyer["id"], "issue_date": "2026-12-01", "total": "200.00",
    }).json()
    response = client.post(f"{API}/ap/workflows/{invoice['id']}?mode={mode}", headers=owner)
    assert response.status_code == 202, response.text
    dispatch(complete)
    run = client.get(API + "/ap/workflows", headers=owner).json()[0]
    assert run["status"] == "awaiting_approval"
    assert {"A01", "A02", "A03", "A05", "A09"} <= {trace["agent"] for trace in run["trace"]}
    return run


def approve(client, owner, run):
    path = f"{API}/ap/workflows/{run['id']}/decision"
    assert client.post(path, headers=owner, json={"decision": "approve", "version": 1}).status_code == 202
    assert client.post(path, headers=owner, json={"decision": "approve", "version": 1}).status_code == 409
    dispatch(complete)


def test_connection_status_distinguishes_setup_from_service_failure(isolated_db, lab, monkeypatch):  # noqa: F811
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "ap-connections-owner")

        def statuses():
            response = client.get(API + "/ap/connections", headers=owner)
            assert response.status_code == 200
            return {row["mode"]: row["status"] for row in response.json()}

        def expect_lab_status(status):
            assert statuses() == {"buyer_portal": "ready", "lab_rest": status, "lab_browser": status}

        expect_lab_status("ready")
        with monkeypatch.context() as patch:
            patch.delenv("AP_LAB_ORIGIN")
            expect_lab_status("not_configured")
        with monkeypatch.context() as patch:
            patch.setenv("AP_LAB_SECRET", "short")
            expect_lab_status("invalid_configuration")
        with monkeypatch.context() as patch:
            def offline(*args):
                raise PortalUnavailable("Could not get a response from the lab")

            patch.setattr(LabREST, "health", offline)
            expect_lab_status("unavailable")


@pytest.mark.parametrize("mode", ["lab_rest", "lab_browser"])
def test_lab_upload_and_poll(isolated_db, lab, mode):  # noqa: F811
    if mode == "lab_browser" and not os.getenv("AP_LAB_BROWSER_CHANNEL"):
        from pathlib import Path

        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            if not Path(playwright.chromium.executable_path).exists():
                pytest.skip("Install Playwright Chromium or set AP_LAB_BROWSER_CHANNEL")
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "ap-lab-owner")
        run = workflow(client, owner, mode)
        assert not client.get(API + "/ap/submissions", headers=owner).json()["items"]
        approve(client, owner, run)
        receipt, = client.get(API + "/ap/submissions", headers=owner).json()["items"]
        assert receipt["mode"] == mode and receipt["status"] == "pending"
        reference = receipt["external_reference"]
        with database() as db:
            remote = db.execute("SELECT contents, operation, org FROM receipts WHERE reference=?", (reference,)).fetchone()
        original = client.get(f"{API}/ap/submissions/{run['id']}/file", headers=owner).content
        assert original.startswith(b"%PDF-") and remote["contents"] == original
        # Replayed upload returns the same receipt, even after the initial lease elapsed.
        replay = LabREST().submit(remote["org"], remote["operation"], now() - 1, original, "application/pdf")
        assert replay.reference == reference
        review = client.post(f"{API}/ap/test-portal/{run['id']}/review", headers=owner, json={"status": "rejected"})
        assert review.status_code == 200, review.text
        track_portals()
        track_portals()
        final = client.get(API + "/ap/workflows", headers=owner).json()[0]
        assert final["status"] == "rejected" and final["dispute"]
        assert sum(step["agent"] == "A04" and step["outcome"] == "rejected" for step in final["trace"]) == 1


def test_lab_uncertain_send_and_expired_auth(isolated_db, lab, monkeypatch):  # noqa: F811
    original_submit = LabREST.submit

    def lost_response(self, *args):
        original_submit(self, *args)
        raise PortalUnavailable("Response lost after successful upload")

    monkeypatch.setattr(LabREST, "submit", lost_response)
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "ap-lab-owner")
        run = workflow(client, owner, "lab_rest")
        approve(client, owner, run)
        path = f"{API}/ap/workflows/{run['id']}"
        assert client.get(API + "/ap/workflows", headers=owner).json()[0]["status"] == "needs_verification"
        assert client.post(path + "/retry", headers=owner).status_code == 409
        assert client.post(path + "/verify", headers=owner).status_code == 409
        with Session.begin() as db:
            db.scalar(select(Operation)).lease_until = now() - 1
        with monkeypatch.context() as patch:
            def expired(self, org):
                token = jwt.encode({"sub": org, "aud": "payrecover-ap-lab", "exp": now() - 1}, self.secret, algorithm="HS256")
                return {"Authorization": "Bearer " + token}
            patch.setattr(LabREST, "auth", expired)
            assert client.post(path + "/verify", headers=owner).status_code == 503
        assert client.post(path + "/verify", headers=owner).json()["status"] == "submitted"
        with database() as db:
            assert db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0] == 1
