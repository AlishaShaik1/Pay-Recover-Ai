from datetime import date
from uuid import uuid4

from fastapi.testclient import TestClient
import pymupdf
from sqlalchemy import update

from app.db import Session
from app.main import app
from app.modules.identity.models import Membership
from app.modules.identity.router import origin
from app.modules.receivables.invoice_models import Payment
from test_collections import buyer
from test_foundation import isolated_db, register  # noqa: F401
from test_live_buyer_payments import activate

API = "/api/v1"
BASE = API + "/recovery"


def evidence_pdf(text):
    with pymupdf.open() as doc:
        doc.new_page().insert_text((30, 45), text)
        return doc.tobytes()


def upload(client, headers, path, kind, text):
    contents = evidence_pdf(text)
    response = client.post(path + "/evidence", params={"filename": kind + ".pdf", "kind": kind},
                           headers={**headers, "Content-Type": "application/pdf"}, content=contents)
    assert response.status_code == 201, response.text
    return response.json()["id"], contents


def verify(client, headers, path, key, **facts):
    response = client.post(f"{path}/evidence/{key}/review", headers=headers,
                           json={"decision": "verified", "page": 1, "explanation": "Checked source page.", **facts})
    assert response.status_code == 200, response.text
    return response.json()


def propose(client, headers, path, kind, text="Review the recorded facts and evidence."):
    response = client.post(path + "/proposals", headers=headers,
                           json={"kind": kind, "request_id": str(uuid4()), "explanation": text})
    assert response.status_code == 201, response.text
    return BASE + "/approvals/" + response.json()["id"]


