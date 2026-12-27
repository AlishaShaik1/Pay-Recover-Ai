"""Exercise real Phase 6 supplier/buyer screens against an isolated local database."""
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from uuid import uuid4

backend = Path(__file__).resolve().parents[2]
ROOT = backend.parent
sys.path[:0] = [str(backend), str(backend / "tests")]
os.chdir(backend)
scratch = tempfile.TemporaryDirectory(prefix="payrecover-phase6-")
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
if "--postgres" in sys.argv:
    os.environ["DATABASE_URL"] = os.environ["PAYRECOVER_TEST_POSTGRES_URL"]
else:
    os.environ["DATABASE_URL"] = "sqlite:///" + str(Path(scratch.name) / "verify.db").replace("\\", "/")
os.environ["DOCUMENT_STORAGE_DIR"] = str(Path(scratch.name) / "evidence")
os.environ["FRONTEND_ORIGIN"] = "http://127.0.0.1:8769"

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from playwright.sync_api import sync_playwright, expect  # noqa: E402
import uvicorn  # noqa: E402
from app.main import app  # noqa: E402
from app.db import engine  # noqa: E402
from app.modules.automation.application import complete, dispatch  # noqa: E402
from test_recovery_completion import setup_case  # noqa: E402
from test_recovery import evidence_pdf  # noqa: E402
from test_foundation import PASSWORD  # noqa: E402

command.upgrade(Config("alembic.ini"), "head")
with TestClient(app, headers={"Origin": os.environ["FRONTEND_ORIGIN"]}) as client:
    owner, _, customer, buyer_id, invoice_id, case_path = setup_case(client, "ui-phase6")
    shared = client.post("/api/v1/buyer-payments/requests", headers=owner, json={
        "invoice_id": invoice_id, "message": "Review invoice REC-FULL."})
    assert shared.is_success, shared.text

app.mount("/", StaticFiles(directory=str(ROOT / "frontend" / "dist"), html=True), name="ui-verification")
server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8769, log_level="warning"))
thread = threading.Thread(target=server.run, daemon=True)
thread.start()
for _ in range(100):
    if server.started:
        break
    time.sleep(.05)
