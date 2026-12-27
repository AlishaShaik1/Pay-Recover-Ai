from io import BytesIO
import os
import subprocess
import sys

from fastapi.testclient import TestClient
from PIL import Image
import pytest
import pymupdf
from sqlalchemy import select, text

from app import db
from app.main import app
from app.modules.ap import track_portals
from app.modules.ap_models import Approval, Operation
from app.modules.automation.application import complete, dispatch
from app.modules.identity.router import origin
from test_foundation import isolated_db, register  # noqa: F401, F811


@pytest.mark.parametrize("buyer_decision", ["accepted", "rejected"])
def test_ap_workflow_approval_receipt_and_dispute(isolated_db, buyer_decision):  # noqa: F811
    api = "/api/v1"
    base = api + "/ap"
    with TestClient(app, headers={"Origin": origin}) as client, BytesIO() as image:
        owner = register(client, "portal-owner")
        outsider = register(client, "portal-outsider")
        buyer = client.post(api + "/buyers", headers=owner,
                            json={"name": "Test customer", "email": "ap-recipient@example.com"}).json()
        with Image.new("RGB", (80, 60), "white") as source:
            source.save(image, format="PNG")
        invoice_source = {}
        if buyer_decision == "rejected":
            upload = client.post(api + "/invoice-documents", headers={**owner, "Content-Type": "image/png"},
                                 content=image.getvalue()).json()
            dispatch(complete)
            invoice_source["document_id"] = upload["id"]
        invoice = client.post(api + "/invoices?prepare_ap=true", headers=owner, json={
            "number": "AP-001", "buyer_id": buyer["id"], "issue_date": "2026-01-01",
            "total": "200.00", **invoice_source,
        })
        assert invoice.status_code == 201, invoice.text
        assert invoice.json()["ap_workflow"] is None  # Buyer has yet to activate their portal account.
        start = base + "/workflows/" + invoice.json()["id"]
        assert client.post(start, headers=owner).status_code == 409
        access_path = api + "/buyer-portal/access/" + buyer["id"]
        token = client.post(access_path, headers=owner).json()["token"]
        login = client.post(api + "/buyer-portal/accept", json={
            "email": "ap-recipient@example.com", "password": "synthetic-portal-password", "token": token,
        })
        assert login.status_code == 200
        buyer_auth = {"Authorization": "Bearer " + login.json()["access_token"]}
        created = client.post(start, headers=owner)
        assert created.status_code == 202
        workflow_id = created.json()["id"]
        queued = {"id": workflow_id, "status": "queued"}
        assert created.json() == client.post(start, headers=owner).json() == queued
        assert client.get(api + "/invoices", headers=owner).json()["items"][0]["ap_workflow"] == queued
        assert client.post(start, headers=outsider).status_code == 404
        decision = base + "/workflows/" + workflow_id + "/decision"
        portal = base + "/test-portal/" + workflow_id
        notifications = api + "/portal-notifications/workspace"
        assert client.get(notifications, headers=owner).json()["invoice_approvals"] == []
        dispatch(complete)
        row = client.get(base + "/workflows", headers=owner).json()[0]
        assert row["status"] == "awaiting_approval"
        assert client.get(notifications, headers=owner).json()["invoice_approvals"] == [{
            "workflow_id": workflow_id, "version": 1, "number": "AP-001", "buyer_name": "Test customer",
        }]
        assert client.get(notifications, headers=outsider).json()["invoice_approvals"] == []
        assert client.get(base + "/workflows", params={"workflow_id": workflow_id}, headers=owner).json() == [row]
        assert client.get(base + "/workflows", params={"workflow_id": workflow_id}, headers=outsider).json() == []
        detail = client.get(api + "/invoices/" + invoice.json()["id"], headers=owner).json()
        assert detail["ap_workflow"] == {"id": workflow_id, "status": "awaiting_approval"}
        assert row["receipt"] is None
        proposal_file = row["approval"]["proposal"]["document_id"]
        original = client.get(api + "/invoice-documents/" + proposal_file + "/download", headers=owner).content
        if invoice_source:
            assert original == image.getvalue()
        else:
            with pymupdf.open(stream=original, filetype="pdf") as pdf:
                pdf_text = pdf[0].get_text()
                assert "AP-001" in pdf_text and "Test customer" in pdf_text and "INR 200.00" in pdf_text
        assert client.get(portal + "/file", headers=owner).status_code == 404
        assert client.post(decision, headers=owner, json={"version": 2, "decision": "approve"}).status_code == 409
        assert client.post(decision, headers=outsider, json={"version": 1, "decision": "approve"}).status_code == 404
        with db.Session.begin() as session:
            session.scalar(select(Approval).where(Approval.workflow_id == workflow_id)).expires_at = 1
        assert client.get(notifications, headers=owner).json()["invoice_approvals"] == []
        assert client.post(decision, headers=owner, json={"version": 1, "decision": "approve"}).status_code == 409
        assert client.post(base + "/workflows/" + workflow_id + "/retry", headers=owner).status_code == 202
        dispatch(complete)
        assert client.get(notifications, headers=owner).json()["invoice_approvals"][0]["version"] == 2
        assert client.post(decision, headers=owner, json={"version": 2, "decision": "approve"}).status_code == 202
        assert client.get(notifications, headers=owner).json()["invoice_approvals"] == []
        assert client.post(decision, headers=owner, json={"version": 2, "decision": "approve"}).status_code == 409
        with db.Session.begin() as session:
            operation = session.scalar(select(Operation))
            operation.status = "running"
            operation.lease_until = 1
        dispatch(complete)
        assert client.get(base + "/workflows", headers=owner).json()[0]["status"] == "needs_verification"
        retry = base + "/workflows/" + workflow_id + "/retry"
        assert client.post(retry, headers=owner).status_code == 409
        assert client.post(base + "/workflows/" + workflow_id + "/verify", headers=owner).json()["status"] == "failed"
        assert client.post(retry, headers=owner).status_code == 202
        dispatch(complete)
        assert client.post(decision, headers=owner, json={"version": 3, "decision": "approve"}).status_code == 202
        database_url = db.engine.url
        if db.engine.dialect.name == "postgresql":
            with db.Session() as session:
                schema = session.scalar(text("SELECT current_schema()"))
                thread_id = session.execute(text("SELECT thread_id FROM checkpoints WHERE thread_id LIKE :suffix LIMIT 1"),
                                            {"suffix": f"%:{workflow_id}:3"}).scalar_one()
                before = session.execute(text("SELECT COUNT(*) FROM checkpoints WHERE thread_id=:thread"),
                                         {"thread": thread_id}).scalar_one()
            database_url = database_url.update_query_dict({"options": "-c search_path=" + schema})
        environment = {**os.environ, "DATABASE_URL": database_url.render_as_string(hide_password=False)}
        subprocess.run([sys.executable, "-c",
                        "from app.main import app; from app.modules.automation.application import complete, dispatch; dispatch(complete)"],
                       env=environment, check=True, timeout=30)
        if db.engine.dialect.name == "postgresql":
            with db.Session() as session:
                assert session.execute(text("SELECT COUNT(*) FROM checkpoints WHERE thread_id=:thread"),
                                       {"thread": thread_id}).scalar_one() > before
        dispatch(complete)
        assert client.get(portal + "/file", headers=owner).content == original
        assert client.get(portal + "/file", headers=outsider).status_code == 404
        assert client.post(portal + "/review", headers=owner, json={"status": "rejected"}).status_code == 403
        submissions = api + "/buyer-portal/inboxes/" + buyer["id"] + "/submissions"
        assert client.get(submissions, headers=owner).status_code == 404
        receipt = client.get(submissions, headers=buyer_auth).json()["items"][0]
        assert receipt["status"] == "pending"
        receipt_url = submissions + "/" + receipt["id"]
        assert client.get(receipt_url + "/document", headers=buyer_auth).content == original
        assert client.post(receipt_url + "/decision", headers=outsider, json={"status": "rejected"}).status_code == 404
        assert client.post(receipt_url + "/decision", headers=buyer_auth, json={
            "status": buyer_decision, "reason": "Purchase order mismatch" if buyer_decision == "rejected" else None,
        }).status_code == 200
        assert client.post(receipt_url + "/decision", headers=buyer_auth, json={"status": "accepted"}).status_code == 409
        track_portals()
        track_portals()
        result = client.get(base + "/workflows", headers=owner).json()[0]
        assert result["status"] == buyer_decision
        assert result["receipt"]["id"]
        assert bool(result["dispute"]) == (buyer_decision == "rejected")
        disputes = client.get(api + "/recovery/disputes", headers=owner).json()["items"]
        if buyer_decision == "rejected":
            recovery_case, = disputes
            evidence = client.get(api + "/recovery/disputes/" + recovery_case["id"], headers=owner).json()
            source, = evidence["sources"]
            assert source["reference"] == receipt["id"] and source["assertion"] == "Purchase order mismatch"
            assert source["category"] == "purchase_order"
        else:
            assert not disputes
        register_path = base + "/submissions"
        results = client.get(register_path, headers=owner, params={"search": "TEST CUSTOMER", "status": buyer_decision}).json()
        assert results["counts"] == {buyer_decision: 1}
        assert results["items"][0]["receipt_id"] == receipt["id"]
        assert results["items"][0]["reviewed_at"] is not None
        assert client.get(register_path, headers=owner, params={"status": "pending"}).json()["items"] == []
        assert client.get(register_path, headers=outsider).json()["items"] == []
        assert sum(run["agent"] == "A04" and run["outcome"] == buyer_decision for run in result["trace"]) == 1
        assert client.get(api + "/invoices/" + invoice.json()["id"], headers=owner).json()["outstanding"] == "200.00"
