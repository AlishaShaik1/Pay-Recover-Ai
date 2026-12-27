from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.db import Session
from app.main import app
from app.modules.automation.models import Delivery, Event
from app.modules.identity.router import origin
from app.modules.recovery_models import RecoveryRun
from app.modules import recovery_agents as agents
from test_foundation import isolated_db, register  # noqa: F401
from test_collections import buyer
from test_live_buyer_payments import activate
from test_recovery import BASE, API, evidence_pdf, upload, verify, propose


def setup_case(client, tag):
    owner = register(client, tag)
    outsider = register(client, tag + "-other")
    customer_id = buyer(client, owner, tag + "@buyer.example.com")
    customer = activate(client, owner, customer_id, tag + "@buyer.example.com")
    invoice = client.post(API + "/invoices", headers=owner, json={
        "buyer_id": customer_id, "number": "REC-FULL", "issue_date": "2025-08-01",
        "due_date": "2025-08-20", "total": "200000", "po_reference": "PO-77"}).json()
    case = client.post(BASE + "/disputes", headers=owner, json={"invoice_id": invoice["id"],
        "request_id": str(uuid4()), "statement": "The billed amount exceeds the purchase order."})
    assert case.status_code == 201, case.text
    return owner, outsider, customer, customer_id, invoice["id"], BASE + "/disputes/" + case.json()["id"]


def execute_run(run_id):
    with Session() as db:
        run = db.get(RecoveryRun, run_id)
        event_id = db.scalar(select(Event.id).where(Event.job_id == run.job_id))
    assert agents.process(event_id)
    assert not agents.process(event_id)
    with Session() as db:
        run = db.get(RecoveryRun, run_id)
        return run.state, run.result


def test_buyer_evidence_exchange_permissions_dedupe_and_package(isolated_db):  # noqa: F811
    with TestClient(app, headers={"Origin": origin}) as client:
        owner, outsider, customer, customer_id, _, path = setup_case(client, "exchange")
        detail = client.get(path, headers=owner).json()
        req = next(row for row in detail["requests"] if row["kind"] == "purchase_order")
        endpoint = path + "/requests/" + req["id"] + "/send"
        assert client.post(endpoint, headers=outsider).status_code == 404
        sent = client.post(endpoint, headers=owner)
        assert sent.status_code == 200, sent.text
        assert client.post(endpoint, headers=owner).json() == sent.json()
        buyer_path = BASE + f"/buyer/{customer_id}/requests"
        assert client.get(buyer_path, headers=outsider).status_code == 404
        request, = client.get(buyer_path, headers=customer).json()["items"]
        assert request["id"] == req["id"]
        upload_path = buyer_path + "/" + req["id"] + "/upload?filename=PO-77.pdf"
        payload = evidence_pdf("PO-77 INR 180000.00")
        assert client.post(upload_path, headers={**outsider, "Content-Type": "application/pdf"}, content=payload).status_code == 404
        for _ in range(2):
            result = client.post(upload_path, headers={**customer, "Content-Type": "application/pdf"}, content=payload)
            assert result.status_code == 201, result.text
        files = client.get(buyer_path, headers=customer).json()["items"][0]["uploads"]
        assert len(files) == 1 and files[0]["status"] == "pending"
        assert client.get(path, headers=owner).json()["missing"] == detail["missing"]
        verify(client, owner, path, files[0]["id"], reference="PO-77", total="180000", currency="INR")
        assert client.get(buyer_path, headers=customer).json()["items"][0]["fulfilled_at"]
        proposal = propose(client, owner, path, "escalation")
        assert client.get(proposal + "/report?format=package", headers=owner).status_code == 409
        assert client.post(proposal + "/decision", headers=owner, json={"decision": "approved", "explanation": "Reviewed evidence for export"}).status_code == 200
        result = client.get(proposal + "/report?format=package", headers=owner)
        assert result.status_code == 200, result.text
        with ZipFile(BytesIO(result.content)) as package:
            assert "case-snapshot.json" in package.namelist()
            assert package.read("evidence/" + files[0]["id"] + ".pdf") == payload
        assert client.get(proposal + "/report?format=package", headers=outsider).status_code == 404