assert server.started
output = backend / ".local" / "verification" / ("phase7" if "--postgres" in sys.argv else "phase6")
output.mkdir(parents=True, exist_ok=True)
try:
    with sync_playwright() as browser_api:
        browser = browser_api.chromium.launch(channel="chrome", headless=True)
        supplier = browser.new_page(viewport={"width": 1440, "height": 1000})
        supplier.set_default_timeout(12000)
        if "--postgres" in sys.argv:
            ready = supplier.request.get("http://127.0.0.1:8769/api/v1/ready")
            assert ready.ok and ready.json() == {"database": "ready", "broker": "ready"}
            print("API readiness passed for PostgreSQL and Redis.")
        errors = []
        supplier.on("pageerror", lambda error: errors.append(str(error)))
        supplier.goto("http://127.0.0.1:8769/?page=disputes&section=disputes")
        supplier.get_by_label("Email address", exact=True).fill("ui-phase6@example.com")
        supplier.get_by_label("Password", exact=True).fill(PASSWORD)
        supplier.get_by_role("button", name="Sign in", exact=True).click()
        due_alert = supplier.get_by_role("dialog", name="Unpaid invoices due")
        expect(due_alert).to_be_visible()
        due_alert.get_by_role("button", name="Dismiss", exact=True).click()
        supplier.get_by_role("button", name="Invoice REC-FULL", exact=True).click()
        supplier.get_by_role("button", name="Evidence & requests", exact=False).click()
        supplier.locator(".dc-check-item").filter(has_text="Purchase order").get_by_role("button", name="Request from buyer").click()
        expect(supplier.get_by_text("Document request delivered to the Buyer Portal.", exact=True)).to_be_visible()
        supplier.screenshot(path=str(output / "supplier-dispute.png"), full_page=True)

        buyer_context = browser.new_context(viewport={"width": 390, "height": 844})
        buyer_page = buyer_context.new_page()
        buyer_page.set_default_timeout(12000)
        activity_alert = buyer_page.get_by_role("dialog", name="New activity from your supplier")
        buyer_page.add_locator_handler(
            activity_alert, lambda: activity_alert.get_by_role("button", name="Review later").click(),
            no_wait_after=True,
        )
        buyer_page.on("pageerror", lambda error: errors.append(str(error)))
        buyer_page.goto("http://127.0.0.1:8769/?buyer=&view=documents")
        buyer_page.get_by_label("Sign-in email", exact=True).fill("ui-phase6@buyer.example.com")
        buyer_page.get_by_label("Password", exact=True).fill(PASSWORD)
        buyer_page.get_by_role("button", name="Sign in", exact=True).click()
        expect(buyer_page.get_by_role("heading", name="Documents requested by your supplier")).to_be_visible()
        buyer_page.get_by_label("Share a PDF or image", exact=False).set_input_files({
            "name": "purchase-order.pdf", "mimeType": "application/pdf", "buffer": evidence_pdf("PO-77 INR 180000.00")})
        buyer_page.get_by_role("button", name="Share document", exact=True).click()
        expect(buyer_page.get_by_text("File shared with your supplier for review.", exact=True)).to_be_visible()
        expect(buyer_page.get_by_text("Awaiting supplier review", exact=True)).to_be_visible()
        buyer_page.screenshot(path=str(output / "buyer-documents-mobile.png"), full_page=True)
        assert buyer_page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")

        if "--postgres" in sys.argv:
            from celery.contrib.testing.worker import start_worker
            from sqlalchemy import select
            from app.db import Session
            from app.modules.automation.models import Delivery
            from app.workers import celery, run_foundation_check
            from test_phase7 import BoundedWorker

            queue = "phase7-browser-" + uuid4().hex
            with start_worker(celery, pool="solo", queues=[queue], perform_ping_check=False, WorkController=BoundedWorker):
                dispatch(lambda event: run_foundation_check.apply_async(args=[event], queue=queue))
                deadline = time.monotonic() + 30
                while True:
                    with Session() as db:
                        if db.scalar(select(Delivery.event_id).where(Delivery.completed_at.is_(None)).limit(1)) is None:
                            break
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Buyer evidence job did not finish on Redis")
                    time.sleep(.1)
        else:
            dispatch(complete)
        supplier.reload()
        supplier.get_by_role("button", name="Invoice REC-FULL", exact=True).click()
        supplier.get_by_role("button", name="Evidence & requests", exact=False).click()
        expect(supplier.get_by_text("purchase-order.pdf", exact=True)).to_be_visible()
        file = supplier.locator("article.dc-ev-card").filter(has=supplier.get_by_text("purchase-order.pdf", exact=True))
        file.get_by_text("Review & verify document", exact=True).click()
        file.get_by_label("Document reference", exact=True).fill("PO-77")
        file.get_by_label("PO total", exact=True).fill("180000")
        file.get_by_label("Review note", exact=True).fill("Reviewed the buyer's PO reference, currency and total.")
        file.get_by_role("button", name="Save review", exact=True).click()
        expect(supplier.get_by_text("Evidence review saved.", exact=True)).to_be_visible()
        supplier.get_by_role("button", name="Overview & thread", exact=False).click()
        expect(supplier.get_by_text("Verified PO: invoice exceeds PO by INR 20000.00.", exact=True)).to_be_visible()
        supplier.get_by_role("button", name="Actions & timeline", exact=True).click()
        supplier.get_by_role("region", name="Invoice REC-FULL workspace").locator('select[name="kind"]').select_option("escalation")
        supplier.get_by_label("Internal note for reviewer", exact=True).fill("Review the PO mismatch and remaining evidence before escalation.")
        supplier.get_by_role("button", name="Request approval", exact=True).click()
        expect(supplier.get_by_text("Proposal sent for workspace approval.", exact=True)).to_be_visible()
        supplier.get_by_role("button", name="Open approvals", exact=True).click()
        supplier.get_by_role("button", name="REC-FULL", exact=False).click()
        supplier.get_by_label("Decision note", exact=True).fill("Approved for internal evidence review, not formal filing.")
        supplier.get_by_role("button", name="Save decision", exact=True).click()
        expect(supplier.get_by_text("Approval decision saved.", exact=True)).to_be_visible()
        with supplier.expect_download() as download:
            supplier.get_by_role("button", name="Download ZIP", exact=True).click()
        assert download.value.suggested_filename.endswith(".zip")
        download.value.save_as(str(output / "verified-evidence-package.zip"))
        supplier.get_by_role("link", name="Compliance Centre", exact=True).click()
        supplier.get_by_label("Guidance library source", exact=True).select_option("true")
        supplier.get_by_placeholder("Search e.g. delayed payment bank rate…").fill("delayed payment")
        supplier.get_by_role("button", name="Search", exact=True).click()
        expect(supplier.locator(".dc-legal-card").first).to_be_visible()
        supplier.set_viewport_size({"width": 390, "height": 844})
        supplier.screenshot(path=str(output / "compliance-mobile.png"), full_page=True)
        assert supplier.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        buyer_page.goto("http://127.0.0.1:8769/?buyer=&view=messages")
        buyer_page.get_by_role("button", name="Invoice assistant", exact=True).click()
        buyer_page.get_by_role("button", name="Start conversation").click()
        buyer_page.get_by_label("Your message", exact=True).fill("What is my balance?")
        buyer_page.get_by_role("button", name="Send", exact=True).click()
        expect(buyer_page.get_by_text("the outstanding balance is INR 200000.00", exact=False)).to_be_visible()
        buyer_page.get_by_label("Your message", exact=True).fill("Please call me back.")
        buyer_page.get_by_role("button", name="Send", exact=True).click()
        expect(buyer_page.get_by_text("I can pass on your callback request", exact=False)).to_be_visible()
        buyer_page.get_by_role("button", name="Share with supplier and end").click()
        expect(buyer_page.get_by_text("Follow-up queued for your supplier.", exact=True)).to_be_visible()
        supplier.goto("http://127.0.0.1:8769/?page=voice")
        supplier.locator(".voice-call summary").filter(has_text="REC-FULL").click()
        supplier.get_by_role("button", name="Mark callback completed").click()
        expect(supplier.get_by_text("Callback completed", exact=True)).to_be_visible()
        supplier.goto("http://127.0.0.1:8769/?page=invoices")
        supplier.get_by_role("button", name="Enter manually", exact=True).click()
        form = supplier.get_by_role("heading", name="Enter invoice", exact=True).locator("..")
        form.get_by_label("Buyer", exact=True).select_option(buyer_id)
        form.get_by_label("Invoice number").fill("AUTO-AP-001")
        form.get_by_label("Issue date").fill("2026-01-01")
        form.get_by_label("Total (INR)", exact=True).fill("5000")
        expect(form.get_by_role("checkbox", name="Prepare the Buyer Portal submission on save")).to_be_checked()
        form.get_by_role("button", name="Save verified invoice").click()
        record = supplier.locator(".inv-row").filter(has_text="AUTO-AP-001")
        expect(record.get_by_role("button", name="Start AP", exact=True)).to_have_count(0)
        expect(record.get_by_role("button", name="Workflow", exact=True)).to_be_visible()
        buyer_page.goto("http://127.0.0.1:8769/?buyer=&view=invoices")
        expect(buyer_page.get_by_text("No submitted invoices yet", exact=True)).to_be_visible()
        assert supplier.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        supplier.reload()
        supplier.get_by_role("button", name="Invoice register", exact=False).click()
        expect(record.get_by_role("button", name="Workflow", exact=True)).to_be_visible()
        dispatch(complete)
        with TestClient(app, headers={"Origin": os.environ["FRONTEND_ORIGIN"]}) as client:
            notices = client.get("/api/v1/portal-notifications/workspace", headers=owner)
            notices.raise_for_status()
            assert any(row["number"] == "AUTO-AP-001" for row in notices.json()["invoice_approvals"])
        approval = supplier.get_by_role("dialog", name="Invoice ready for approval")
        expect(approval.get_by_text("Invoice AUTO-AP-001", exact=True)).to_be_visible(timeout=15000)
        approval.get_by_role("button", name="Review in Agent Centre").click()
        expect(supplier.get_by_role("heading", name="Focused invoice workflow")).to_be_visible()
        pipeline = supplier.get_by_role("region", name="Invoice workflows pipeline")
        expect(pipeline.get_by_text("Invoice AUTO-AP-001", exact=True)).to_be_visible()
        supplier.get_by_role("button", name="Approve submission").click()
        expect(supplier.get_by_text("Approved · sending", exact=True)).to_be_visible()
        dispatch(complete)
        supplier.get_by_role("link", name="Submissions").click()
        expect(supplier.get_by_role("button", name="Invoice AUTO-AP-001", exact=True)).to_be_visible()
        expect(supplier.locator(".supplier-sidebar").get_by_text("AP Portal Centre", exact=True)).to_have_count(0)
        expect(supplier.get_by_role("link", name="Connections", exact=True)).to_have_count(0)
        buyer_page.goto("http://127.0.0.1:8769/?buyer=&view=invoices")
        new_invoice_alert = buyer_page.get_by_role("dialog", name="New invoice received!")
        expect(new_invoice_alert.get_by_text("Invoice AUTO-AP-001", exact=True)).to_be_visible(timeout=12000)
        new_invoice_alert.get_by_role("button", name="Go to Invoices").click()
        submitted = buyer_page.get_by_role("region", name="Submitted invoices", exact=True)
        expect(submitted.get_by_role("button", name="Invoice AUTO-AP-001", exact=True)).to_be_visible()
        print("PASS: automatic AP preparation on save, persisted workflow, approval gate and buyer delivery.")
        buyer_page.goto("http://127.0.0.1:8769/?buyer=")
        expect(buyer_page.get_by_role("heading", name="Payment overview")).to_be_visible()
        expect(buyer_page.get_by_role("heading", name="Paid to date")).to_be_visible()
        expect(buyer_page.get_by_role("heading", name="Closest due dates")).to_be_visible()
        expect(buyer_page.get_by_role("heading", name="Overdue invoices")).to_be_visible()
        assert buyer_page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        with TestClient(app, headers={"Origin": os.environ["FRONTEND_ORIGIN"]}) as client:
            path = f"/api/v1/buyer-payments/inboxes/{buyer_id}/{shared.json()['id']}"
            assert client.post(path + "/accept", headers=customer).is_success
            receipt = client.put(path + f"/evidence/{uuid4()}", headers={
                **customer, "Content-Type": "application/pdf", "X-File-Name": "sample-receipt.pdf",
                "X-Payment-Reference": "BROWSER-RECEIPT-1", "X-Payment-Amount-Minor": "500000",
            }, content=evidence_pdf("TEST RECEIPT INR 5000.00"))
            assert receipt.is_success, receipt.text
        balance_card = buyer_page.locator(".buyer-balance-card").filter(has_text="Outstanding")
        expect(balance_card.get_by_text("₹2,05,000.00", exact=True)).to_be_visible()
        collections_approval = supplier.locator("dialog.collections-approval-dialog")
        supplier.add_locator_handler(
            collections_approval,
            lambda: collections_approval.get_by_role("button", name="Review later", exact=True).click(),
            no_wait_after=True,
        )
        supplier.goto("http://127.0.0.1:8769/?page=collections&section=requests")
        request = supplier.locator(".col-row").filter(has_text="REC-FULL")
        request.get_by_role("button", name="Invoice REC-FULL", exact=True).click()
        request.get_by_role("button", name="Record verified payment").click()
        request.get_by_label("Date credited").fill("2026-01-01")
        request.get_by_role("button", name="Confirm & apply payment").click()
        expect(request.get_by_text("Payment recorded and balance updated. The buyer was notified.", exact=True)).to_be_visible()
        expect(request.locator(".col-amount-col strong")).to_have_text("₹1,95,000.00")
        expect(balance_card.get_by_text("₹2,00,000.00", exact=True)).to_be_visible()
        print("PASS: supplier recorded a verified receipt in place and the open buyer dashboard updated without reloading.")
        supplier.get_by_role("button", name="New payment request", exact=True).click()
        composer = supplier.get_by_role("region", name="New payment request")
        composer.get_by_role("combobox").select_option(invoice_id)
        composer.locator("textarea").fill("Please review the remaining balance.")
        composer.get_by_role("button", name="Send payment request", exact=True).click()
        expect(composer).to_have_count(0)
        buyer_page.goto("http://127.0.0.1:8769/?buyer=&view=payments")
        expect(buyer_page.get_by_text("Replaced by a newer request", exact=True)).to_be_visible()
        with TestClient(app, headers={"Origin": os.environ["FRONTEND_ORIGIN"]}) as client:
            requests = client.get(f"/api/v1/buyer-payments/inboxes/{buyer_id}", headers=customer).json()["items"]
            current, previous = [row for row in requests if row["number"] == "REC-FULL"]
            assert current["amount_minor"] == 19500000 and current["accepted_at"] is None
            assert previous["id"] == shared.json()["id"] and previous["evidence"]
        print("PASS: the follow-up reached the buyer for the remaining balance, and the original receipt stayed in history.")
        assert not errors, errors
        browser.close()
        print("PASS: buyer upload, supplier review, PO comparison, approval, ZIP, legal search, invoice assistant and supplier callback completion; mobile overflow and browser errors checked.")
finally:
    server.should_exit = True
    thread.join(timeout=10)
    engine.dispose()
    scratch.cleanup()
