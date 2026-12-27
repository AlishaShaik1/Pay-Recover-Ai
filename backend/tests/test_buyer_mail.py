from uuid import uuid4
from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image

from app.main import app
from app.modules.automation.application import complete, dispatch
from app.modules.identity.router import origin
from test_foundation import isolated_db, register  # noqa: F401, F811


def test_manual_portal_messages_and_followups(isolated_db):  # noqa: F811
    root = "/api/v1"
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "mail-owner")
        outsider = register(client, "mail-outsider")
        buyer = client.post(root + "/buyers", headers=owner,
                            json={"name": "Buyer One"}).json()
        with BytesIO() as source, Image.new("RGB", (80, 60), "white") as image:
            image.save(source, format="PNG")
            original = source.getvalue()
        upload = client.post(root + "/invoice-documents", headers={**owner, "Content-Type": "image/png"},
                             content=original).json()
        dispatch(complete)
        invoice = client.post(root + "/invoices", headers=owner, json={
            "number": "MAIL-001", "buyer_id": buyer["id"], "issue_date": "2026-01-01", "total": "200",
            "document_id": upload["id"],
        }).json()
        data = {"invoice_id": invoice["id"], "request_id": str(uuid4()), "kind": "invoice",
                "recipient": buyer["id"], "subject": "Invoice MAIL-001", "body": "Please confirm receipt."}
        path = root + "/buyer-mail"
        assert client.post(path + "/send", headers=owner, json={**data, "recipient": str(uuid4())}).status_code == 409
        assert client.post(path + "/send", headers=outsider, json=data).status_code == 404
        assert client.post(path + "/send", headers=owner, json=data).status_code == 409
        assert client.get(path, headers=owner).json()["items"] == []
        assert client.get(root + "/collections/policy", headers=owner).json()["mode"] == "portal"

        portal = root + "/buyer-portal"
        access = portal + "/access/" + buyer["id"]
        assert client.post(access, headers=owner).status_code == 422
        edited = client.patch(root + "/buyers/" + buyer["id"], headers=owner,
                              json={"name": buyer["name"], "email": "buyer-portal@example.com"})
        assert edited.status_code == 200
        assert client.post(access, headers=outsider).status_code == 404
        token = client.post(access, headers=owner).json()["token"]
        assert client.post(path + "/send", headers=owner, json=data).status_code == 409
        credentials = {"email": "buyer-portal@example.com", "password": "synthetic-portal-password"}
        assert client.post(portal + "/accept", json={**credentials, "token": token, "email": "other@example.com"}).status_code == 400
        redeemed = client.post(portal + "/accept", json={**credentials, "token": token})
        assert redeemed.status_code == 200
        buyer_auth = {"Authorization": "Bearer " + redeemed.json()["access_token"]}
        assert client.post(portal + "/accept", json={**credentials, "token": token}).status_code == 400
        assert client.get(root + "/auth/me", headers=buyer_auth).status_code == 403
        assert client.get(path, headers=buyer_auth).status_code == 403
        accounts = client.get(portal + "/me", headers=buyer_auth).json()
        assert [account["id"] for account in accounts] == [buyer["id"]]
        inbox = portal + "/inboxes/" + buyer["id"]
        assert client.post(path + "/send", headers=owner, json=data).json()["status"] == "sent"
        delivered, = client.get(inbox, headers=buyer_auth).json()["items"]
        assert delivered["body"] == data["body"]
        assert client.post(path + "/send", headers=owner, json=data).json()["status"] == "sent"
        update = {**data, "request_id": str(uuid4()), "kind": "reminder", "body": "When is payment expected?"}
        assert client.post(path + "/send", headers=owner, json=update).json()["status"] == "sent"
        history = client.get(path, headers=owner).json()
        assert len(history["items"]) == 2
        assert history["sent"] == 2 and history["companies"][0]["name"] == "Buyer One"
        assert client.get(path, headers=outsider).json()["items"] == []
        original_path = path + "/" + data["request_id"] + "/document"
        assert client.get(original_path, headers=owner).content == original
        assert client.get(original_path, headers=outsider).status_code == 404

        other_email = "other-buyer@example.com"
        other_buyer = client.post(root + "/buyers", headers=owner,
                                  json={"name": "Other Buyer", "email": other_email}).json()
        other_token = client.post(portal + "/access/" + other_buyer["id"], headers=owner).json()["token"]
        assert client.post(portal + "/accept", json={**credentials, "email": other_email,
                                                    "token": other_token}).status_code == 200
        other_invoice = client.post(root + "/invoices", headers=owner, json={
            "number": "MAIL-002", "buyer_id": other_buyer["id"], "issue_date": "2026-01-01", "total": "300",
        }).json()
        other_message = str(uuid4())
        assert client.post(path + "/send", headers=owner, json={**data, "request_id": other_message,
                           "invoice_id": other_invoice["id"], "recipient": other_buyer["id"]}).status_code == 200
        assert len(client.get(inbox, headers=buyer_auth).json()["items"]) == 2
        assert client.get(inbox + "/" + data["request_id"] + "/document", headers=buyer_auth).content == original
        assert client.get(portal + "/inboxes/" + other_buyer["id"], headers=buyer_auth).status_code == 404
        assert client.get(inbox + "/" + other_message + "/document", headers=buyer_auth).status_code == 404
        payload = {"request_id": str(uuid4()), "body": "We expect to pay on Friday."}
        reply_path = inbox + "/" + data["request_id"] + "/replies"
        assert client.post(reply_path, headers=outsider, json=payload).status_code == 404
        assert client.post(inbox + "/" + other_message + "/replies", headers=buyer_auth, json=payload).status_code == 404
        reply = client.post(reply_path, headers=buyer_auth, json=payload)
        assert reply.status_code == 201
        assert client.post(reply_path, headers=buyer_auth, json=payload).json() == reply.json()
        sent_message = next(item for item in client.get(path, headers=owner).json()["items"]
                            if item["id"] == data["request_id"])
        assert sent_message["replies"] == [reply.json()]
        received_message = next(item for item in client.get(inbox, headers=buyer_auth).json()["items"]
                                if item["id"] == data["request_id"])
        assert received_message["replies"] == [reply.json()]
        update_path = inbox + "/updates"
        update_payload = {"request_id": str(uuid4()), "kind": "extension_request", "requested_date": "2026-12-21",
                          "body": "Please allow one more week to arrange payment."}
        assert client.post(update_path, headers=outsider, json=update_payload).status_code == 404
        sent_update = client.post(update_path, headers=buyer_auth, json=update_payload)
        assert sent_update.status_code == 201
        assert client.post(update_path, headers=buyer_auth, json=update_payload).json() == sent_update.json()
        assert client.get(update_path, headers=buyer_auth).json()["items"] == [sent_update.json()]
        incoming = client.get(path + "/incoming", headers=owner).json()["items"]
        assert {item["kind"] for item in incoming} == {"extension_request", "reply"}
        extension = next(item for item in incoming if item["kind"] == "extension_request")
        assert extension["requested_date"] == "2026-12-21"
        assert client.get(path + "/incoming", headers=outsider).json()["items"] == []
        assert client.get(path + "/incoming", headers=buyer_auth).status_code == 403
        assert client.get(inbox, headers=outsider).status_code == 404
        assert client.delete(access, headers=owner).status_code == 204
        assert client.get(inbox, headers=buyer_auth).status_code == 404
        assert client.post(path + "/send", headers=owner, json={**data, "request_id": str(uuid4())}).status_code == 409


