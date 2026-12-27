"""Verify the Buyer Portal invoice and receipt flows against isolated data."""
from datetime import date, timedelta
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
from test_live_buyer_payments import activate  # noqa: E402
from test_collections import buyer, invoice  # noqa: E402
from test_foundation import register, PASSWORD  # noqa: E402
from test_recovery import evidence_pdf  # noqa: E402

command.upgrade(Config("alembic.ini"), "head")
with TestClient(app, headers={"Origin": os.environ["FRONTEND_ORIGIN"]}) as client:
    owner = register(client, "invoice-ui")
    buyer_id = buyer(client, owner, "invoice-ui@buyer.example.com")
    customer = activate(client, owner, buyer_id, "invoice-ui@buyer.example.com")
    balances = client.get(f"/api/v1/buyer-payments/summary/{buyer_id}", headers=customer)
    balances.raise_for_status()
    due = date.fromisoformat(balances.json()["as_of"]) + timedelta(days=5)
    invoice_id = invoice(client, owner, buyer_id, "102", due)
    sent = client.post("/api/v1/buyer-mail/send", headers=owner, json={
        "request_id": str(uuid4()), "invoice_id": invoice_id, "recipient": buyer_id,
        "subject": "Invoice 102", "body": "Please review", "kind": "invoice"})
    assert sent.is_success, sent.text
app.mount("/", StaticFiles(directory=str(ROOT / "frontend" / "dist"), html=True))
server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8769, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()
for _ in range(100):
    if server.started:
        break
    time.sleep(.05)
assert server.started
output = backend / ".local" / "verification" / "buyer-invoices"
output.mkdir(parents=True, exist_ok=True)
try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width":1440,"height":1000})
        errors=[]
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto("http://127.0.0.1:8769/?buyer=")
        page.get_by_label("Sign-in email", exact=True).fill("invoice-ui@buyer.example.com")
        page.get_by_label("Password", exact=True).fill(PASSWORD)
        page.get_by_role("button", name="Sign in", exact=True).click()
        activity = page.get_by_role("dialog", name="New activity from your supplier")
        activity.get_by_role("button", name="Go to Messages").click()
        expect(page.get_by_role("heading", name="Messages", exact=True, level=1)).to_be_visible()
        with TestClient(app, headers={"Origin": os.environ["FRONTEND_ORIGIN"]}) as client:
            sent = client.post("/api/v1/buyer-payments/requests", headers=owner, json={
                "invoice_id": invoice_id, "message": "Please accept this test payment request.",
            })
            sent.raise_for_status()
        expect(activity.get_by_role("listitem").filter(has_text="Invoice 102")).to_be_visible(timeout=12000)
        assert activity.evaluate("(dialog) => getComputedStyle(dialog, '::backdrop').backdropFilter.includes('blur')")
        activity.get_by_role("button", name="Go to Payment requests").click()
        expect(page.get_by_role("heading", name="Payment requests", exact=True, level=1)).to_be_visible()
        page.get_by_role("navigation", name="Buyer portal").get_by_role("link", name="Overview", exact=True).click()
        expect(page.get_by_role("button", name="Pay / send receipt")).to_be_visible()
        expect(page.get_by_role("heading",name="Payment progress",exact=True)).to_be_visible()
        page.screenshot(path=str(output / "overview.png"), full_page=True)
        page.get_by_role("button", name="Pay / send receipt").click()
        dialog=page.get_by_role("dialog")
        expect(dialog.get_by_role("heading", name="Invoice 102", exact=True)).to_be_visible()
        dialog.get_by_role("button", name="Accept payment request", exact=True).click()
        expect(dialog.get_by_role("button", name="Send to supplier", exact=True)).to_be_enabled()
        with TestClient(app, headers={"Origin": os.environ["FRONTEND_ORIGIN"]}) as client:
            replies = client.get("/api/v1/buyer-mail/incoming", headers=owner).json()["items"]
            assert any(item["body"] == "I accepted the payment request for invoice 102." for item in replies)
        dialog.get_by_role("button", name="Promise to pay", exact=True).click()
        dialog.get_by_label("Payment date", exact=True).fill(due.isoformat())
        dialog.get_by_label("Amount in INR", exact=True).fill("500")
        dialog.get_by_role("button", name="Confirm promise", exact=True).click()
        expect(activity.get_by_text("Payment promise received for invoice 102", exact=True)).to_be_visible(timeout=12000)
        activity.get_by_role("button", name="Go to Messages").click()
        thread = page.locator(".bmsg-row-btn").filter(has_text="Inv 102")
        thread.click()
        confirmation = f"Thank you for your promise to pay INR 500.00 by {due} for invoice 102. We have recorded your commitment."
        expect(page.locator(".bmsg-bubble").filter(has_text=confirmation)).to_be_visible()
        page.get_by_role("navigation", name="Buyer portal").get_by_role("link", name="Overview", exact=True).click()
        page.get_by_role("button", name="Pay / send receipt").click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_label("Bank or UPI transaction reference").fill("UI-RECEIPT-102")
        dialog.get_by_label("Amount paid in INR").fill("500")
        dialog.get_by_label("Click to choose PDF, PNG, JPEG, or WebP", exact=False).set_input_files({
            "name": "receipt.pdf", "mimeType": "application/pdf", "buffer": evidence_pdf("SYNTHETIC RECEIPT INR 500.00"),
        })
        dialog.get_by_role("button", name="Send to supplier", exact=True).click()
        expect(dialog.get_by_text("Attachment shared with the supplier.",exact=True)).to_be_visible()
        expect(dialog.get_by_text("receipt.pdf",exact=True)).to_be_visible()
        dialog.get_by_role("button", name="Close payment details").click()
        for label in ["Invoices", "Messages", "Disputes", "Documents", "Contact settings", "Payment requests"]:
            page.get_by_role("navigation", name="Buyer portal").get_by_role("link", name=label).click()
            expect(page.get_by_role("heading",name=label,exact=True,level=1)).to_be_visible()
        page.set_viewport_size({"width":390,"height":844})
        page.get_by_role("navigation",name="Buyer portal").get_by_role("link",name="Overview",exact=True).click()
        expect(page.get_by_role("button",name="Pay / send receipt")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.screenshot(path=str(output / "mobile.png"), full_page=True)
        assert not errors, errors
        browser.close()
        print("Buyer invoice desktop/mobile and receipt upload checks passed.")
finally:
    server.should_exit=True
    engine.dispose()