def test_saved_runs_extraction_quotes_and_wait_resume(isolated_db, monkeypatch):  # noqa: F811
    with TestClient(app, headers={"Origin": origin}) as client:
        owner, _, _, _, _, path = setup_case(client, "runs")
        initial = client.get(path, headers=owner).json()["runs"][0]
        state, result = execute_run(initial["id"])
        assert state == "waiting_evidence"
        assert [row["agent"] for row in result["trace"]] == ["A10", "A11", "A12"]
        po, _ = upload(client, owner, path, "purchase_order", "PO-77 INR 180000.00")
        body = {"request_id": str(uuid4()), "evidence_id": po, "provider_consent": True}
        queued = client.post(path + "/analyze", headers=owner, json=body)
        assert queued.status_code == 202, queued.text
        assert client.post(path + "/analyze", headers=owner, json=body).json() == queued.json()
        assert client.post(path + "/analyze", headers=owner, json={**body, "provider_consent": False}).status_code == 409
        def extraction(schema, instructions, data):
            fields = {key: {"value": None, "quote": None, "page": None} for key in agents.EvidenceFields.model_fields}
            fields["reference"] = {"value": "PO-77", "quote": "PO-77", "page": 1}
            fields["total"] = {"value": "180000.00", "quote": "180000.00", "page": 1}
            fields["currency"] = {"value": "USD", "quote": "imaginary source", "page": 1}
            return agents.EvidenceFields.model_validate(fields)
        monkeypatch.setattr(agents, "provider", extraction)
        state, result = execute_run(queued.json()["id"])
        assert state == "completed"
        assert result["fields"] == {"reference": "PO-77", "total": "180000.00"}
        assert "Rejected unsupported currency suggestion." in result["issues"]
        detail = client.get(path, headers=owner).json()
        file = next(row for row in detail["evidence"] if row["id"] == po)
        assert file["review_state"] == "pending"
        verify(client, owner, path, po, reference="PO-77", total="180000", currency="INR")
        with Session() as db:
            runs = db.scalars(select(RecoveryRun).where(RecoveryRun.case_id == detail["case_id"], RecoveryRun.state == "queued")).all()
        assert runs
        state, result = execute_run(runs[-1].id)
        assert any(row["difference_minor"] == 2000000 for row in result["snapshot"]["findings"])


def test_stale_and_failed_runs_do_not_apply_suggestions(isolated_db, monkeypatch):  # noqa: F811
    with TestClient(app, headers={"Origin": origin}) as client:
        owner, _, _, _, _, path = setup_case(client, "stale-run")
        queued = client.post(path + "/analyze", headers=owner, json={"request_id": str(uuid4())}).json()
        upload(client, owner, path, "purchase_order", "Changed evidence")
        assert execute_run(queued["id"])[0] == "stale"
        def invalid(*args):
            return agents.Assessment(observations=[{"message": "Invented observation", "citations": ["other-tenant-evidence"]}], proposed_reply="")
        monkeypatch.setattr(agents, "provider", invalid)
        queued = client.post(path + "/analyze", headers=owner, json={"request_id": str(uuid4()), "provider_consent": True}).json()
        state, result = execute_run(queued["id"])
        assert state == "failed" and "unknown citation" in result["error"]


def test_lost_lease_cannot_commit_old_result(isolated_db, monkeypatch):  # noqa: F811
    with TestClient(app, headers={"Origin": origin}) as client:
        owner, _, _, _, _, path = setup_case(client, "lease")
        run_id = client.post(path + "/analyze", headers=owner, json={"request_id": str(uuid4())}).json()["id"]
        with Session() as db:
            event_id = db.scalar(select(Event.id).where(Event.job_id == db.get(RecoveryRun, run_id).job_id))
        assess = agents.assess
        def interrupt(current, consent):
            with Session.begin() as db:
                db.get(Delivery, (event_id, agents.HANDLER)).attempts += 1
            return assess(current, consent)
        monkeypatch.setattr(agents, "assess", interrupt)
        assert not agents.process(event_id)
        with Session() as db:
            assert db.get(RecoveryRun, run_id).state == "running"
        monkeypatch.setattr(agents, "assess", assess)
        assert agents.process(event_id)