def test_dispute_evidence_compliance_report_and_verified_payment(isolated_db):  # noqa: F811
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "recovery-owner")
        outsider = register(client, "recovery-outsider")
        editor = register(client, "recovery-editor")
        org = client.get(API + "/auth/me", headers=owner).json()["organization"]["id"]
        editor_id = client.get(API + "/auth/me", headers=editor).json()["id"]
        with Session.begin() as db:
            db.execute(update(Membership).where(Membership.user_id == editor_id)
                       .values(organization_id=org, role="collector"))
        customer_id = buyer(client, owner, "recovery-buyer@example.com")
        customer = activate(client, owner, customer_id, "recovery-buyer@example.com")
        invoice = client.post(API + "/invoices", headers=owner, json={
            "buyer_id": customer_id, "number": "REC-01", "issue_date": "2025-08-01",
            "due_date": "2025-08-20", "total": "200000.00", "po_reference": "PO-77",
        })
        assert invoice.status_code == 201, invoice.text
        invoice_id = invoice.json()["id"]
        mail_id = str(uuid4())
        sent = client.post(API + "/buyer-mail/send", headers=owner, json={
            "request_id": mail_id, "invoice_id": invoice_id, "recipient": customer_id,
            "subject": "Invoice REC-01", "body": "Please review the invoice.", "kind": "invoice",
        })
        assert sent.status_code == 200, sent.text
        reply_path = API + f"/buyer-portal/inboxes/{customer_id}/{mail_id}/replies"
        reply = {"request_id": str(uuid4()), "body": "I dispute the incorrect amount. It exceeds the purchase order."}
        for _ in range(2):
            assert client.post(reply_path, headers=customer, json=reply).status_code == 201
        assert client.post(reply_path, headers=customer, json={**reply, "request_id": str(uuid4())}).status_code == 201
        case, = client.get(BASE + "/disputes", headers=owner).json()["items"]
        path = BASE + "/disputes/" + case["id"]
        initial = client.get(path, headers=owner).json()
        assert len(initial["sources"]) == 2 and all(row["channel"] == "portal" for row in initial["sources"])
        assert initial["findings"] == []
        assert set(initial["missing"]) == {"invoice", "purchase_order", "delivery"}
        assert {row["kind"] for row in initial["requests"]} == set(initial["missing"])
        assert client.get(path, headers=outsider).status_code == 404
        legacy = client.get(API + "/collections/activity?mode=portal&section=cases", headers=owner).json()["items"]
        assert all(client.post(API + f"/collections/cases/{row['id']}/resolve", headers=owner).status_code == 409
                   for row in legacy if row["kind"] == "dispute")

        stale = propose(client, owner, path, "escalation")
        assert client.get(stale + "/report", headers=owner).status_code == 409
        po, original = upload(client, owner, path, "purchase_order", "PO-77 - INR 180000")
        assert client.get(f"{path}/evidence/{po}", headers=owner).content == original
        assert client.get(f"{path}/evidence/{po}", headers=outsider).status_code == 404
        for invalid in ({"page": 5}, {"evidence_id": str(uuid4())}):
            response = client.post(f"{path}/evidence/{po}/review", headers=owner, json={
                "decision": "verified", "page": 1, "reference": "PO-77", "currency": "INR",
                "total": "180000", "explanation": "Checked source.", **invalid,
            })
            assert response.status_code == 422
        verify(client, owner, path, po, reference="PO-77", currency="INR", total="180000")
        delivery, _ = upload(client, owner, path, "delivery", "Delivered: REC-01 Accepted on 2025-08-03")
        verify(client, owner, path, delivery, reference="REC-01", document_date="2025-08-03", delivery_outcome="accepted")
        registration, _ = upload(client, owner, path, "registration", "Registered medium enterprise")
        verify(client, owner, path, registration, reference="UDYAM-test", classification="medium", document_date="2024-01-01")
        extra_po, _ = upload(client, owner, path, "purchase_order", "PO-77 - INR 170000")
        verify(client, owner, path, extra_po, reference="PO-77", currency="INR", total="170000")
        current = client.get(path, headers=owner).json()
        difference = next(item for item in current["findings"] if item["difference_minor"] == 2_000_000)
        assert po in difference["citations"] and "INR 20000.00" in difference["message"]
        assert any(item["code"] == "conflicting_records" for item in current["findings"])
        assert any(item["status"] == "ineligible" for item in current["compliance"]["flags"])
        assert current["compliance"]["interest_minor"] is None
        assert current["compliance"]["interest_status"] == "requires_review"
        assert {kind["kind"] for kind in current["requests"] if kind["fulfilled_at"]} == {"purchase_order", "delivery"}

        decision = {"decision": "approved", "explanation": "Approved for internal review."}
        assert client.post(stale + "/decision", headers=owner, json=decision).status_code == 409
        assert client.get(stale, headers=owner).json()["state"] == "stale"
        correction = client.post(path + "/proposals", headers=owner, json={
            "kind": "corrective_action", "request_id": str(uuid4()), "explanation": "Please review the proposed reply.",
            "buyer_message": "We will reconcile the totals with your purchase order.",
        })
        assert correction.status_code == 201, correction.text
        correction_path = BASE + "/approvals/" + correction.json()["id"]
        assert client.post(correction_path + "/send", headers=owner).status_code == 409
        assert client.post(correction_path + "/decision", headers=owner, json=decision).status_code == 200
        sent = client.post(correction_path + "/send", headers=owner)
        assert sent.status_code == 200, sent.text
        assert client.post(correction_path + "/send", headers=owner).json() == sent.json()
        inbox = client.get(API + f"/buyer-portal/inboxes/{customer_id}", headers=customer).json()["items"]
        assert sum(row["body"] == "We will reconcile the totals with your purchase order." for row in inbox) == 1

        with Session.begin() as db:
            payment = Payment(organization_id=org, buyer_id=customer_id, reference="BANK-PARTIAL",
                              received_date=date(2025, 8, 21), amount_minor=20_000_000, currency="INR")
            db.add(payment)
            db.flush()
            payment_id = payment.id
        allocations = API + f"/payments/{payment_id}/allocations"
        part = client.post(allocations, headers=owner, json={
            "invoice_id": invoice_id, "amount": "50000", "request_id": str(uuid4()),
        })
        assert part.status_code == 201, part.text

        report = propose(client, editor, path, "escalation")
        assert client.post(report + "/decision", headers=editor, json=decision).status_code == 403
        assert client.post(report + "/decision", headers=owner, json=decision).status_code == 200
        assert client.get(report + "/report", headers=outsider).status_code == 404
        pdf = client.get(report + "/report", headers=owner)
        assert pdf.status_code == 200, pdf.text
        with pymupdf.open(stream=pdf.content, filetype="pdf") as doc:
            text = "\n".join(page.get_text() for page in doc)
        for value in ("INR 150,000.00", "INR 50,000.00", "Evidence index", "Official sources", "BANK-PARTIAL"):
            assert value in text
        assert client.get(report + "/report?format=index", headers=owner).json()["case_id"] == case["id"]

        rest = client.post(allocations, headers=owner, json={
            "invoice_id": invoice_id, "amount": "150000", "request_id": str(uuid4()),
        })
        assert rest.status_code == 201, rest.text
        assert client.get(path, headers=owner).json()["status"] == "closed_paid"
        assert client.get(report + "/report", headers=owner).status_code == 409
        reversal = client.post(allocations + "/" + rest.json()["id"] + "/reversal", headers=owner,
                               json={"request_id": str(uuid4()), "reason": "Bank allocation reversed"})
        assert reversal.status_code == 201, reversal.text
        assert client.get(path, headers=owner).json()["status"] == "open"
        verified, _ = upload(client, owner, path, "resolution", "Buyer confirmed correction in writing")
        verify(client, owner, path, verified)
        close = propose(client, owner, path, "close")
        assert client.post(close + "/decision", headers=owner, json=decision).status_code == 200
        assert client.get(path, headers=owner).json()["status"] == "resolved"


def test_legal_search_uses_only_reviewed_public_sources(isolated_db):  # noqa: F811
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "recovery-legal")
        result = client.get(BASE + "/legal", headers=owner, params={"q": "interest RBI bank rate"}).json()
        assert result["index"] in ("local", "pgvector")
        assert "act-s16" in {row["id"] for row in result["items"]}
        assert all(row["url"].startswith("https://") and len(row["sha256"]) == 64 for row in result["items"])
        assert client.get(BASE + "/legal", headers=owner, params={"q": "QZ_unknown_*_REF"}).json()["items"] == []