def test_receipt_upload_notifies_both_portals(isolated_db):  # noqa: F811
    root = "/api/v1"
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "receipt-owner")
        buyer = client.post(root + "/buyers", headers=owner,
                            json={"name": "Receipt Buyer", "email": "receipt@example.com"}).json()
        token = client.post(root + "/buyer-portal/access/" + buyer["id"], headers=owner).json()["token"]
        redeemed = client.post(root + "/buyer-portal/accept", json={
            "email": "receipt@example.com", "password": "synthetic-portal-password", "token": token,
        })
        buyer_auth = {"Authorization": "Bearer " + redeemed.json()["access_token"]}
        inv = client.post(root + "/invoices", headers=owner, json={
            "number": "REC-101", "buyer_id": buyer["id"], "issue_date": "2026-01-01", "total": "500",
        }).json()
        # Share initial portal message so the receipt attaches as a reply in the invoice thread
        mail_id = str(uuid4())
        assert client.post(root + "/buyer-mail/send", headers=owner, json={
            "request_id": mail_id, "invoice_id": inv["id"], "recipient": buyer["id"],
            "subject": "Invoice REC-101", "body": "Please pay.", "kind": "invoice",
        }).status_code == 200
        req_id = client.post(root + "/buyer-payments/requests", headers=owner, json={
            "invoice_id": inv["id"], "message": "Pay via portal",
        }).json()["id"]
        pay_base = f"{root}/buyer-payments/inboxes/{buyer['id']}/{req_id}"
        assert client.post(pay_base + "/accept", headers=buyer_auth).status_code == 200
        pdf = client.get(pay_base + "/invoice", headers=buyer_auth).content
        proof = client.put(pay_base + "/evidence/" + str(uuid4()), headers={
            **buyer_auth, "Content-Type": "application/pdf", "X-File-Name": "utr.pdf",
            "X-Payment-Reference": "UTR-9988", "X-Payment-Amount-Minor": "25000",
        }, content=pdf)
        assert proof.status_code == 201, proof.text

        # Both Buyer Portal inbox thread and Workbench incoming feed show the receipt sent message
        threads = client.get(f"{root}/buyer-portal/inboxes/{buyer['id']}", headers=buyer_auth).json()["items"]
        buyer_thread, = [thread for thread in threads if thread["id"] == req_id]
        assert any("We have sent a payment receipt of INR 250.00 for invoice REC-101 (Ref: UTR-9988)" in r["body"]
                   for r in buyer_thread["replies"])
        incoming = client.get(root + "/buyer-mail/incoming", headers=owner).json()["items"]
        assert any("We have sent a payment receipt of INR 250.00 for invoice REC-101 (Ref: UTR-9988)" in item["body"]
                   for item in incoming)
        drafts = client.get(root + "/collections/activity?mode=portal&section=queue", headers=owner).json()["items"]
        draft, = drafts
        assert draft["status"] == "draft"
        assert "Review the file" in draft["reason"]
        deliveries = client.get(root + "/collections/activity?mode=portal&section=sandbox", headers=owner).json()["items"]
        assert deliveries == []
