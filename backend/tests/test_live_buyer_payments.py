from datetime import date, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import update

from app.db import Session
from app.main import app
from app.modules.buyer_access import BuyerAccess
from app.modules.buyer_due import send_due_updates
from app.modules.buyer_payments import payment_cursor
from app.modules.collections_service import ingest_portal_message, recover_portal_messages
from app.modules.identity.router import origin
from app.modules.receivables.invoice_models import Invoice
from app.modules.receipt_matching import reconcile_receipts
from test_collections import buyer, invoice
from test_foundation import PASSWORD, isolated_db, register  # noqa: F401

API = "/api/v1"
LIVE = API + "/buyer-payments"


def activate(client, owner, buyer_id, email):
    invitation = client.post(API + "/buyer-portal/access/" + buyer_id, headers=owner)
    assert invitation.status_code == 200, invitation.text
    response = client.post(API + "/buyer-portal/accept", json={
        "email": email, "password": PASSWORD, "token": invitation.json()["token"],
    })
    assert response.status_code == 200, response.text
    return {"Authorization": "Bearer " + response.json()["access_token"]}


def test_due_automation_and_buyer_summary(isolated_db):  # noqa: F811
    due = date(2026, 12, 20)
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "due-owner")
        org = client.get(API + "/auth/me", headers=owner).json()["organization"]["id"]
        buyer_id = buyer(client, owner, "due-buyer@example.com")
        customer = activate(client, owner, buyer_id, "due-buyer@example.com")
        other_id = buyer(client, owner, "unrelated-buyer@example.com")
        other = activate(client, owner, other_id, "unrelated-buyer@example.com")
        partial = invoice(client, owner, buyer_id, "DUE-20", due)
        paid = invoice(client, owner, buyer_id, "ALREADY-PAID", due)
        invoice(client, owner, buyer_id, "UNSHARED", due)
        for invoice_id in (partial, paid):
            delivery = client.post(API + "/buyer-mail/send", headers=owner, json={
                "request_id": str(uuid4()), "invoice_id": invoice_id, "recipient": buyer_id,
                "subject": "Invoice shared", "body": "Here is your invoice.", "kind": "invoice",
            })
            assert delivery.is_success, delivery.text
        with Session.begin() as db:
            db.execute(update(Invoice).where(Invoice.id == partial).values(paid_minor=30000))
            db.execute(update(Invoice).where(Invoice.id == paid).values(paid_minor=100000))

        inbox = API + "/buyer-portal/inboxes/" + buyer_id
        requests = LIVE + "/inboxes/" + buyer_id
        summary = LIVE + "/summary/" + buyer_id
        assert client.get(summary, headers=other).status_code == 404
        balance_summary = client.get(summary, headers=customer).json()
        local_day = date.fromisoformat(balance_summary["as_of"])
        assert balance_summary["totals"][0] == {
            "currency": "INR", "billed_minor": 200000, "paid_minor": 130000, "balance_minor": 70000,
            # Eligibility buckets follow the workspace date, separate from the simulated sweep dates.
            "overdue_minor": 70000 if local_day > due else 0,
            "due_soon_minor": 70000 if due - timedelta(days=5) <= local_day <= due else 0,
        }
        with Session.begin() as db:
            send_due_updates(db, org, due - timedelta(days=6))
        assert len(client.get(inbox, headers=customer).json()["items"]) == 2
        for day in (due - timedelta(days=5), due - timedelta(days=5), due):
            with Session.begin() as db:
                send_due_updates(db, org, day)
        reminders = [message for message in client.get(inbox, headers=customer).json()["items"]
                     if message["kind"] == "due_soon"]
        assert len(reminders) == 1
        assert "in 5 days" in reminders[0]["subject"] and "700.00" in reminders[0]["body"]
        assert client.get(requests, headers=customer).json()["items"] == []
        for _ in range(2):
            with Session.begin() as db:
                send_due_updates(db, org, due + timedelta(days=1))
        request, = client.get(requests, headers=customer).json()["items"]
        assert (request["number"], request["amount_minor"]) == ("DUE-20", 70000)


