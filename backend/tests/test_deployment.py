import subprocess
from types import SimpleNamespace

import pytest
from PIL import Image
from fastapi.testclient import TestClient
from redis import Redis
from redis.exceptions import TimeoutError

from app.main import app
from app.modules.receivables import document_text
from test_foundation import isolated_db  # noqa: F401


def test_linux_scan_ocr_failures_and_text(monkeypatch):
    monkeypatch.setattr(document_text.sys, "platform", "linux")
    monkeypatch.setattr(document_text.shutil, "which", lambda name: None)
    with Image.new("RGB", (40, 40), "white") as image:
        with pytest.raises(document_text.OCRUnavailable, match="Install Tesseract"):
            document_text.recognize_image(image)
        monkeypatch.setattr(document_text.shutil, "which", lambda name: "/usr/bin/tesseract")

        def invoke(args, **kwargs):
            assert args == ["/usr/bin/tesseract", "stdin", "stdout", "-l", "eng", "--psm", "3"]
            assert kwargs["input"].startswith(b"\x89PNG")
            assert kwargs["timeout"] == 30
            return SimpleNamespace(returncode=0, stdout=b"Invoice TEST-42\nTotal INR 1000.00\n")

        monkeypatch.setattr(document_text.subprocess, "run", invoke)
        assert document_text.recognize_image(image) == "Invoice TEST-42\nTotal INR 1000.00"
        monkeypatch.setattr(document_text.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=1))
        with pytest.raises(document_text.OCRUnavailable, match="Server OCR failed"):
            document_text.recognize_image(image)

        def timeout(*args, **kwargs):
            raise subprocess.TimeoutExpired("tesseract", 30)

        monkeypatch.setattr(document_text.subprocess, "run", timeout)
        with pytest.raises(document_text.OCRUnavailable, match="could not finish"):
            document_text.recognize_image(image)


def test_readiness_bounds_redis_wait_and_closes_connection(isolated_db, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CELERY_BROKER_URL", "redis://127.0.0.1:1")
    closed = []

    class Unreachable:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            closed.append(True)

        def ping(self):
            raise TimeoutError("Synthetic unavailable broker")

    def connect(url, **kwargs):
        assert kwargs == {"socket_connect_timeout": 2, "socket_timeout": 2}
        return Unreachable()

    monkeypatch.setattr(Redis, "from_url", connect)
    with TestClient(app) as client:
        response = client.get("/ready")
        assert response.status_code == 503
        assert response.json()["detail"]["broker"] == "unavailable"
        assert closed == [True]
