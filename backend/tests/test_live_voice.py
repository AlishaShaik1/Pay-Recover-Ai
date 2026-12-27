from datetime import date, timedelta
from io import BytesIO
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from app.db import Session
from app.main import app
from app.modules import live_voice, sarvam_voice
from app.modules.automation.application import complete, dispatch
from app.modules.collections_intelligence import promise_details
from app.modules.identity.models import Membership
from app.modules.identity.router import origin
from test_collections import invoice
from test_foundation import isolated_db, register  # noqa: F401

API = "/api/v1"


@pytest.mark.parametrize("text", [
    "I will pay 60k in 15 days.",
    "I'll pay 60 thousand in 15 days.",
    "I promise to pay sixty thousand rupees within 15 days.",
    "I will pay sixty thousand in fifteen days.",
    "I will pay INR 60,000 by December 20.",
])
def test_spoken_payment_promise(text):
    assert promise_details(text, "INR", 10_000_000, date(2026, 12, 5)) == (date(2026, 12, 20), 6_000_000)


def configure_sarvam(monkeypatch):
    for name, value in {
        "API_KEY": "test-token", "ORG_ID": "test-org", "WORKSPACE_ID": "test-ws",
        "AGENT_ID": "payrecover-payment-reminder-with-workspace-suffix",
        "AGENT_VERSION": "3", "CONNECTION_ID": "test-connection", "FROM_PHONE": "+919000111222",
    }.items():
        monkeypatch.setenv(f"SARVAM_{name}", value)


def test_live_call_results_and_collections_followup(isolated_db, monkeypatch):  # noqa: F811
    configure_sarvam(monkeypatch)
    execution = str(uuid4())
    phone = "+919876543210"
    interaction = "20261224/" + str(uuid4())
    stamp = live_voice.now()
    monkeypatch.setattr(live_voice, "now", lambda: stamp)
    provider_calls = []
    provider_status = None

    def provider(path, key, payload=None):
        assert key == "test-token"
        config = sarvam_voice.configuration()
        if path == config.outbound_path:
            provider_calls.append(payload)
            assert payload["user_config"] == {"user_phone_number": phone}
            app_config = payload["app_config"]
            assert app_config["app_id"] == config.agent and app_config["app_version"] == 3
            assert app_config["connection_config"] == {
                "connection_id": "test-connection", "agent_phone_number": "+919000111222",
            }
            assert app_config["agent_variables"]["outstanding_amount"] == "120000.00"
            assert "webhook_config" not in payload
            return {"attempt_id": execution}
        if "/attempts?" in path:
            params = parse_qs(urlsplit(path).query)
            assert json.loads(params["filter_conditions"][0]) == [
                {"field": "attempt_id", "operator": "equals", "value": execution},
            ]
            return {"items": [{"attempt_id": execution, "channel_direction": "outbound", "user_contact": phone,
                               "connectivity_status": provider_status, "interaction_id": interaction,
                               "end_datetime": "2026-12-24T11:00:00" if provider_status else None}]}
        assert path.endswith("/transcripts/" + interaction.replace("/", "%2F"))
        return {"interaction_id": interaction, "messages": [
            {"role": "assistant", "content": "I repeat, I will pay 99k tomorrow."},
            {"role": "user", "content": "I will pay 60k in 15 days."},
        ]}

    monkeypatch.setattr(sarvam_voice, "provider_request", provider)
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "live-dial-owner")
        outsider = register(client, "live-dial-outsider")
        org = client.get(API + "/auth/me", headers=owner).json()["organization"]["id"]
        monkeypatch.setenv("SARVAM_PAYRECOVER_WORKSPACE_ID", org)
        buyer = client.post(API + "/buyers", headers=owner, json={"name": "Sample Fabricators", "phone": phone}).json()
        bill = client.post(API + "/invoices", headers=owner, json={
            "buyer_id": buyer["id"], "number": "OVERDUE-120", "issue_date": "2025-01-01",
            "due_date": "2025-02-01", "total": "120000.00",
        }).json()
        future = invoice(client, owner, buyer["id"], "FUTURE", date.today() + timedelta(days=5))
        start = f"{API}/voice/live/invoices/{bill['id']}"
        body = {"request_id": str(uuid4()), "authorized": True, "phone": phone}
        assert client.post(start, headers=outsider, json=body).status_code == 403
        assert client.post(start, headers=owner, json={**body, "authorized": False}).status_code == 422
        assert client.post(start, headers=owner, json={**body, "phone": "+919111222333"}).status_code == 409
        assert client.post(f"{API}/voice/live/invoices/{future}", headers=owner, json=body).status_code == 409
        assert provider_calls == []
        queued = client.post(start, headers=owner, json=body)
        assert queued.status_code == 202, queued.text
        assert queued.json()["status"] == "queued"
        assert client.post(start, headers=owner, json=body).json() == queued.json()
        assert client.post(start, headers=owner, json={**body, "request_id": str(uuid4())}).status_code == 409
        assert len(provider_calls) == 1
        live_voice.advance_live_calls()
        history = API + "/voice/sessions?filter=live"
        assert client.get(history, headers=owner).json()["items"][0]["status"] == "queued"
        stamp += 35
        provider_status = "connected"
        live_voice.advance_live_calls()
        live_voice.advance_live_calls()
        dispatch(complete)
        dispatch(complete)
        call, = client.get(history, headers=owner).json()["items"]
        assert call["status"] == "completed" and call["job_status"] == "succeeded"
        assert call["transcript"][-1]["text"] == "I will pay 60k in 15 days."
        promises = API + "/collections/activity?mode=portal&section=promises"
        promise, = client.get(promises, headers=owner).json()["items"]
        assert promise["amount_minor"] == 6_000_000 and promise["status"] == "proposed"
        assert promise["promised_date"] == call["summary"]["promised_date"]
        assert client.get(history, headers=outsider).json()["items"] == []
        assert client.get(API + "/voice/sessions", headers=owner).json()["items"] == []
        user = client.get(API + "/auth/me", headers=owner).json()["id"]
        with Session.begin() as db:
            db.execute(update(Membership).where(Membership.user_id == user).values(role="accountant"))
        assert client.get(history, headers=owner).status_code == 403
        assert client.post(start, headers=owner, json=body).status_code == 403