def test_due_alerts_and_invoice_register_show_unpaid_due_invoices_in_the_workspace(isolated_db, monkeypatch):  # noqa: F811
    day = date(2026, 12, 20)
    monkeypatch.setattr("app.modules.buyer_payments.today", lambda db, org: day)
    monkeypatch.setattr("app.modules.receivables.phase2.today", lambda db, org: day)
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "overdue-owner")
        other = register(client, "overdue-other-workspace")
        org = client.get(API + "/auth/me", headers=owner).json()["organization"]["id"]
        buyer_id = buyer(client, owner, "overdue-buyer@example.com")
        customer = activate(client, owner, buyer_id, "overdue-buyer@example.com")
        past_due = day - timedelta(days=1)
        partial = invoice(client, owner, buyer_id, "PART-PAID", past_due)
        paid = invoice(client, owner, buyer_id, "FULLY-PAID", past_due)
        due_today = invoice(client, owner, buyer_id, "DUE-TODAY", day)
        invoice(client, owner, buyer_id, "FUTURE", day + timedelta(days=2))
        with Session.begin() as db:
            db.execute(update(Invoice).where(Invoice.id == partial).values(paid_minor=30000))
            db.execute(update(Invoice).where(Invoice.id == paid).values(paid_minor=100000))

        alerts = LIVE + "/due-alerts"
        result = client.get(alerts, headers=owner)
        assert result.is_success, result.text
        assert result.json()["as_of"] == day.isoformat()
        today_row, overdue_row = result.json()["items"]
        assert (today_row["id"], today_row["due_date"]) == (due_today, day.isoformat())
        assert (overdue_row["id"], overdue_row["due_date"], overdue_row["balance_minor"]) == (
            partial, past_due.isoformat(), 70000,
        )
        assert overdue_row["buyer_name"] == "overdue-buyer"
        assert client.get(alerts, headers=other).json()["items"] == []
        assert client.get(alerts, headers=customer).status_code == 403
        register_page = client.get(API + "/invoices?status=due", headers=owner).json()
        assert register_page["as_of"] == day.isoformat()
        assert {row["id"] for row in register_page["items"]} == {partial, due_today}
        past_due_page = client.get(API + "/invoices?status=overdue", headers=owner).json()
        assert [row["id"] for row in past_due_page["items"]] == [partial]
        ageing_path = API + "/dashboard/ageing"
        summary = client.get(ageing_path, headers=owner).json()
        assert summary["due_and_overdue"] == "1700.00"
        assert summary["overdue"] == "700.00"
        assert summary["buckets"]["due_today"] == summary["buckets"]["not_due"] == "1000.00"
        assert client.get(LIVE + "/invoices/" + buyer_id, headers=customer).json()["as_of"] == day.isoformat()
        with Session() as db:
            buyer_user = db.get(BuyerAccess, buyer_id).user_id
        cursor = payment_cursor(org, buyer_user, buyer_id)
        day += timedelta(days=1)
        assert payment_cursor(org, buyer_user, buyer_id) != cursor
        assert [item["id"] for item in client.get(alerts, headers=owner).json()["items"]] == [due_today, partial]
        day = past_due
        summary = client.get(ageing_path, headers=owner).json()
        assert summary["overdue"] == "0.00"
        assert summary["due_and_overdue"] == summary["buckets"]["due_today"] == "700.00"