def test_real_email_import_provenance_and_unknown_sender(isolated_db):  # noqa: F811
    with TestClient(app, headers={"Origin": origin}) as client:
        owner, _, _, _, invoice_id, path = setup_case(client, "email")
        raw = ("From: email@buyer.example.com\r\nTo: supplier@example.com\r\nMessage-ID: <source-1@example.com>\r\n"
               "Subject: Delivery objection\r\nDate: Wed, 10 Dec 2025 10:00:00 +0530\r\n"
               "Content-Type: text/plain; charset=utf-8\r\n\r\nThe delivery is incomplete.").encode()
        endpoint = BASE + "/invoices/" + invoice_id + "/import-email"
        assert client.post(endpoint, headers=owner, content=raw).status_code == 422
        for _ in range(2):
            result = client.post(endpoint + "?confirmed_context=true", headers=owner, content=raw)
            assert result.status_code == 201, result.text
        detail = client.get(path, headers=owner).json()
        assert len([row for row in detail["sources"] if row["channel"] == "email"]) == 1
        message = next(row for row in detail["evidence"] if row["label"] == "buyer-message.eml")
        assert message["facts"]["message_id"] == "<source-1@example.com>"
        assert client.get(path + "/evidence/" + message["id"], headers=owner).content == raw
        assert client.post(endpoint + "?confirmed_context=true", headers=owner, content=raw.replace(b"email@buyer", b"unknown@buyer")).status_code == 422


def test_archive_integrity_and_page_anchored_retrieval(isolated_db):  # noqa: F811
    from app.modules.recovery_archive import entries, chunks
    archived = [row for row in entries() if row["status"] == "archived"]
    assert archived
    passages = chunks()
    assert passages and all(len(row["source_sha256"]) == 64 and "#page=" in row["url"] for row in passages)
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "archive")
        response = client.get(BASE + "/legal?originals=true&q=delayed%20payment", headers=owner)
        assert response.status_code == 200 and response.json()["items"]
        assert client.get(BASE + "/legal/archive/" + archived[0]["id"], headers=owner).content.startswith(b"%PDF-")
        assert client.get(BASE + "/legal/archive/unknown", headers=owner).status_code == 404


def test_ai_missing_key_is_visible(monkeypatch):
    monkeypatch.setattr(agents, "_groq_keys", lambda: [])
    with pytest.raises(ValueError, match="not configured"):
        agents.provider(agents.Assessment, "test", {})


