import asyncio
import logging
import os
from collections import Counter
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from time import monotonic
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.modules.automation import router as automation
from app.modules.ap import router as ap
from app.modules.collections_routes import router as collections_router
from app.modules.buyer_mail import router as buyer_mail
from app.modules.buyer_payments import router as buyer_payments
from app.modules.buyer_portal import router as buyer_portal
from app.modules.identity import router as identity
from app.modules.portal_notifications import router as portal_notifications
from app.modules.identity.models import Organization
from app.modules.identity.router import Db
from app.modules.receivables import router as receivables
from app.modules.receivables.phase2 import router as phase2
from app.modules.voice_routes import router as voice
from app.modules.live_voice import router as live_voice
from app.modules.recovery_routes import router as recovery
from app.modules.recovery_exchange import router as recovery_exchange

load_dotenv()
_backend_dir = Path(__file__).resolve().parent.parent
load_dotenv(_backend_dir / ".env")
load_dotenv(_backend_dir.parent / ".env")

logger = logging.getLogger("uvicorn.error")
POLL_ROUTES = {
    "/portal-notifications/buyer/{buyer_id}",
    "/portal-notifications/workspace",
    "/voice/sessions",
}
POLL_LOG_INTERVAL = 60
poll_counts: Counter[tuple[str, int]] = Counter()


def log_poll_summary():
    for (route, status), count in sorted(poll_counts.items()):
        logger.info("GET %s status=%d requests=%d (poll summary)", route, status, count)
    poll_counts.clear()


async def summarize_polls():
    while True:
        await asyncio.sleep(POLL_LOG_INTERVAL)
        log_poll_summary()


@asynccontextmanager
async def lifespan(app: FastAPI):
    access_logger = logging.getLogger("uvicorn.access")
    access_was_disabled = access_logger.disabled
    access_logger.disabled = True
    summary = asyncio.create_task(summarize_polls())
    try:
        yield
    finally:
        summary.cancel()
        with suppress(asyncio.CancelledError):
            await summary
        log_poll_summary()
        access_logger.disabled = access_was_disabled


app = FastAPI(title="PayRecover AI", version="0.1.0", lifespan=lifespan)
app.include_router(recovery_exchange, prefix="/api/v1")


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = str(uuid4())
    started = monotonic()
    try:
        response = await call_next(request)
    except Exception:
        route = getattr(request.scope.get("route"), "path", "unmatched")
        logger.error("%s %s status=500 request_id=%s duration_ms=%.1f",
                     request.method, route, request_id, (monotonic() - started) * 1000)
        raise
    response.headers["X-Request-ID"] = request_id
    if request.url.path.startswith("/api/v1/"):
        response.headers["Cache-Control"] = "no-store"
    route = getattr(request.scope.get("route"), "path", "unmatched")
    status = response.status_code
    duration = (monotonic() - started) * 1000
    message = "%s %s status=%d request_id=%s duration_ms=%.1f"
    args = (request.method, route, status, request_id, duration)
    if request.method == "GET" and route in POLL_ROUTES and 200 <= status < 300 and duration < 1000:
        poll_counts[(route, status)] += 1
        logger.debug(message, *args)
    else:
        logger.log(logging.ERROR if status >= 500 else logging.WARNING if status >= 400 else logging.INFO,
                   message, *args)
    return response


@app.get("/health")
@app.get("/api/v1/health", include_in_schema=False)
def health():
    return {"status": "ok"}


@app.get("/ready")
@app.get("/api/v1/ready", include_in_schema=False)
def ready(db: Db):
    checks = {"database": "ready"}
    try:
        db.execute(select(Organization.id).limit(1))
    except SQLAlchemyError:
        checks["database"] = "unavailable"
    if broker := os.getenv("CELERY_BROKER_URL"):
        from redis import Redis
        try:
            with Redis.from_url(broker, socket_connect_timeout=2, socket_timeout=2) as connection:
                connection.ping()
            checks["broker"] = "ready"
        except Exception:
            checks["broker"] = "unavailable"
    if not all(value == "ready" for value in checks.values()):
        raise HTTPException(503, checks)
    return checks


app.include_router(identity.router, prefix="/api/v1")
app.include_router(automation.router, prefix="/api/v1")
app.include_router(receivables.router, prefix="/api/v1")
app.include_router(phase2, prefix="/api/v1")
app.include_router(ap, prefix="/api/v1")
app.include_router(buyer_mail, prefix="/api/v1")
app.include_router(buyer_portal, prefix="/api/v1")
app.include_router(buyer_payments, prefix="/api/v1")

app.include_router(collections_router, prefix="/api/v1")
app.include_router(portal_notifications, prefix="/api/v1")
app.include_router(voice, prefix="/api/v1")
app.include_router(live_voice, prefix="/api/v1")
app.include_router(recovery, prefix="/api/v1")