def test_buyer_accepts_promises_and_shares_receipt_for_bank_reconciliation(isolated_db):  # noqa: F811
    day = date.today()
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "live-owner")
        other = register(client, "unrelated-workspace")
        buyer_id = buyer(client, owner, "paying-company@example.com")
        other_buyer = buyer(client, owner, "other-company@example.com")
        invoice_id = invoice(client, owner, buyer_id, "INV-LIVE", day)
        payload = {"invoice_id": invoice_id, "message": "Please confirm the payment date."}
        assert client.post(LIVE + "/requests", headers=owner, json=payload).status_code == 409
        customer = activate(client, owner, buyer_id, "paying-company@example.com")
        other_customer = activate(client, owner, other_buyer, "other-company@example.com")
        assert client.put(LIVE + "/settings", headers=customer, json={"upi_id": "supplier@bank"}).status_code == 403
        assert client.put(LIVE + "/settings", headers=owner, json={"upi_id": "supplier@bank"}).status_code == 200
        sent = client.post(LIVE + "/requests", headers=owner, json=payload)
        assert sent.status_code == 200, sent.text
        key = sent.json()["id"]
        assert client.post(LIVE + "/requests", headers=owner, json=payload).json()["id"] == key
        messages_path = API + "/buyer-portal/inboxes/" + buyer_id
        mail, = client.get(messages_path, headers=customer).json()["items"]
        assert mail["kind"] == "payment_request" and "Please open Payment requests to accept it" in mail["body"]
        buyer_notifications = API + "/portal-notifications/buyer/" + buyer_id
        assert client.get(buyer_notifications, headers=customer).json()["buyer_notices"] == [
            {"id": key, "section": "payments", "title": "Payment request for invoice INV-LIVE"},
        ]
        inbox = LIVE + "/inboxes/" + buyer_id
        detail = inbox + "/" + key
        history = LIVE + "/requests"
        assert client.get(history, headers=other).json()["items"] == []
        assert client.get(inbox, headers=owner).status_code == 404
        assert client.get(inbox, headers=other_customer).status_code == 404
        assert client.get(LIVE + "/inboxes/" + other_buyer, headers=other_customer).json()["items"] == []
        buyer_view, = client.get(inbox, headers=customer).json()["items"]
        assert buyer_view["message"] == payload["message"]
        assert buyer_view["amount_minor"] == buyer_view["balance_minor"] == 100000
        invoice_pdf = client.get(detail + "/invoice", headers=customer)
        assert invoice_pdf.status_code == 200 and invoice_pdf.content.startswith(b"%PDF-")

        commitment = {"payment_date": (day + timedelta(days=5)).isoformat(), "amount_minor": 50000}
        assert client.post(detail + "/promise", headers=customer, json=commitment).status_code == 409
        assert client.post(detail + "/accept", headers=other_customer).status_code == 404
        accepted = client.post(detail + "/accept", headers=customer)
        assert accepted.status_code == 200, accepted.text
        assert client.post(detail + "/accept", headers=customer).json() == accepted.json()
        received, = client.get(API + "/buyer-mail/incoming", headers=owner).json()["items"]
        assert received["body"] == "I accepted the payment request for invoice INV-LIVE."
        assert client.get(buyer_notifications, headers=customer).json()["buyer_notices"] == []
        # Reproduce a draft created by an older worker before system notices were excluded.
        org = client.get(API + "/auth/me", headers=owner).json()["organization"]["id"]
        with Session.begin() as db:
            ingest_portal_message(db, external_id=key, buyer_id=buyer_id, organization_id=org, thread_id=key,
                                  subject=received["subject"], body=received["body"], invoice_id=invoice_id,
                                  allow_auto=False)
        promised = client.post(detail + "/promise", headers=customer, json=commitment)
        assert promised.status_code == 200, promised.text
        assert client.post(detail + "/promise", headers=customer, json=commitment).json() == promised.json()
        recover_portal_messages()
        queue = API + "/collections/activity?mode=portal&section=queue&pending=true"
        assert client.get(queue, headers=owner).json()["items"] == []
        replies = client.get(API + "/buyer-mail/incoming", headers=owner).json()["items"]
        promise_text = f"I have promised to pay INR 500.00 by {commitment['payment_date']} for invoice INV-LIVE."
        assert sum(reply["body"] == promise_text for reply in replies) == 1
        buyer_mails = client.get(messages_path, headers=customer).json()["items"]
        confirmation, = [message for message in buyer_mails if message["kind"] == "payment_promise"]
        assert f"Thank you for your promise to pay INR 500.00 by {commitment['payment_date']}" in confirmation["body"]
        promises = API + "/collections/activity?section=promises"
        for mode in ("", "&mode=portal"):
            supplier_promise, = client.get(promises + mode, headers=owner).json()["items"]
            assert supplier_promise["id"] == key
            assert supplier_promise["invoice_number"] == "INV-LIVE"
            assert supplier_promise["status"] == "confirmed"
            assert supplier_promise["source"] == "buyer_payment_request"
            assert supplier_promise["amount_minor"] == commitment["amount_minor"]
            assert supplier_promise["promised_date"] == commitment["payment_date"]
        assert client.get(promises + "&mode=sandbox", headers=owner).json()["items"] == []
        assert client.get(promises, headers=other).json()["items"] == []
        buyer_view, = client.get(inbox, headers=customer).json()["items"]
        assert buyer_view["promised_date"] == commitment["payment_date"]
        uri = urlsplit(buyer_view["upi_uri"])
        assert (uri.scheme, uri.netloc) == ("upi", "pay")
        assert parse_qs(uri.query)["am"] == ["1000.00"]
        assert parse_qs(uri.query)["pa"] == ["supplier@bank"]

        evidence_path = detail + "/evidence/" + str(uuid4())
        headers = {**customer, "Content-Type": "application/pdf", "X-File-Name": "receipt.pdf",
                   "X-Payment-Reference": "bank-12345", "X-Payment-Amount-Minor": "50000"}
        assert client.put(evidence_path, headers=headers, content=b"invalid").status_code == 422
        proof = client.put(evidence_path, headers=headers, content=invoice_pdf.content)
        assert proof.status_code == 201, proof.text
        assert client.put(evidence_path, headers=headers, content=invoice_pdf.content).json() == proof.json()
        file_path = history + "/" + key + "/evidence/" + proof.json()["id"]
        assert client.get(file_path, headers=other).status_code == 404
        assert client.get(file_path, headers=owner).content == invoice_pdf.content
        document = client.put(detail + "/evidence/" + str(uuid4()), headers={
            **customer, "Content-Type": "application/pdf", "X-File-Name": "bill.pdf",
        }, content=invoice_pdf.content)
        assert document.status_code == 201, document.text
        before, = client.get(history, headers=owner).json()["items"]
        assert before["balance_minor"] == 100000
        assert len(before["evidence"]) == 2
        assert all(item["allocated_minor"] == 0 for item in before["evidence"])
        org = client.get(API + "/auth/me", headers=owner).json()["organization"]["id"]
        # The buyer identity is available on the persisted portal link even without supplier membership.
        with Session() as db:
            buyer_user = db.get(BuyerAccess, buyer_id).user_id
        reconcile_receipts(org)
        assert client.get(history, headers=owner).json()["items"][0]["balance_minor"] == 100000

        imported = client.post(API + "/imports/payments?confirm=true",
                               headers={**owner, "Content-Type": "text/csv"},
                               content="buyer_id,reference,received_date,amount\n"
                               f"{buyer_id},BANK-12345,{day},500.00\n")
        assert imported.status_code == 200 and not imported.json()["errors"], imported.text
        cursor = payment_cursor(org, buyer_user, buyer_id)
        reconcile_receipts(org)
        reconcile_receipts(org)
        assert payment_cursor(org, buyer_user, buyer_id) != cursor
        payment, = client.get(API + "/payments", headers=owner).json()["items"]
        applied, = payment["allocations"]
        messages = client.get(API + "/buyer-portal/inboxes/" + buyer_id, headers=customer).json()["items"]
        acknowledgement, = [message for message in messages if message["kind"] == "update"]
        assert "Thank you" in acknowledgement["body"] and "remaining balance is INR 500.00" in acknowledgement["body"]
        after, = client.get(history, headers=owner).json()["items"]
        assert after["balance_minor"] == 50000
        receipt = next(item for item in after["evidence"] if item["reference"] == "BANK-12345")
        assert receipt["allocated_minor"] == 50000

        reversal_path = f"{API}/payments/{payment['id']}/allocations/{applied['id']}/reversal"
        reversal = {"reason": "Incorrect match", "request_id": str(uuid4())}
        assert client.post(reversal_path, headers=customer, json=reversal).status_code == 403
        assert client.post(reversal_path, headers=owner, json=reversal).status_code == 201
        restored, = client.get(inbox, headers=customer).json()["items"]
        assert restored["balance_minor"] == 100000
        receipt = next(item for item in restored["evidence"] if item["reference"] == "BANK-12345")
        assert receipt["allocated_minor"] == 0
        reconcile_receipts(org)
        assert client.get(history, headers=owner).json()["items"][0]["balance_minor"] == 100000

        proof_id = str(uuid4())
        assert client.put(detail + "/evidence/" + proof_id, headers={**headers, "X-Payment-Reference": "payer@upi"},
                          content=invoice_pdf.content).status_code == 201
        confirm = history + "/" + key + "/evidence/" + proof_id + "/confirm"
        verified = {"bank_reference": "BANK-67890", "received_date": day.isoformat()}
        assert client.post(confirm, headers=customer, json=verified).status_code == 403
        assert client.post(confirm, headers=other, json=verified).status_code == 404
        result = client.post(confirm, headers=owner, json=verified)
        assert result.is_success, result.text
        assert client.post(confirm, headers=owner, json=verified).json() == result.json()
        final, = client.get(inbox, headers=customer).json()["items"]
        assert final["balance_minor"] == 50000
        assert next(item for item in final["evidence"] if item["id"] == proof_id)["allocated_minor"] == 50000
        follow_up = {**payload, "message": "Please pay the remaining balance."}
        sent = client.post(history, headers=owner, json=follow_up)
        assert sent.is_success, sent.text
        new_id = sent.json()["id"]
        assert new_id != key
        assert client.post(history, headers=owner, json=follow_up).json()["id"] == new_id
        current, past = client.get(inbox, headers=customer).json()["items"]
        assert current["id"] == new_id and current["amount_minor"] == 50000
        assert current["accepted_at"] is None and current["promised_date"] is None
        assert past["id"] == key and past["superseded_at"] and past["upi_uri"] is None
        assert any(item["id"] == proof_id for item in past["evidence"])
        assert client.post(detail + "/accept", headers=customer).status_code == 409
        notices = client.get(buyer_notifications, headers=customer).json()["buyer_notices"]
        assert any(item["id"] == new_id and item["section"] == "payments" for item in notices)


