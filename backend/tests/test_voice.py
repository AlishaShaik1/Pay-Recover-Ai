from base64 import b64decode
from datetime import date
from io import BytesIO
import wave

from fastapi.testclient import TestClient

from app.db import now
from app.main import app
from app.modules import voice_service, voice_speech
from app.modules.automation.application import complete, dispatch
from app.modules.identity.router import origin
from test_collections import buyer, invoice
from test_foundation import PASSWORD, isolated_db, register  # noqa: F401
from test_live_buyer_payments import activate

API = "/api/v1"
VOICE = API + "/voice"


def test_phone_capture_edit_and_tenant_permissions(isolated_db):  # noqa: F811
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "phone-owner")
        other = register(client, "phone-other")
        login = {"email": "phone-owner@example.com", "password": PASSWORD, "phone": "98765 43210"}
        assert client.get(API + "/auth/phone", headers=owner).json() == {"phone": None}
        assert client.post(API + "/auth/login", json={**login, "password": PASSWORD + "wrong"}).status_code == 401
        assert client.get(API + "/auth/phone", headers=owner).json() == {"phone": None}
        assert client.post(API + "/auth/login", json=login).status_code == 200
        assert client.get(API + "/auth/me", headers=owner).json()["phone"] == "+919876543210"
        assert client.patch(API + "/auth/phone", headers=owner, json={"phone": "+1 (202) 555-0199"}).json() == {
            "phone": "+12025550199",
        }
        assert client.post(API + "/auth/login", json=login).status_code == 200
        assert client.get(API + "/auth/phone", headers=owner).json()["phone"] == "+12025550199"
        assert client.patch(API + "/auth/phone", headers=owner, json={"phone": "call me"}).status_code == 422
        created = client.post(API + "/auth/register", json={
            "email": "new-phone@example.com", "password": PASSWORD,
            "name": "New", "organization": "Phone workspace", "phone": "+919999111222",
        })
        assert created.status_code == 201
        new_user = {"Authorization": "Bearer " + created.json()["access_token"]}
        assert client.get(API + "/auth/phone", headers=new_user).json()["phone"] == "+919999111222"
        buyer_id = buyer(client, owner, "buyer-phone@example.com")
        path = API + "/buyers/" + buyer_id
        assert client.patch(path, headers=other, json={"name": "Outsider", "phone": login["phone"]}).status_code == 404
        edited = client.patch(path, headers=owner, json={
            "name": "Buyer", "email": "buyer-phone@example.com", "phone": login["phone"],
        })
        assert edited.json()["phone"] == "+919876543210"
        invitation = client.post(API + "/buyer-portal/access/" + buyer_id, headers=owner).json()
        signed = client.post(API + "/buyer-portal/accept", json={
            "email": "buyer-phone@example.com", "password": PASSWORD,
            "token": invitation["token"], "phone": "+919899111333",
        })
        customer = {"Authorization": "Bearer " + signed.json()["access_token"]}
        assert client.get(API + "/auth/phone", headers=customer).json()["phone"] == "+919899111333"
        contact = f"{API}/buyer-portal/inboxes/{buyer_id}/phone"
        assert client.patch(contact, headers=other, json={"phone": None}).status_code == 404
        assert client.patch(contact, headers=customer, json={"phone": "+919899111333"}).status_code == 200
        assert client.get(path, headers=owner).json()["phone"] == "+919899111333"


def test_voice_simulation_capacity_cancel_failure_and_recovery(isolated_db, monkeypatch):  # noqa: F811
    stamp = now()
    monkeypatch.setattr(voice_service, "now", lambda: stamp)
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "dialer-owner")
        other = register(client, "dialer-other")
        response = client.post(VOICE + "/simulations", headers=owner, json={
            "scenarios": ["promise", "dispute", "callback", "no_answer", "failed"],
            "phone": "+919876543210",
        })
        queued = response.json()["items"]
        assert response.status_code == 202 and all(row["status"] == "queued" for row in queued)
        assert all("phone" not in row and row["transcript"] == [] for row in queued)
        first = {row["scenario"]: row["id"] for row in queued}
        cancel = VOICE + "/simulations/" + first["callback"] + "/cancel"
        assert client.post(cancel, headers=other).status_code == 404
        assert client.get(VOICE + "/sessions", headers=other).json()["items"] == []
        voice_service.advance_voice_sessions()
        rows = client.get(VOICE + "/sessions?filter=dialer", headers=owner).json()["items"]
        assert sum(row["status"] == "ringing" for row in rows) == 3
        assert sum(row["status"] == "queued" for row in rows) == 2
        assert client.post(cancel, headers=owner).json()["status"] == "cancelled"
        for _ in range(5):
            stamp += 10
            voice_service.advance_voice_sessions()
        by_scenario = {row["scenario"]: row for row in client.get(VOICE + "/sessions", headers=owner).json()["items"]}
        assert by_scenario["promise"]["summary"]["amount_minor"] == 50000
        assert by_scenario["dispute"]["summary"]["evidence"]
        assert by_scenario["callback"]["status"] == "cancelled"
        assert by_scenario["no_answer"]["outcome"] == "no_answer"
        assert by_scenario["failed"]["outcome"] == "simulated_connection_failure"
        later = client.post(VOICE + "/simulations", headers=owner, json={"scenarios": ["promise"]}).json()["items"][0]
        stamp += 301
        voice_service.advance_voice_sessions()
        expired = next(row for row in client.get(VOICE + "/sessions", headers=owner).json()["items"] if row["id"] == later["id"])
        assert (expired["status"], expired["outcome"]) == ("failed", "session_timeout")
        assert client.get(API + "/collections/activity?section=cases", headers=owner).json()["items"] == []