def test_buyer_complaint_centre_lifecycle_and_privacy(isolated_db):  # noqa: F811
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "complaint-owner")
        outsider = register(client, "complaint-outsider")
        customer_id = buyer(client, owner, "complaint@buyer.example.com")
        customer = activate(client, owner, customer_id, "complaint@buyer.example.com")
        invoice = client.post(API + "/invoices", headers=owner, json={
            "buyer_id": customer_id, "number": "CMP-01", "issue_date": "2025-09-01",
            "due_date": "2025-09-20", "total": "150000", "po_reference": "PO-99"}).json()

        buyer_base = BASE + f"/buyer/{customer_id}"
        assert client.get(buyer_base + "/invoices", headers=outsider).status_code == 404
        inv_list = client.get(buyer_base + "/invoices", headers=customer).json()
        assert len(inv_list) == 1 and inv_list[0]["id"] == invoice["id"] and inv_list[0]["dispute_id"] is None

        req_id = str(uuid4())
        payload = {"invoice_id": invoice["id"], "request_id": req_id, "category": "tax",
                   "statement": "GST rate looks incorrect on this invoice."}
        created = client.post(buyer_base + "/disputes", headers=customer, json=payload)
        assert created.status_code == 201, created.text
        case_id = created.json()["id"]
        assert client.post(buyer_base + "/disputes", headers=customer, json=payload).json()["id"] == case_id
        assert client.post(buyer_base + "/disputes", headers=outsider, json=payload).status_code == 404

        # Add internal staff assertion that must NOT leak to buyer.
        assert client.post(BASE + "/disputes", headers=owner, json={
            "invoice_id": invoice["id"], "request_id": str(uuid4()),
            "statement": "INTERNAL STAFF NOTE: do not show to buyer."}).status_code == 201

        # Buyer follow-up (idempotent) + evidence upload & download.
        follow_id = str(uuid4())
        msg = client.post(f"{buyer_base}/disputes/{case_id}/messages", headers=customer,
                          json={"request_id": follow_id, "body": "Attaching PO copy for tax check."})
        assert msg.status_code == 201, msg.text
        assert client.post(f"{buyer_base}/disputes/{case_id}/messages", headers=customer,
                           json={"request_id": follow_id, "body": "Attaching PO copy for tax check."}).json() == msg.json()
        pdf_bytes = evidence_pdf("PO-99 tax terms")
        up = client.post(f"{buyer_base}/disputes/{case_id}/evidence?kind=purchase_order&filename=po99.pdf",
                         headers={**customer, "Content-Type": "application/pdf"}, content=pdf_bytes)
        assert up.status_code == 201, up.text
        ev_id = up.json()["id"]
        assert client.get(f"{buyer_base}/disputes/{case_id}/evidence/{ev_id}", headers=customer).content == pdf_bytes
        assert client.get(f"{buyer_base}/disputes/{case_id}/evidence/{ev_id}", headers=outsider).status_code == 404

        # Supplier approves & sends corrective reply; verify both portals sync it.
        case_path = BASE + "/disputes/" + case_id
        corr = client.post(case_path + "/proposals", headers=owner, json={
            "kind": "corrective_action", "request_id": str(uuid4()),
            "explanation": "Send revised tax breakdown.",
            "buyer_message": "We reviewed your GST note and will issue a corrected breakdown."})
        assert corr.status_code == 201, corr.text
        aid = corr.json()["id"]
        assert client.post(f"{BASE}/approvals/{aid}/decision", headers=owner,
                           json={"decision": "approved", "explanation": "Verified with tax team."}).status_code == 200
        assert client.post(f"{BASE}/approvals/{aid}/send", headers=owner).status_code == 200

        # Workbench list & detail include enriched counts + replies.
        listing = client.get(BASE + "/disputes", headers=owner).json()
        assert listing["counts"]["total"] == 1 and listing["counts"]["open"] == 1
        assert listing["items"][0]["pending_evidence"] == 1
        wb_detail = client.get(case_path, headers=owner).json()
        assert len(wb_detail["replies"]) == 1 and "corrected breakdown" in wb_detail["replies"][0]["body"]

        # Buyer list & detail show reply, hide internal staff note, no internal AI/runs fields.
        buyer_list = client.get(buyer_base + "/disputes", headers=customer).json()
        assert buyer_list["counts"]["open"] == 1 and buyer_list["items"][0]["supplier_replies"] == 1
        buyer_detail = client.get(f"{buyer_base}/disputes/{case_id}", headers=customer).json()
        assert "runs" not in buyer_detail and "compliance" not in buyer_detail
        thread_bodies = [item["body"] for item in buyer_detail["thread"]]
        assert any("GST rate looks incorrect" in text for text in thread_bodies)
        assert any("corrected breakdown" in text for text in thread_bodies)
        assert not any("INTERNAL STAFF NOTE" in text for text in thread_bodies)

        # Legal sources catalog and unfiltered invoice-options work for the workspace.
        sources = client.get(BASE + "/legal/sources", headers=owner)
        assert sources.status_code == 200 and len(sources.json()["items"]) >= 5
        all_opts = client.get(BASE + "/invoice-options", headers=owner)
        assert all_opts.status_code == 200 and len(all_opts.json()) == 1
        assert all_opts.json()[0]["dispute_id"] == case_id
        assert all_opts.json()[0]["dispute_status"] == "open"
        partial = client.get(BASE + "/invoice-options?q=CM", headers=owner)
        assert partial.status_code == 200 and len(partial.json()) == 1