def test_direct_invoice_payment_is_scoped_and_idempotent(isolated_db):  # noqa: F811
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "direct-owner")
        buyer_id = buyer(client, owner, "direct@example.com")
        customer = activate(client, owner, buyer_id, "direct@example.com")
        other_id = buyer(client, owner, "other-direct@example.com")
        other = activate(client, owner, other_id, "other-direct@example.com")
        visible = invoice(client, owner, buyer_id, "DIRECT", date.today())
        hidden = invoice(client, owner, buyer_id, "PRIVATE", date.today())
        response = client.post(API + "/buyer-mail/send", headers=owner, json={
            "request_id": str(uuid4()), "invoice_id": visible, "recipient": buyer_id,
            "subject": "Invoice", "body": "Your invoice", "kind": "invoice"})
        assert response.is_success, response.text
        path = LIVE + "/invoices/" + buyer_id
        assert client.get(path, headers=other).status_code == 404
        listing = client.get(path, headers=customer).json()
        assert [row["id"] for row in listing["items"]] == [visible]
        assert client.post(path + "/" + hidden + "/payment", headers=customer).status_code == 404
        assert client.post(path + "/" + visible + "/payment", headers=other).status_code == 404
        first = client.post(path + "/" + visible + "/payment", headers=customer)
        assert first.is_success, first.text
        second = client.post(path + "/" + visible + "/payment", headers=customer)
        assert second.json()["id"] == first.json()["id"]
        assert first.json()["accepted_at"] is None
        supplier = client.get(LIVE + "/requests", headers=owner).json()
        assert len(supplier["items"]) == 1
        assert supplier["items"][0]["id"] == first.json()["id"]

