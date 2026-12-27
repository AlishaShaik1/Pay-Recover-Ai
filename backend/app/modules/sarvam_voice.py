"""Sarvam Samvaad instant outbound calls and authenticated analytics."""
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

IDENTIFIER = r"[a-zA-Z0-9_-]{1,128}"


@dataclass(frozen=True)
class SarvamConfig:
    key: str
    org: str
    workspace: str
    agent: str
    version: int
    connection: str
    caller: str
    payrecover_workspace: str

    @property
    def outbound_path(self):
        return f"/api/outbounds/v1/orgs/{self.org}/workspaces/{self.workspace}/outbounds"

    def analytics_path(self, agent):
        return f"/api/analytics/v1/{self.org}/{self.workspace}/{quote(agent, safe='')}"


def configuration():
    key, org, workspace, agent, version, connection, caller, payrecover_workspace = (
        os.environ.get("SARVAM_" + name, "").strip()
        for name in ("API_KEY", "ORG_ID", "WORKSPACE_ID", "AGENT_ID", "AGENT_VERSION",
                     "CONNECTION_ID", "FROM_PHONE", "PAYRECOVER_WORKSPACE_ID")
    )
    if (not key or not all(re.fullmatch(IDENTIFIER, item) for item in (org, workspace, agent, connection, payrecover_workspace))
            or not re.fullmatch(r"[1-9][0-9]{0,8}", version)
            or not re.fullmatch(r"\+[1-9][0-9]{7,14}", caller)):
        return None
    return SarvamConfig(key, org, workspace, agent, int(version), connection, caller, payrecover_workspace)


class ProviderError(Exception):
    def __init__(self, message, *, rejected=False):
        super().__init__(message)
        self.rejected = rejected


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def provider_request(path, key, payload=None):
    request = Request("https://apps.sarvam.ai" + path,
                      data=json.dumps(payload).encode() if payload is not None else None,
                      headers={"X-API-Key": key, "Content-Type": "application/json"})
    try:
        with build_opener(NoRedirect).open(request, timeout=12) as response:
            raw = response.read(512 * 1024 + 1)
        if len(raw) > 512 * 1024:
            raise ValueError("Oversized response")
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError("Invalid response")
        return result
    except HTTPError as error:
        with error:
            reason = f"Sarvam HTTP {error.code}"
        raise ProviderError(reason, rejected=error.code in {400, 401, 402, 403, 404, 422, 429}) from None
    except (URLError, OSError, ValueError):
        raise ProviderError("Sarvam response unavailable") from None


def start_attempt(config, phone, variables):
    response = provider_request(config.outbound_path, config.key, {
        "app_config": {
            "app_id": config.agent,
            "app_version": config.version,
            "connection_config": {"connection_id": config.connection, "agent_phone_number": config.caller},
            "agent_variables": variables,
        },
        "user_config": {"user_phone_number": phone},
    })
    attempt_id = response.get("attempt_id")
    if not isinstance(attempt_id, str) or not re.fullmatch(IDENTIFIER, attempt_id):
        raise ProviderError("Sarvam did not return a valid attempt ID")
    return attempt_id


def get_attempt(config, agent, attempt_id, phone, created_at, stamp, *, correlation=None):
    def iso(seconds):
        return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds")

    filters = [{"field": "attempt_id", "operator": "equals", "value": attempt_id}]
    query = urlencode({"start_datetime": iso(created_at - 120), "end_datetime": iso(min(stamp + 60, created_at + 86400)),
                       "filter_conditions": json.dumps(filters), "limit": 2})
    result = provider_request(f"{config.analytics_path(agent)}/attempts?{query}", config.key)
    items = result.get("items")
    matched = [item for item in items if isinstance(item, dict) and item.get("attempt_id") == attempt_id
               and item.get("channel_direction") == "outbound" and item.get("user_contact") == phone] if isinstance(items, list) else []
    if len(matched) != 1:
        return None
    attempt = matched[0]
    if correlation is not None:
        variables = attempt.get("agent_variables")
        if not isinstance(variables, dict) or variables.get("payrecover_call_id") != correlation:
            return None
    return attempt


def get_transcript(config, agent, interaction_id, stamp):
    if not isinstance(interaction_id, str) or not re.fullmatch(r"[0-9]{8}/" + IDENTIFIER, interaction_id):
        return []
    response = provider_request(f"{config.analytics_path(agent)}/transcripts/{quote(interaction_id, safe='')}", config.key)
    if response.get("interaction_id") != interaction_id or not isinstance(response.get("messages"), list):
        return []
    turns = []
    for message in response["messages"][:500]:
        if not isinstance(message, dict):
            continue
        text = message.get("content")
        speaker = {"user": "caller", "assistant": "assistant"}.get(str(message.get("role")))
        if speaker and isinstance(text, str) and text.strip():
            turns.append({"speaker": speaker, "text": text.strip()[:4000], "at": stamp})
    return turns
