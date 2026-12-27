import json
import os
from dataclasses import dataclass
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID

import jwt

from app.db import now

LAB_MODES = ("lab_rest", "lab_browser")


class PortalUnavailable(Exception):
    pass


class LabConfigurationError(PortalUnavailable):
    def __init__(self, message: str, *, status: str):
        super().__init__(message)
        self.status = status


class PortalRejected(Exception):
    pass


@dataclass(frozen=True)
class RemoteReceipt:
    reference: str
    status: str
    submitted_at: int
    reviewed_at: int | None

    @classmethod
    def parse(cls, data):
        try:
            if data["status"] not in ("pending", "accepted", "rejected"):
                raise ValueError
            return cls(str(UUID(data["reference"])), data["status"], int(data["submitted_at"]),
                       int(data["reviewed_at"]) if data["reviewed_at"] is not None else None)
        except (KeyError, ValueError, TypeError) as error:
            raise PortalUnavailable("Invalid receipt from lab") from error


class ExternalPortalConnector(Protocol):
    def health(self, org: str) -> str: ...

    def submit(self, org: str, operation: str, deadline: int, contents: bytes, media_type: str) -> RemoteReceipt: ...

    def lookup(self, org: str, operation: str) -> RemoteReceipt | None: ...

    def review(self, org: str, operation: str, status: str) -> RemoteReceipt: ...


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class LabREST:
    def __init__(self):
        origin = os.getenv("AP_LAB_ORIGIN", "").rstrip("/")
        self.secret = os.getenv("AP_LAB_SECRET", "")
        if not origin or not self.secret:
            raise LabConfigurationError("Set AP_LAB_ORIGIN and AP_LAB_SECRET", status="not_configured")
        try:
            parsed = urlsplit(origin)
            port = parsed.port
        except ValueError as error:
            raise LabConfigurationError("Invalid AP lab origin", status="invalid_configuration") from error
        if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "::1"} or not port
                or parsed.path or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise LabConfigurationError("Configure a numeric loopback AP lab origin", status="invalid_configuration")
        self.origin = origin
        if len(self.secret) < 32:
            raise LabConfigurationError("AP lab secret must be at least 32 characters", status="invalid_configuration")

    def auth(self, org):
        token = jwt.encode({"sub": org, "aud": "payrecover-ap-lab", "exp": now() + 45}, self.secret, algorithm="HS256")
        return {"Authorization": "Bearer " + token}

    def request(self, org, path, *, method="GET", contents=None, media_type=None):
        headers = self.auth(org)
        if media_type:
            headers["Content-Type"] = media_type
        try:
            opener = build_opener(ProxyHandler({}), NoRedirects())
            with opener.open(Request(self.origin + path, data=contents, headers=headers, method=method), timeout=6) as response:
                return json.load(response)
        except HTTPError as error:
            if error.code == 404 and method == "GET":
                return None
            if error.code in {401, 403, 413, 422}:
                raise PortalRejected(f"Lab rejected the request (HTTP {error.code})") from error
            raise PortalUnavailable(f"Lab responded with HTTP {error.code}") from error
        except (URLError, OSError, ValueError) as error:
            raise PortalUnavailable("Could not get a response from the lab") from error

    def health(self, org):
        data = self.request(org, f"/health/{org}")
        try:
            if data["status"] == "ready":
                return str(UUID(data["instance"]))
        except (KeyError, TypeError, ValueError):
            pass
        raise PortalUnavailable("Lab identity could not be verified")

    def submit(self, org, operation, deadline, contents, media_type):
        return RemoteReceipt.parse(self.request(org, f"/receipts/{org}/{operation}?deadline={deadline}",
                                                method="PUT", contents=contents, media_type=media_type))

    def lookup(self, org, operation):
        data = self.request(org, f"/receipts/{org}/{operation}")
        return RemoteReceipt.parse(data) if data is not None else None

    def review(self, org, operation, status):
        return RemoteReceipt.parse(self.request(org, f"/receipts/{org}/{operation}/decision?status={status}", method="POST"))


class LabBrowser(LabREST):
    def interact(self, org, path, upload=None):
        try:
            from playwright.sync_api import Error, sync_playwright
        except ImportError as error:
            raise PortalUnavailable("Playwright is not installed") from error
        try:
            with sync_playwright() as playwright:
                channel = os.getenv("AP_LAB_BROWSER_CHANNEL") or None
                browser = playwright.chromium.launch(headless=True, channel=channel, timeout=8000)
                try:
                    context = browser.new_context(extra_http_headers=self.auth(org), service_workers="block")
                    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(self.origin + "/") else route.abort())
                    page = context.new_page()
                    page.set_default_timeout(5000)
                    response = page.goto(self.origin + path, wait_until="domcontentloaded")
                    if response is None:
                        raise PortalUnavailable("No lab browser response")
                    if response.status == 404 and upload is None:
                        return None
                    code = response.status
                    if code == 200 and upload is not None:
                        contents, media_type = upload
                        extension = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}[media_type]
                        page.get_by_label("Invoice file").set_input_files({"name": "invoice." + extension,
                                                                             "mimeType": media_type, "buffer": contents})
                        page.get_by_role("button", name="Submit invoice").click()
                        code = int(page.locator("output[data-code]").get_attribute("data-code"))
                    if code in {401, 403, 413, 422}:
                        raise PortalRejected(f"Lab rejected the request (HTTP {code})")
                    if code != 200:
                        raise PortalUnavailable(f"Lab browser responded with HTTP {code}")
                    return RemoteReceipt.parse(json.loads(page.locator("output").text_content()))
                finally:
                    browser.close()
        except (Error, ValueError) as error:
            raise PortalUnavailable("Could not verify the lab browser response") from error

    def submit(self, org, operation, deadline, contents, media_type):
        result = self.interact(org, f"/browser/{org}/{operation}?deadline={deadline}", (contents, media_type))
        if result is None:
            raise PortalUnavailable("No browser receipt was returned")
        return result

    def lookup(self, org, operation):
        return self.interact(org, f"/browser/{org}/{operation}/status")


def lab_connector(mode, org=None, expected_instance=None) -> ExternalPortalConnector:
    connector = {"lab_rest": LabREST, "lab_browser": LabBrowser}[mode]()
    if org is not None and (not expected_instance or connector.health(org) != expected_instance):
        raise PortalUnavailable("The configured lab does not match the original connection")
    return connector
