from datetime import date, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import Session
from app.main import app
from app.modules.automation.application import complete, dispatch
from app.modules.automation.models import Delivery
from app.modules.collections_models import PaymentPromise
from app.modules.collections_service import collections_sweep
from app.modules.identity.router import origin
from test_collections import buyer, invoice, upload
from test_foundation import isolated_db, register  # noqa: F401
from test_live_buyer_payments import activate

API = "/api/v1"
NOTIFICATIONS = API + "/portal-notifications"


def activity(client, owner, section):
    response = client.get(API + "/collections/activity", headers=owner,
                          params={"section": section, "mode": "portal"})
    assert response.status_code == 200, response.text
    return response.json()["items"]


def approve(client, owner, task):
    response = client.post(API + "/collections/tasks/" + task["id"] + "/decision", headers=owner,
                           json={"version": task["version"], "decision": "approve",
                                 "subject": task["subject"], "body": task["body"]})
    assert response.status_code == 200, response.text


def test_live_classification_delivery_and_durable_reconciliation(isolated_db):  # noqa: F811
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "automation-owner")
        outsider = register(client, "automation-outsider")
        customer_id = buyer(client, owner, "collections-buyer@example.com")
        customer = activate(client, owner, customer_id, "collections-buyer@example.com")
        buyer_feed = NOTIFICATIONS + "/buyer/" + customer_id
        assert client.get(buyer_feed, headers=outsider).status_code == 404
        assert client.get(buyer_feed, headers=customer).json()["sections"]["messages"]["at"] == 0
        original, contents = upload(client, owner, "white")
        invoice_id = invoice(client, owner, customer_id, "AUTO-1", date.today() - timedelta(days=4), original)
        message_id = str(uuid4())
        assert client.post(API + "/buyer-mail/send", headers=owner, json={
            "request_id": message_id, "invoice_id": invoice_id, "recipient": customer_id,
            "subject": "Invoice AUTO-1", "body": "Please review.", "kind": "invoice",
        }).status_code == 200
        first_notice = client.get(buyer_feed, headers=customer).json()["sections"]["messages"]
        assert first_notice["at"] > 0
        inbox = API + "/buyer-portal/inboxes/" + customer_id
        path = inbox + "/" + message_id + "/replies"
        payment_day = date.today() + timedelta(days=7)
        target = payment_day.isoformat()
        payload = {"request_id": str(uuid4()), "body": f"Please send invoice copy. We will pay 200 rupees by {payment_day:%d %B %Y}."}
        assert client.post(path, headers=customer, json=payload).status_code == 201
        assert client.post(path, headers=customer, json=payload).status_code == 201
        incoming, = activity(client, owner, "incoming")
        assert incoming["source"] == "portal" and incoming["thread_id"] == message_id
        assert incoming["buyer_name"] == "collections-buyer" and incoming["invoice_number"] == "AUTO-1"
        assert incoming["intents"] == ["invoice_copy", "promise"]
        sections = client.get(NOTIFICATIONS + "/workspace", headers=owner).json()["sections"]
        assert sections["inbox"]["count"] == sections["promises"]["count"] == sections["queue"]["count"] == 1
        outside_sections = client.get(NOTIFICATIONS + "/workspace", headers=outsider).json()["sections"]
        assert all(row["at"] == 0 for row in outside_sections.values())
        task, = activity(client, owner, "queue")
        assert task["delivery_mode"] == "portal"
        assert task["buyer_name"] == incoming["buyer_name"] and task["buyer_message"] == payload["body"]
        collections_sweep("portal")
        assert len(client.get(inbox, headers=customer).json()["items"]) == 1
        assert client.post(API + "/collections/tasks/" + task["id"] + "/decision", headers=outsider,
                           json={"version": 1, "decision": "approve", "subject": "Copy", "body": "Copy"}).status_code == 404
        approve(client, owner, task)
        collections_sweep("portal")
        collections_sweep("portal")
        messages = client.get(inbox, headers=customer).json()["items"]
        assert len(messages) == 2
        delivery, = activity(client, owner, "sandbox")
        assert delivery["buyer_name"] == incoming["buyer_name"] and delivery["invoice_number"] == "AUTO-1"
        delivered_notice = client.get(buyer_feed, headers=customer).json()["sections"]["messages"]
        assert (delivered_notice["at"], delivered_notice["count"]) > (first_notice["at"], first_notice["count"])
        assert client.get(inbox + "/" + task["id"] + "/document", headers=customer).content == contents
        promise, = activity(client, owner, "promises")
        assert promise["promised_date"] == target and promise["amount_minor"] == 20000
        # Older proposals saved with empty fields are re-extracted from the original message.
        with Session.begin() as db:
            old = db.get(PaymentPromise, promise["id"])
            old.promised_date = old.amount_minor = None
        recovered, = activity(client, owner, "promises")
        assert recovered["promised_date"] == target and recovered["amount_minor"] == 20000
        assert recovered["buyer_message"] == payload["body"]
        assert client.post(API + "/collections/promises/" + promise["id"] + "/decision", headers=owner,
                           json={"decision": "confirm", "promised_date": target, "amount_minor": 20000}).status_code == 200
        assert client.post(path, headers=customer, json={"request_id": str(uuid4()), "body": "We already paid."}).status_code == 201
        with Session() as db:
            job = db.scalar(select(Delivery).where(Delivery.handler == "collections_reconciliation"))
            assert job is not None and job.completed_at is None
        dispatch(complete)
        with Session() as db:
            job = db.scalar(select(Delivery).where(Delivery.handler == "collections_reconciliation"))
            assert job.completed_at is not None
        assert activity(client, owner, "cases")[0]["kind"] == "reconciliation"


def test_live_scheduler_dedupe_and_access_recheck(isolated_db):  # noqa: F811
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "schedule-owner")
        customer_id = buyer(client, owner, "schedule-buyer@example.com")
        customer = activate(client, owner, customer_id, "schedule-buyer@example.com")
        invoice(client, owner, customer_id, "DUN-1", date.today() - timedelta(days=5))
        response = client.put(API + "/collections/policy", headers=owner, json={
            "delivery_mode": "portal", "enabled": True, "first_after": 1, "interval_days": 7, "contact_cap": 2,
        })
        assert response.status_code == 200
        collections_sweep("portal")
        collections_sweep("portal")
        task, = activity(client, owner, "queue")
        approve(client, owner, task)
        assert client.delete(API + "/buyer-portal/access/" + customer_id, headers=owner).status_code == 204
        collections_sweep("portal")
        assert activity(client, owner, "queue")[0]["status"] == "blocked"
        assert activity(client, owner, "sandbox") == []
        assert client.get(API + "/buyer-portal/inboxes/" + customer_id, headers=customer).status_code == 404
