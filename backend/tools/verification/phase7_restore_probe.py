"""Write or verify synthetic records in the disposable Phase 7 restore drill."""
import hashlib
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from statistics import median
from time import perf_counter

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import func, select


def load_probe():
    from app.db import Session
    from app.main import app
    from app.modules.identity.router import origin
    from app.modules.receivables.invoice_models import Invoice
    from app.workers import celery, run_foundation_check
    from celery.contrib.testing.worker import start_worker
    from test_collections import API, buyer
    from test_foundation import register
    from test_phase7 import BoundedWorker
    from app.modules.automation.application import dispatch
    from uuid import uuid4
    from time import sleep
    import platform

    accounts = []
    with TestClient(app, headers={"Origin": origin}) as client:
        for i, count in enumerate((3334, 3333, 3333)):
            headers = register(client, f"load-{i}")
            org = client.get(API + "/auth/me", headers=headers).json()["organization"]["id"]
            buyer_id = buyer(client, headers, f"load-{i}@buyer.example.com")
            accounts.append((headers, org, count))
            with Session.begin() as db:
                db.execute(Invoice.__table__.insert(), [
                    dict(organization_id=org, buyer_id=buyer_id, number=f"LOAD-{n}",
                         total_minor=10000, issue_date=date(2025, 1, 1), due_date=date(2025, 2, 1),
                         fiscal_year=2024) for n in range(500 if i == 0 else 0, count)
                ])
            if i == 0:
                csv = "buyer_id,number,issue_date,due_date,total\n" + "".join(
                    f"{buyer_id},LOAD-{n},2025-01-01,2025-02-01,100.00\n" for n in range(500))
                started = perf_counter()
                result = client.post(API + "/imports/invoices?confirm=true",
                                     headers={**headers, "Content-Type": "text/csv"}, content=csv)
                assert result.is_success and result.json()["accepted"] == 500, result.text[:300]
                print(f"500-row invoice import took {perf_counter() - started:.2f}s")

        def read(index):
            headers, _, count = accounts[index % 3]
            start = perf_counter()
            result = client.get(API + "/dashboard/ageing", headers=headers)
            assert result.json()["outstanding"] == f"{count * 100}.00"
            return (perf_counter() - start) * 1000

        queue = "load-" + uuid4().hex
        with start_worker(celery, pool="solo", queues=[queue], perform_ping_check=False, WorkController=BoundedWorker):
            started = perf_counter()
            with ThreadPoolExecutor(max_workers=10) as pool:
                requests = list(pool.submit(read, index) for index in range(50))
                headers, org, _ = accounts[0]
                job_start = perf_counter()
                job = client.post(API + "/jobs/foundation-check", headers=headers).json()
                dispatch(lambda key: run_foundation_check.apply_async(args=[key, org], queue=queue))
                while client.get(API + "/jobs/" + job["id"], headers=headers).json()["status"] != "succeeded":
                    if perf_counter() - job_start > 60:
                        raise TimeoutError("Short job timed out under load")
                    sleep(.1)
                duration = perf_counter() - job_start
                times = sorted(request.result() for request in requests)
            print(f"{platform.processor()}, {os.cpu_count()} logical CPUs. 10k invoices, 3 workspaces, "
                  f"50 reads / 10 concurrent clients in {perf_counter()-started:.2f}s. "
                  f"Median {median(times):.1f}ms, p95 {times[47]:.1f}ms, short job {duration:.2f}s.")


def run(mode, manifest):
    if not os.getenv("PAYRECOVER_TEST_POSTGRES_URL") or os.environ["DATABASE_URL"] != os.environ["PAYRECOVER_TEST_POSTGRES_URL"]:
        raise ValueError("A disposable Phase 7 PostgreSQL database is required")
    backend = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(backend), str(backend / "tests")]
    from app.db import Session
    from app.main import app
    from app.modules.automation.application import complete, dispatch
    from app.modules.identity.router import origin
    from app.modules.receivables.invoice_models import Invoice
    from test_collections import API, buyer, invoice
    from test_foundation import PASSWORD, register
    from test_recovery import evidence_pdf

    if mode == "load":
        load_probe()
        return
    with TestClient(app, headers={"Origin": origin}) as client:
        if mode == "seed":
            command.upgrade(Config(str(backend / "alembic.ini")), "head")
            owner = register(client, "restore-owner")
            register(client, "restore-outsider")
            buyer_id = buyer(client, owner, "restore-buyer@example.com")
            contents = evidence_pdf("Restore verification: INR 1000.00")
            doc = client.post(API + "/invoice-documents", headers={**owner, "Content-Type": "application/pdf"}, content=contents)
            doc.raise_for_status()
            doc_id = doc.json()["id"]
            dispatch(complete)
            invoice(client, owner, buyer_id, "RESTORE-7", date(2025, 2, 1), doc_id)
            manifest.write_text(json.dumps({"id": doc_id, "hash": hashlib.sha256(contents).hexdigest()}))
            return
        data = json.loads(manifest.read_text())
        route = API + "/invoice-documents/" + data["id"] + "/download"
        for tag in ("restore-outsider", "restore-owner"):
            login = client.post(API + "/auth/login", json={"email": tag + "@example.com", "password": PASSWORD})
            login.raise_for_status()
            headers = {"Authorization": "Bearer " + login.json()["access_token"]}
            response = client.get(route, headers=headers)
            if tag == "restore-outsider":
                assert response.status_code == 404
            else:
                response.raise_for_status()
                assert hashlib.sha256(response.content).hexdigest() == data["hash"]
        org = client.get(API + "/auth/me", headers=headers).json()["organization"]["id"]
        with Session() as db:
            expected = db.scalar(select(func.sum(Invoice.total_minor - Invoice.paid_minor)).where(Invoice.organization_id == org))
        assert expected == 100000

        def measure(_):
            start = perf_counter()
            response = client.get(API + "/dashboard/ageing", headers=headers)
            assert response.json()["outstanding"] == f"{expected / 100:.2f}"
            return (perf_counter() - start) * 1000

        with ThreadPoolExecutor(max_workers=4) as pool:
            elapsed = sorted(pool.map(measure, range(40)))
        print(f"Restored invoice and evidence verified. Dashboard, 40 requests / 4 clients: "
              f"median {median(elapsed):.1f} ms, p95 {elapsed[37]:.1f} ms.")


if __name__ == "__main__":
    mode, filename = sys.argv[1:]
    if mode not in ("seed", "verify", "load"):
        raise SystemExit("Expected seed, verify or load")
    run(mode, Path(filename))