def test_voice_buyer_access_verified_facts_and_post_call_workflows(isolated_db):  # noqa: F811
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "voice-owner")
        outside = register(client, "voice-outsider")
        buyer_id = buyer(client, owner, "voice-buyer@example.com")
        customer = activate(client, owner, buyer_id, "voice-buyer@example.com")
        private_id = invoice(client, owner, buyer_id, "PRIVATE-99", date.today())
        shared_id = invoice(client, owner, buyer_id, "SHARED-01", date.today())
        base = f"{VOICE}/buyer/{buyer_id}"
        assert client.post(base, headers=customer, json={"invoice_id": private_id}).status_code == 404
        assert client.post(API + "/buyer-payments/requests", headers=owner, json={
            "invoice_id": shared_id, "message": "Please check invoice SHARED-01.",
        }).status_code == 200
        assert client.get(base + "/invoices", headers=outside).status_code == 404
        options = client.get(base + "/invoices", headers=customer).json()["items"]
        assert [row["id"] for row in options] == [shared_id]
        voice = client.post(base, headers=customer, json={"invoice_id": shared_id}).json()
        path = f"{base}/{voice['id']}"
        data = {"text": "What is the balance and due date?", "version": 0}
        assert client.post(path + "/turn", headers=outside, json=data).status_code == 404
        assert client.post(path + "/audio?version=0", headers=customer, content=b"",).status_code == 409
        facts = client.post(path + "/turn", headers=customer, json=data).json()
        assert "SHARED-01" in facts["transcript"][-1]["text"]
        assert "INR 1000.00" in facts["transcript"][-1]["text"]
        assert client.post(path + "/turn", headers=customer, json=data).status_code == 409
        report = "I will pay INR 500 by tomorrow. I dispute the amount. Please call me back."
        response = client.post(path + "/turn", headers=customer, json={"text": report, "version": 1})
        assert response.status_code == 200, response.text
        assert client.get(VOICE + "/sessions", headers=owner).json()["items"] == []
        ended = client.post(path + "/end", headers=customer, json={"share": True}).json()
        assert set(ended["summary"]["intents"]) == {"promise", "dispute", "callback"}
        assert ended["summary"]["evidence"] == [report]
        assert ended["summary"]["review_state"] == "needs_review"
        assert ended["summary"]["amount_minor"] == 50000
        assert client.post(path + "/end", headers=customer, json={"share": True}).json() == ended
        dispatch(complete)
        dispatch(complete)
        for section in ("incoming", "queue", "promises", "cases"):
            rows = client.get(f"{API}/collections/activity?mode=portal&section={section}", headers=owner).json()["items"]
            assert len(rows) == 1, (section, rows)
            if section == "incoming":
                assert rows[0]["source"] == "voice" and rows[0]["thread_id"] == voice["id"]
        history, = client.get(VOICE + "/sessions", headers=owner).json()["items"]
        assert history["job_status"] == "succeeded" and history["case_id"]
        recovery, = client.get(API + "/recovery/disputes", headers=owner).json()["items"]
        case = client.get(API + "/recovery/disputes/" + recovery["id"], headers=owner).json()
        assert {row["channel"] for row in case["sources"]} == {"voice"}
        assert client.get(VOICE + "/sessions", headers=outside).json()["items"] == []
        callback = f"{VOICE}/sessions/{voice['id']}/callback-done"
        assert client.post(callback, headers=outside).status_code == 404
        assert client.post(callback, headers=owner).json()["callback_done_at"]


def test_browser_speech_provider_contract_and_consent(isolated_db, monkeypatch):  # noqa: F811
    buf = BytesIO()
    with wave.open(buf, "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        output.writeframes(b"\0\0" * 1600)
    wav = buf.getvalue()
    calls = []

    def groq(path, body, content_type):
        calls.append(path)
        if path == "transcriptions":
            assert b"whisper-large-v3-turbo" in body and content_type.startswith("multipart/form-data;")
            return b'{"text":"What is the balance?"}'
        assert b"canopylabs/orpheus-v1-english" in body and b"DEMO-100" in body
        return wav

    monkeypatch.setattr(voice_speech, "speech_key", lambda: "synthetic-voice-key")
    monkeypatch.setattr(voice_speech, "groq_audio", groq)
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "speech-owner")
        headers = {**owner, "Content-Type": "audio/wav"}
        demo = client.post(VOICE + "/demo", headers=owner, json={}).json()
        assert client.post(f"{VOICE}/demo/{demo['id']}/audio?version=0", headers=headers, content=wav).status_code == 409
        assert calls == []
        demo = client.post(VOICE + "/demo", headers=owner, json={"audio_consent": True}).json()
        endpoint = f"{VOICE}/demo/{demo['id']}/audio?version=0"
        assert client.post(endpoint, headers=headers, content=b"invalid").status_code == 422
        result = client.post(endpoint, headers=headers, content=wav)
        assert result.status_code == 200, result.text
        assert calls == ["transcriptions", "speech"]
        assert b64decode(result.json()["audio_wav"]) == wav
        assert result.json()["transcript"][0]["text"] == "What is the balance?"
        assert client.post(endpoint, headers=headers, content=wav).status_code == 409