@pytest.mark.parametrize("status", [402, 422, 500])
def test_sarvam_call_hides_provider_errors(monkeypatch, status):
    class RejectingOpener:
        def open(self, request, timeout):
            assert request.full_url == "https://apps.sarvam.ai/api/outbounds/v1/orgs/org/workspaces/ws/outbounds"
            assert request.get_method() == "POST"
            assert request.get_header("X-api-key") == "test-token"
            assert request.get_header("Content-type") == "application/json"
            raise HTTPError(request.full_url, status, "Failure", None, BytesIO(b"Private provider data"))

    monkeypatch.setattr(sarvam_voice, "build_opener", lambda _handler: RejectingOpener())
    with pytest.raises(sarvam_voice.ProviderError) as rejection:
        sarvam_voice.provider_request("/api/outbounds/v1/orgs/org/workspaces/ws/outbounds", "test-token", {})
    assert rejection.value.rejected == (status != 500)
    assert str(rejection.value) == f"Sarvam HTTP {status}"


def test_unknown_provider_result_does_not_redial(isolated_db, monkeypatch):  # noqa: F811
    configure_sarvam(monkeypatch)
    execution = str(uuid4())
    phone = "+919876543210"
    attempts = []
    correlation = None

    def provider(path, key, payload=None):
        attempts.append(path)
        if path.endswith("/outbounds"):
            raise sarvam_voice.ProviderError("Sarvam response unavailable")
        assert "/attempts?" in path
        return {"items": [{"attempt_id": execution, "channel_direction": "outbound", "user_contact": phone,
                           "agent_variables": {"payrecover_call_id": correlation}}]}

    monkeypatch.setattr(sarvam_voice, "provider_request", provider)
    with TestClient(app, headers={"Origin": origin}) as client:
        owner = register(client, "unknown-dial-owner")
        org = client.get(API + "/auth/me", headers=owner).json()["organization"]["id"]
        monkeypatch.setenv("SARVAM_PAYRECOVER_WORKSPACE_ID", org)
        buyer = client.post(API + "/buyers", headers=owner, json={"name": "Customer", "phone": phone}).json()
        bill = invoice(client, owner, buyer["id"], "UNKNOWN-DIAL", date(2025, 2, 1))
        endpoint = f"{API}/voice/live/invoices/{bill}"
        body = {"request_id": str(uuid4()), "authorized": True, "phone": phone}
        call = client.post(endpoint, headers=owner, json=body).json()
        assert call["status"] == "uncertain"
        assert client.post(endpoint, headers=owner, json=body).json() == call
        assert client.post(endpoint, headers=owner, json={**body, "request_id": str(uuid4())}).status_code == 409
        live_voice.advance_live_calls()
        assert len(attempts) == 1
        recovery = f"{API}/voice/live/calls/{call['id']}/recover"
        correlation = str(uuid4())
        assert client.post(recovery, headers=owner, json={"execution_id": execution}).status_code == 409
        correlation = call["id"]
        restored = client.post(recovery, headers=owner, json={"execution_id": execution})
        assert restored.status_code == 200
        assert restored.json()["provider_execution_id"] == execution
        assert sum(path.endswith("/outbounds") for path in attempts) == 1