def test_collections_replies_and_single_review(isolated_db):  # noqa: F811
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "reply-agent")
        email = "agent-reply@example.com"
        buyer_id = buyer(client, owner, email)
        customer = activate(client, owner, buyer_id, email)
        invoice_id = invoice(client, owner, buyer_id, "INV-102", date.today())
        mail_id = str(uuid4())
        assert client.post(API + "/buyer-mail/send", headers=owner, json={
            "request_id": mail_id, "invoice_id": invoice_id, "recipient": buyer_id,
            "subject": "Invoice INV-102 is due soon", "body": "Your invoice", "kind": "invoice",
        }).is_success
        inbox = API + f"/buyer-portal/inboxes/{buyer_id}"
        activity = API + "/collections/activity?mode=portal&section="

        def reply(body, request_id=None):
            result = client.post(f"{inbox}/{mail_id}/replies", headers=customer, json={
                "request_id": request_id or str(uuid4()), "body": body,
            })
            assert result.is_success, result.text

        def rows(section):
            return client.get(activity + section, headers=owner).json()["items"]

        balance_request = "Hi, could you please confirm the breakdown of the remaining balance on this invoice?"
        request_id = str(uuid4())
        reply(balance_request, request_id)
        reply(balance_request, request_id)
        balance, = rows("sandbox")
        assert "total INR 1000.00, paid INR 0.00, remaining INR 1000.00" in balance["body"]

        reply("Thank you for the update — we have noted this on our side.")
        assert len(rows("incoming")) == 1
        assert not any(row["status"] == "draft" for row in rows("queue"))

        reply("We will pay INR 500 in 10 days.")
        assert any(row["status"] == "confirmed" and row["amount_minor"] == 50000 for row in rows("promises"))
        assert len(rows("sandbox")) == 2

        reply("Can you extend the due date by five days? Thank you for understanding.")
        short, = rows("queue&pending=true")
        original_due = date.fromisoformat(short["extension"]["current_due"])
        new_due = (original_due + timedelta(days=5)).isoformat()
        assert short["extension"]["suggested_due"] == new_due
        with Session() as db:
            assert db.get(Invoice, invoice_id).due_date == original_due
        approval = client.post(API + f"/collections/tasks/{short['id']}/decision", headers=owner, json={
            "decision": "approve", "version": short["version"], "subject": short["subject"], "body": short["body"],
            "new_due_date": new_due,
        })
        assert approval.json() == {"status": "delivered"}, approval.text
        buyer_list = client.get(LIVE + f"/invoices/{buyer_id}", headers=customer).json()["items"]
        assert buyer_list[0]["due_date"] == new_due
        assert client.get(API + f"/invoices/{invoice_id}", headers=owner).json()["due_date"] == new_due

        reply("Could we extend the due date by 3 days? Thanks.")
        repeat, = rows("queue&pending=true")
        assert repeat["extension"]["used"] and repeat["extension"]["suggested_due"] is None
        rejected = client.post(API + f"/collections/tasks/{repeat['id']}/decision", headers=owner, json={
            "decision": "approve", "version": repeat["version"], "subject": repeat["subject"],
            "body": "We approved your extension.", "new_due_date": (original_due + timedelta(days=8)).isoformat(),
        })
        assert rejected.status_code == 409 and "already received a due-date extension" in rejected.text
        assert len(rows("sandbox")) == 3

        manual_due = original_due + timedelta(days=12)
        send = client.post(API + "/buyer-mail/send", headers=owner, json={
            "request_id": str(uuid4()), "invoice_id": invoice_id, "recipient": buyer_id,
            "subject": "Invoice INV-102", "kind": "update",
            "body": f"The due date is increased from {date.fromisoformat(new_due):%d/%m/%Y} to {manual_due:%d/%m/%Y}.",
        })
        assert send.is_success, send.text
        assert client.get(LIVE + f"/invoices/{buyer_id}", headers=customer).json()["items"][0]["due_date"] == manual_due.isoformat()
        assert rows("queue&pending=true") == []

        reply("Can you explain the adjustments agreed in the last meeting? Thanks.")
        draft, = rows("queue&pending=true")
        assert draft["body"] == ""
        notices = client.get(API + "/portal-notifications/workspace", headers=owner).json()
        assert notices["sections"]["inbox"]["count"] > 0
        assert all(cursor["at"] == 0 for cursor in notices["collection_sounds"].values())
        messages = client.get(inbox, headers=customer).json()["items"]
        assert any("remaining INR 1000.00" in msg["body"] for msg in messages)

        # A different shared invoice has no active promise and can auto-record a short commitment.
        fresh_invoice = invoice(client, owner, buyer_id, "INV-103", date.today())
        mail_id = str(uuid4())
        assert client.post(API + "/buyer-mail/send", headers=owner, json={
            "request_id": mail_id, "invoice_id": fresh_invoice, "recipient": buyer_id,
            "subject": "Invoice INV-103", "body": "Your invoice", "kind": "invoice",
        }).is_success
        reply("I will pay INR 300 in five days.")
        assert any(row["status"] == "confirmed" and row["amount_minor"] == 30000 for row in rows("promises"))
        assert any("recorded your commitment" in row["body"] for row in rows("sandbox"))

        # A longer extension also consumes the shortcut for this buyer and invoice.
        proposed_due = date.today() + timedelta(days=7)
        send_path = API + "/buyer-mail/send"
        update_message = {"invoice_id": fresh_invoice, "recipient": buyer_id,
                          "subject": "Invoice INV-103", "kind": "update"}
        conflict = client.post(send_path, headers=owner, json={
            **update_message, "request_id": str(uuid4()),
            "body": f"Now the due date is {date.today():%d-%m-%Y}. The new invoice due date is {proposed_due}.",
        })
        assert conflict.status_code == 422 and "conflicting due dates" in conflict.text
        assert client.get(API + f"/invoices/{fresh_invoice}", headers=owner).json()["due_date"] == date.today().isoformat()
        granted = client.post(send_path, headers=owner, json={
            **update_message, "request_id": str(uuid4()), "body": f"The new due date is {proposed_due}.",
        })
        assert granted.is_success, granted.text
        reply("Hi, could we have 4 extra days to complete this payment? Thank you for understanding.")
        repeated = next(row for row in rows("queue&pending=true") if row["invoice_number"] == "INV-103")
        assert repeated["extension"] == {"current_due": proposed_due.isoformat(), "suggested_due": None, "used": True}
        attempt = client.post(API + f"/collections/tasks/{repeated['id']}/decision", headers=owner, json={
            "decision": "approve", "version": repeated["version"], "subject": repeated["subject"],
            "body": "We approved your extension.", "new_due_date": (proposed_due + timedelta(days=4)).isoformat(),
        })
        assert attempt.status_code == 409 and "already received a due-date extension" in attempt.text
