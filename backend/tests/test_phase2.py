from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
import sys
from urllib.error import HTTPError
from uuid import uuid4

import pymupdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app.db import Session
from app.main import app
from app.modules.automation import application
from app.modules.automation.application import complete, dispatch
from app.modules.identity.router import origin
from app.modules.receivables import document_text, extraction
from app.modules.receivables.invoice_models import RecoveryCase
from app.modules.receivables.phase2 import monitor_overdue
from test_foundation import isolated_db, register  # noqa: F401, F811

API = "/api/v1"


def test_purchase_order_preview_requires_matching_source_evidence(isolated_db, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-key")
    empty = {"value": None, "quote": None, "page": None}

    def proposal(pages, *, instructions):
        assert "purchase order number" in instructions
        assert "PURCHASE ORDER" in pages[0]
        fields = {key: empty for key in extraction.Proposal.model_fields}
        for key, value, quote in [
            ("number", "PO-404", "Purchase order number: PO-404"),
            ("currency", "INR", "Order total: INR 150.00"),
            ("total", "150.00", "Order total: INR 150.00"),
            ("issue_date", "2026-01-01", "Invented date"),
        ]:
            fields[key] = {"value": value, "quote": quote, "page": 1}
        return extraction.Proposal.model_validate(fields)

    monkeypatch.setattr(extraction, "request_proposal", proposal)
    with pymupdf.open() as pdf, TestClient(app, headers={"Origin": origin}) as client:
        page = pdf.new_page()
        page.insert_text((40, 40), "PURCHASE ORDER\nPurchase order number: PO-404\nOrder total: INR 150.00")
        owner = register(client, "purchase-order-preview")
        response = client.post(API + "/purchase-order-extraction",
                               headers={**owner, "Content-Type": "application/pdf"}, content=pdf.tobytes())
        assert response.status_code == 200
        assert response.json()["fields"] == {"number": "PO-404", "currency": "INR", "total": "150.00"}
        assert client.get(API + "/invoices", headers=owner).json()["items"] == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows OCR child process")
def test_native_ocr_crash_only_fails_one_document(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-key")
    results = iter([
        document_text.subprocess.CompletedProcess([], 0xC0000005, b""),
        document_text.subprocess.CompletedProcess([], 0, b'{"text":"Invoice after crash"}'),
    ])
    monkeypatch.setattr(document_text.subprocess, "run", lambda *args, **kwargs: next(results))
    with Image.new("RGB", (80, 60), "white") as image, BytesIO() as buf:
        image.save(buf, format="PNG")
        result = extraction.extract_document(buf.getvalue(), "image/png", True)
        assert result["analysis_error"]["code"] == "local_ocr_unavailable"
        assert result["rejected"] is False
        assert document_text.recognize_image(image) == "Invoice after crash"


def test_groq_permission_error_is_visible_and_draft_is_retryable(isolated_db, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-key")
    calls = []

    def denied(request, timeout):
        calls.append(request.full_url)
        response = {"error": {"code": "model_permission_blocked_project", "message": "PRIVATE PROVIDER TEXT"}}
        raise HTTPError(request.full_url, 403, "Forbidden", None, BytesIO(json.dumps(response).encode()))

    monkeypatch.setattr(extraction, "urlopen", denied)
    monkeypatch.setattr(document_text, "recognize_image", lambda image: "Bill To: Demo Ltd")
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "groq-permission-test")
        diagnostic = client.post(API + "/invoice-extraction/check", headers=owner)
        assert diagnostic.json()["ok"] is False
        assert diagnostic.json()["code"] == "groq_model_blocked_project"
        with Image.new("RGB", (80, 60), "white") as image, BytesIO() as buf:
            image.save(buf, format="PNG")
            upload = client.post(API + "/invoice-documents?use_vision=true",
                                 headers={**owner, "Content-Type": "image/png"}, content=buf.getvalue())
        assert upload.status_code == 202
        original_job_id = upload.json()["job_id"]
        dispatch(complete)
        path = API + "/invoice-documents/" + upload.json()["id"]
        draft = client.get(path, headers=owner).json()
        assert draft["status"] == "needs_review" and draft["invoice_id"] is None
        assert draft["extraction"]["analysis_error"]["http_status"] == 403
        assert draft["extraction"]["analysis_error"]["code"] == "groq_model_blocked_project"
        assert "Bill To: Demo Ltd" in draft["extraction"]["text"]
        assert draft["job"]["attempts"] == 1 and draft["job"]["finished_at"] is not None
        attention = client.get(API + "/invoice-documents?queue=attention", headers=owner).json()
        assert attention["counts"] == {"queued": 0, "needs_review": 0, "attention": 1}
        assert [item["id"] for item in attention["items"]] == [draft["id"]]
        assert client.get(API + "/invoice-documents?queue=needs_review", headers=owner).json()["items"] == []
        assert "PRIVATE PROVIDER TEXT" not in json.dumps(draft)
        assert client.get(API + "/jobs/" + original_job_id, headers=owner).json()["status"] == "failed"
        assert client.get(API + "/buyers", headers=owner).json()["total"] == 0
        assert len(calls) == 2
        retry = client.post(path + "/analyze", headers=owner)
        assert retry.status_code == 202 and retry.json()["job_id"] != original_job_id


def test_groq_text_request(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-key")
    empty = {"value": None, "quote": None, "page": None}
    output = {**dict.fromkeys(extraction.Proposal.model_fields, empty),
              "buyer": {"value": "Demo Ltd", "quote": "Bill To: Demo Ltd", "page": 1}}

    def mock_post(request, timeout):
        assert request.full_url == "https://api.groq.com/openai/v1/chat/completions"
        assert request.get_header("Authorization") == "Bearer synthetic-key"
        assert request.get_header("User-agent") == "PayRecover/0.1"
        payload = json.loads(request.data)
        assert payload["model"] == extraction.GROQ_MODEL
        assert payload["response_format"]["json_schema"]["strict"] is True
        assert json.loads(payload["messages"][1]["content"]) == pages
        assert "image_url" not in payload["messages"][1]["content"]
        return BytesIO(json.dumps({"choices": [{"finish_reason": "stop",
            "message": {"content": json.dumps(output)}}]}).encode())

    monkeypatch.setattr(extraction, "urlopen", mock_post)
    pages = ["Invoice No: TEST\nBill To: Demo Ltd"]
    proposal = extraction.request_proposal(pages)
    assert extraction.validate_proposal(proposal, pages)["fields"]["buyer"] == "Demo Ltd"
    assert "buyer" not in extraction.validate_proposal(proposal, ["Bill To: Other Ltd"])["fields"]


def test_groq_diagnostic_distinguishes_gateway_block(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-key")

    def blocked(request, timeout):
        raise HTTPError(request.full_url, 403, "Forbidden", None, BytesIO(b"error code: 1010"))

    monkeypatch.setattr(extraction, "urlopen", blocked)
    result = extraction.check_groq()
    assert result["ok"] is False
    assert result["http_status"] == 403
    assert result["code"] == "groq_gateway_blocked_client"


def test_rate_limited_draft_retries_after_provider_delay(isolated_db, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GROQ_API_KEY", "test-only")
    clock = application.now()
    monkeypatch.setattr(application, "now", lambda: clock)
    attempts = []
    delivered = []
    source_text = "Bill To: Repeat Customer Ltd\nTotal INR 125.00"
    monkeypatch.setattr(document_text, "recognize_image", lambda image: source_text)

    def model(pages):
        attempts.append(clock)
        if len(attempts) == 1:
            raise HTTPError("https://api.groq.com", 429, "Rate limit", {"Retry-After": "45"}, BytesIO())
        empty = extraction.Evidence(value=None, quote=None, page=None)
        return extraction.Proposal(**{
            **dict.fromkeys(extraction.Proposal.model_fields, empty),
            "buyer": extraction.Evidence(value="Repeat Customer Ltd", quote="Bill To: Repeat Customer Ltd", page=1),
        })

    monkeypatch.setattr(extraction, "request_proposal", model)

    def run(event_id):
        delivered.append(event_id)
        return complete(event_id)

    with TestClient(app, headers={"Origin": origin}) as client, BytesIO() as source:
        owner = register(client, "groq-rate-limit")
        with Image.new("RGB", (80, 60), "white") as image:
            image.save(source, format="PNG")
        upload = client.post(API + "/invoice-documents?use_vision=true",
                             headers={**owner, "Content-Type": "image/png"}, content=source.getvalue())
        assert upload.status_code == 202
        path = API + "/invoice-documents/" + upload.json()["id"]
        clock += 2
        dispatch(run)
        draft = client.get(path, headers=owner).json()
        assert draft["status"] == "queued"
        assert draft["extraction"]["analysis_error"]["retry_after_seconds"] == 45
        assert draft["job"]["retry_at"] == clock + 45
        queued = client.get(API + "/invoice-documents?queue=queued", headers=owner).json()
        assert queued["counts"] == {"queued": 1, "needs_review": 0, "attention": 0}
        clock += 44
        dispatch(complete)
        assert complete(delivered[0]) is False
        assert len(attempts) == 1
        clock += 1
        dispatch(complete)
        draft = client.get(path, headers=owner).json()
        assert draft["status"] == "needs_review"
        assert draft["job_id"] == upload.json()["job_id"]
        assert draft["extraction"]["fields"]["buyer"] == "Repeat Customer Ltd"
        assert client.get(API + "/buyers", headers=owner).json()["total"] == 1


def test_buyer_evidence_rejects_isolated_contact_token():
    empty = extraction.Evidence(value=None, quote=None, page=None)
    proposal = extraction.Proposal(**{
        **dict.fromkeys(extraction.Proposal.model_fields, empty),
        "buyer": extraction.Evidence(value="Vijay", quote="Buyer\nVijay", page=1),
    })
    assert "buyer" not in extraction.validate_proposal(proposal, ["Buyer\nVijay\tSeller's contact"])["fields"]
    proposal.buyer = extraction.Evidence(value="Acme", quote="Bill To: Acme", page=1)
    assert extraction.validate_proposal(proposal, ["Bill To: Acme"])["fields"]["buyer"] == "Acme"


def test_scanned_pdf_uses_local_ocr_then_adds_buyer(isolated_db, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GROQ_API_KEY", "test-only")
    with Image.new("RGB", (200, 100), "white") as image, BytesIO() as buf, pymupdf.open() as pdf:
        image.save(buf, format="PNG")
        page = pdf.new_page(width=200, height=100)
        page.insert_image(page.rect, stream=buf.getvalue())
        scanned = pdf.tobytes()
    ocr_text = "Invoice Number: SCAN-01\nBill To: New Customer Ltd\nTotal: USD 125.00"

    def read_image(image):
        assert image.width > 200
        return ocr_text

    def model(pages):
        assert pages == [ocr_text]
        empty = extraction.Evidence(value=None, quote=None, page=None)
        return extraction.Proposal(**{
            **dict.fromkeys(extraction.Proposal.model_fields, empty),
            "buyer": extraction.Evidence(value="New Customer Ltd", quote="Bill To: New Customer Ltd", page=1),
        })

    monkeypatch.setattr(document_text, "recognize_image", read_image)
    monkeypatch.setattr(extraction, "request_proposal", model)
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "phase-two-scanned-pdf")
        headers = {**owner, "Content-Type": "application/pdf"}
        upload = client.post(API + "/invoice-documents?use_vision=true", headers=headers, content=scanned)
        assert upload.status_code == 202
        dispatch(complete)
        path = API + "/invoice-documents/" + upload.json()["id"]
        draft = client.get(path, headers=owner).json()
        assert ocr_text in draft["extraction"]["text"]
        assert draft["invoice_id"] is None
        buyer_id = draft["extraction"]["suggested_buyer_id"]
        assert client.get(API + "/buyers/" + buyer_id, headers=owner).json()["name"] == "New Customer Ltd"
        assert client.post(path + "/analyze", headers=owner).status_code == 202
        dispatch(complete)
        assert client.get(API + "/buyers", headers=owner).json()["total"] == 1


def buyer(client, auth, name="Example Buyer"):
    return client.post(API + "/buyers", headers=auth, json={"name": name}).json()["id"]


def test_real_pdf_review_and_isolation(isolated_db, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("GROQ_API_KEY", "test-only")
    empty = {"value": None, "quote": None, "page": None}
    parsed = extraction.Proposal.model_validate({
        **dict.fromkeys(extraction.Proposal.model_fields, empty),
        "total": {"value": "200000.00", "quote": "Grand Total: INR 200,000.00", "page": 1},
        "currency": {"value": "INR", "quote": "Grand Total: INR 200,000.00", "page": 1},
        "buyer": {"value": "Example Buyer", "quote": "Bill To: Example Buyer", "page": 1},
    })
    def model(pages):
        assert "Bill To: Example Buyer" in pages[0]
        return parsed
    monkeypatch.setattr(extraction, "request_proposal", model)
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "phase-two-pdf")
        outsider = register(client, "phase-two-outsider")
        buyer_id = buyer(client, owner)
        with pymupdf.open() as pdf:
            page = pdf.new_page()
            page.insert_text((40, 50), "Invoice No: INV-101\nIssue Date: 2026-01-01\n"
                             "Bill To: Example Buyer\nGrand Total: INR 200,000.00")
            fixture = pdf.tobytes()
        headers = {**owner, "Content-Type": "application/pdf"}
        invalid = client.post(API + "/invoice-documents", headers=headers, content=b"not a pdf")
        assert invalid.status_code == 422
        upload = client.post(API + "/invoice-documents", headers=headers, content=fixture)
        assert upload.status_code == 202, upload.text
        doc_id = upload.json()["id"]
        stored = list(Path(tmp_path / "private-documents").glob("*/*"))
        assert len(stored) == 1 and stored[0].read_bytes() == fixture
        assert client.post(API + "/invoice-documents", headers=headers, content=fixture).json()["id"] == doc_id
        path = API + "/invoice-documents/" + doc_id
        assert client.get(path + "/download", headers=outsider).status_code == 404
        assert client.post(path + "/analyze", headers=outsider).status_code == 404
        analyzed = client.post(path + "/analyze", headers=owner)
        assert analyzed.status_code == 202
        assert analyzed.json()["job_id"] != upload.json()["job_id"]
        dispatch(complete)
        review = client.get(path, headers=owner).json()
        assert review["status"] == "needs_review"
        assert review["extraction"]["fields"]["total"] == "200000.00"
        assert review["extraction"]["evidence"]["total"][0]["page"] == 1
        assert review["extraction"]["suggested_buyer_id"] == buyer_id
        assert client.get(API + "/buyers", headers=owner).json()["total"] == 1
        assert client.get(API + "/invoices", headers=owner).json()["items"] == []
        result = client.post(API + "/invoices", headers=owner, json={
            "buyer_id": buyer_id, "number": "INV-101", "issue_date": "2026-01-01",
            "total": "200000.00", "document_id": doc_id, "po_reference": "PO-01", "po_total": "199999.99",
        })
        assert result.status_code == 201, result.text
        invoice_path = API + "/invoices/" + result.json()["id"]
        assert client.get(invoice_path, headers=owner).json()["documents"] == [doc_id]
        assert client.get(invoice_path, headers=owner).json()["po_total_matches"] is False
        assert client.get(invoice_path, headers=outsider).status_code == 404
        assert client.get(path + "/download", headers=owner).content == fixture
        assert client.get(API + "/dashboard/ageing", headers=owner).json()["buckets"]["unknown"] == "200000.00"
        with pymupdf.open() as pdf:
            pdf.new_page()
            scanned = pdf.tobytes()
        scanned_id = client.post(API + "/invoice-documents", headers=headers, content=scanned).json()["id"]
        dispatch(complete)
        fallback = client.get(API + "/invoice-documents/" + scanned_id, headers=owner).json()
        assert fallback["extraction"]["fields"] == {}
        assert fallback["extraction"]["issues"]
        assert client.post(API + "/invoice-documents/" + scanned_id + "/analyze", headers=owner).status_code == 202
        dispatch(complete)
        unreadable = client.get(API + "/invoice-documents/" + scanned_id, headers=owner).json()
        assert unreadable["extraction"]["analysis_error"]["code"] == "no_document_text"
        malformed = client.post(API + "/invoice-documents", headers=headers, content=b"%PDF-1.7\ninvalid")
        dispatch(complete)
        failed = client.get(API + "/invoice-documents/" + malformed.json()["id"], headers=owner).json()
        assert failed["status"] == "rejected"


def test_image_review_and_currency_balances(isolated_db, monkeypatch):  # noqa: F811
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "invoice-image")
        buyer_id = buyer(client, owner)
        for suffix, media in document_text.FORMATS.items():
            with BytesIO() as buf:
                Image.new("RGB", (80, 60), "white").save(buf, format=media)
                uploaded = client.post(API + "/invoice-documents", headers={**owner, "Content-Type": suffix},
                                       content=buf.getvalue())
                assert uploaded.status_code == 202, uploaded.text
                path = API + "/invoice-documents/" + uploaded.json()["id"]
                assert client.post(path + "/review", headers=owner).json()["status"] == "needs_review"
                assert client.get(path + "/download", headers=owner).headers["Content-Type"] == suffix
        persisted = client.post(API + "/invoices", headers=owner, json={
            "buyer_name": "Buyer from image", "number": "IMAGE-01", "issue_date": "2026-01-01",
            "total": "125.00", "document_id": uploaded.json()["id"],
        })
        assert persisted.status_code == 201, persisted.text
        buyer_path = API + "/buyers/" + persisted.json()["buyer_id"]
        assert client.get(buyer_path, headers=owner).json()["name"] == "Buyer from image"
        assert client.get(path, headers=owner).json()["status"] == "reviewed"
        dispatch(complete)
        assert client.get(path, headers=owner).json()["status"] == "reviewed"
        invoice = {"buyer_id": buyer_id, "number": "FX-01", "issue_date": "2026-01-01",
                   "due_date": "2026-01-31", "total": "1408.09", "currency": "USD"}
        assert client.post(API + "/invoices", headers=owner, json=invoice).status_code == 422
        response = client.post(API + "/invoices", headers=owner, json={
            **invoice, "inr_rate": "85.25", "rate_date": "2026-01-01", "rate_source": "Test reference",
        })
        assert response.status_code == 201, response.text
        assert response.json()["total_inr"] == "120039.67"
        invoice_id = response.json()["id"]
        csv_headers = {**owner, "Content-Type": "text/csv"}
        csv_data = ("buyer_id,reference,received_date,amount,currency\n"
                    f"{buyer_id},INR-PAY,2026-01-02,100,INR\n{buyer_id},USD-PAY,2026-01-02,100,USD\n")
        assert not client.post(API + "/imports/payments?confirm=true", headers=csv_headers,
                               content=csv_data).json()["errors"]
        payments = client.get(API + "/payments", headers=owner).json()["items"]
        for payment in payments:
            path = API + "/payments/" + payment["id"]
            matches = client.get(path + "/candidates", headers=owner).json()
            assert bool(matches) == (payment["currency"] == "USD")
            result = client.post(path + "/allocations", headers=owner, json={
                "invoice_id": invoice_id, "amount": "100.00", "request_id": str(uuid4()),
            })
            assert result.status_code == (201 if payment["currency"] == "USD" else 409)
        assert client.get(API + "/dashboard/ageing", headers=owner).json()["outstanding"] == "111639.67"
        summary = client.get(API + "/buyer-financials", params={"buyer_ids": buyer_id}, headers=owner)
        assert summary.json()[buyer_id] == {
            "bill_count": 1, "billed_inr": "120039.67", "received_inr": "8525.00", "outstanding_inr": "111514.67",
        }
        receipt_path = API + "/buyers/" + buyer_id + "/receipts"
        receipts = client.get(receipt_path, headers=owner).json()
        assert receipts["totals"] == {"INR": "100.00", "USD": "100.00"}
        assert {row["currency"]: row["unallocated"] for row in receipts["items"]} == {"INR": "100.00", "USD": "0.00"}
        assert next(row for row in receipts["items"] if row["currency"] == "USD")["allocations"] == [
            {"number": "FX-01", "amount": "100.00"},
        ]
        outsider = register(client, "buyer-receipts-outsider")
        assert client.get(receipt_path, headers=outsider).status_code == 404
        assert client.get(API + "/buyer-financials", params={"buyer_ids": buyer_id},
                          headers=outsider).json()[buyer_id]["bill_count"] == 0
        empty = {"value": None, "quote": None, "page": None}
        proposal = extraction.Proposal.model_validate({
            **dict.fromkeys(extraction.Proposal.model_fields, empty),
            "currency": {"value": "USD", "quote": "Total $45,935.00", "page": 1},
        })
        assert "currency" not in extraction.validate_proposal(proposal, ["Total $45,935.00"])["fields"]


def test_csv_partial_payment_and_ageing(isolated_db):  # noqa: F811
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "phase-two-csv")
        buyer_id = buyer(client, owner)
        csv_headers = {**owner, "Content-Type": "text/csv"}
        invoice_header = "buyer_id,number,issue_date,due_date,total\n"
        invoice_csv = invoice_header + f"{buyer_id},A1,2026-01-01,2026-01-31,200000.00\n"
        path = API + "/imports/invoices"
        invalid = client.post(path + "?confirm=true", headers=csv_headers, content=invoice_csv + "bad,row\n")
        assert invalid.json()["errors"]
        assert client.get(API + "/invoices", headers=owner).json()["items"] == []
        assert client.post(path, headers=csv_headers, content=invoice_csv).json()["accepted"] == 1
        assert client.post(path + "?confirm=true", headers=csv_headers, content=invoice_csv).json()["errors"] == []
        assert client.post(path, headers=csv_headers, content=invoice_csv).json()["errors"]
        payment_csv = f"buyer_id,reference,received_date,amount,invoice_number\n{buyer_id},BANK-01,2026-01-20,50000.00,A1\n"
        assert client.post(API + "/imports/payments?confirm=true", headers=csv_headers, content=payment_csv).json()["errors"] == []
        assert client.post(API + "/imports/payments", headers=csv_headers, content=payment_csv).json()["errors"]
        payment = client.get(API + "/payments", headers=owner).json()["items"][0]
        match_path = API + "/payments/" + payment["id"]
        match = client.get(match_path + "/candidates", headers=owner).json()[0]
        assert match["reference_match"] and match["outstanding"] == "200000.00"
        body = {"invoice_id": match["id"], "amount": "50000.00", "request_id": str(uuid4())}
        result = client.post(match_path + "/allocations", headers=owner, json=body)
        assert result.status_code == 201, result.text
        history = client.get(API + "/payments", headers=owner).json()
        payment_row = history["items"][0]
        assert (payment_row["amount"], payment_row["allocated"], payment_row["remaining"]) == ("50000.00", "50000.00", "0.00")
        entry = payment_row["allocations"][0]
        assert entry["id"] == result.json()["id"] and entry["allocated_at"]
        assert entry["invoice_total"] == "200000.00" and entry["invoice_outstanding"] == "150000.00"
        assert history["totals"] == [{"currency": "INR", "received": "50000.00",
                                     "allocated": "50000.00", "remaining": "0.00"}]
        assert client.post(match_path + "/allocations", headers=owner, json=body).json() == result.json()
        assert client.post(match_path + "/allocations", headers=owner, json={
            **body, "request_id": str(uuid4()),
        }).status_code == 409
        result = client.get(API + "/dashboard/ageing", headers=owner).json()
        assert result["outstanding"] == result["overdue"] == result["buyers"][buyer_id] == "150000.00"
        # Two independent payments compete for the same remaining invoice balance.
        more_csv = ("buyer_id,reference,received_date,amount\n"
                    f"{buyer_id},BANK-02,2026-01-20,100000.00\n"
                    f"{buyer_id},BANK-03,2026-01-20,100000.00\n")
        assert client.post(API + "/imports/payments?confirm=true", headers=csv_headers, content=more_csv).json()["errors"] == []
        unallocated = [row for row in client.get(API + "/payments", headers=owner).json()["items"]
                       if row["reference"] in {"BANK-02", "BANK-03"}]
        assert all(row["remaining"] == "100000.00" for row in unallocated)
        def allocate_remaining(row):
            return client.post(API + "/payments/" + row["id"] + "/allocations", headers=owner, json={
                "invoice_id": match["id"], "amount": "100000.00", "request_id": str(uuid4()),
            }).status_code
        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(allocate_remaining, unallocated)) == [201, 409]
        assert client.get(API + "/dashboard/ageing", headers=owner).json()["outstanding"] == "50000.00"


def test_reverse_and_reallocate_payment_with_immutable_history(isolated_db):  # noqa: F811
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "allocation-owner")
        outsider = register(client, "allocation-outsider")
        buyer_id = buyer(client, owner)
        invoice_ids = []
        for number in ("WRONG", "CORRECT"):
            saved = client.post(API + "/invoices", headers=owner, json={
                "buyer_id": buyer_id, "number": number, "total": "500.00",
                "issue_date": "2020-01-01", "due_date": "2020-01-31",
            })
            assert saved.status_code == 201, saved.text
            invoice_ids.append(saved.json()["id"])
        wrong, correct = invoice_ids
        monitor_overdue()
        imported = client.post(API + "/imports/payments?confirm=true",
                               headers={**owner, "Content-Type": "text/csv"},
                               content=f"buyer_id,reference,received_date,amount\n{buyer_id},BANK-FIX,2020-02-01,500.00\n")
        assert imported.json()["errors"] == []
        original_payment = client.get(API + "/payments", headers=owner).json()["items"][0]
        allocations = API + "/payments/" + original_payment["id"] + "/allocations"
        original_request = {"invoice_id": wrong, "amount": "500.00", "request_id": str(uuid4())}
        applied = client.post(allocations, headers=owner, json=original_request)
        assert applied.status_code == 201, applied.text
        with Session() as db:
            assert db.scalar(select(RecoveryCase.status).where(RecoveryCase.invoice_id == wrong)) == "closed_paid"

        reversal = f"{allocations}/{applied.json()['id']}/reversal"
        request = {"request_id": str(uuid4()), "reason": "  Applied to the wrong invoice  "}
        assert client.post(reversal, headers=outsider, json=request).status_code == 404
        assert client.post(reversal, headers=owner, json={**request, "reason": " "}).status_code == 422
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda _: client.post(reversal, headers=owner, json=request), range(2)))
        assert [reply.status_code for reply in responses] == [201, 201]
        assert responses[0].json() == responses[1].json()
        assert client.post(reversal, headers=owner, json={**request, "request_id": str(uuid4())}).status_code == 409

        current = client.get(API + "/payments", headers=owner).json()["items"][0]
        assert (current["amount"], current["allocated"], current["remaining"]) == ("500.00", "0.00", "500.00")
        original, = current["allocations"]
        assert original["id"] == applied.json()["id"] and original["amount"] == "500.00"
        assert original["reversal"] == {
            "id": responses[0].json()["id"], "amount": "500.00", "reason": "Applied to the wrong invoice",
            "reversed_by": client.get(API + "/auth/me", headers=owner).json()["id"],
            "reversed_by_name": "allocation-owner", "reversed_at": original["reversal"]["reversed_at"],
        }
        invoice = client.get(API + "/invoices/" + wrong, headers=owner).json()
        assert invoice["outstanding"] == "500.00" and invoice["allocations"] == []
        buyer_receipt, = client.get(f"{API}/buyers/{buyer_id}/receipts", headers=owner).json()["items"]
        assert buyer_receipt["allocations"] == [] and buyer_receipt["unallocated"] == "500.00"
        with Session() as db:
            assert db.scalar(select(RecoveryCase.status).where(RecoveryCase.invoice_id == wrong)) == "open"

        corrected = client.post(allocations, headers=owner, json={
            "invoice_id": correct, "amount": "500.00", "request_id": str(uuid4()),
        })
        assert corrected.status_code == 201, corrected.text
        assert client.post(allocations, headers=owner, json=original_request).json() == applied.json()
        assert client.post(reversal, headers=owner, json=request).json() == responses[0].json()
        history = client.get(API + "/payments", headers=owner).json()["items"][0]
        assert {item["id"] for item in history["allocations"]} == {applied.json()["id"], corrected.json()["id"]}
        assert history["remaining"] == "0.00"
        assert client.get(API + "/dashboard/ageing", headers=owner).json()["outstanding"] == "500.00"
