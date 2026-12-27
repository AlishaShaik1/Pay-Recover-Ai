import argparse
import faulthandler
import logging
import os
import time
from pathlib import Path

from celery import Celery
from sqlalchemy import select
from dotenv import load_dotenv
from app.db import Session, processing_workspace
from app.modules.automation.models import Event
from app.modules.ap import track_portals
from app.modules.buyer_due import buyer_due_sweep
from app.modules.collections_service import collections_sweep

from app.modules.automation.application import complete, dispatch
from app.modules.identity.models import Organization
from app.modules.receivables.extraction import groq_configured
from app.modules.receivables.phase2 import monitor_overdue
from app.modules.voice_service import advance_voice_sessions
from app.modules.live_voice import advance_live_calls
from app.modules.receipt_matching import receipt_match_sweep

load_dotenv()
_backend_dir = Path(__file__).resolve().parent.parent
load_dotenv(_backend_dir / ".env")
load_dotenv(_backend_dir.parent / ".env")

celery = Celery("payrecover", broker=os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0"))
celery.conf.update(
    task_serializer="json", accept_content=["json"], task_ignore_result=True,
    broker_connection_retry_on_startup=True, task_publish_retry=False,
    beat_schedule={
        "recover-outbox": {"task": "payrecover.sweep", "schedule": 30.0},
        "voice-simulations": {"task": "payrecover.advance_voice", "schedule": 2.0},
    },
)


def monitor_collections():
    collections_sweep("portal")
    if os.getenv("COLLECTIONS_SANDBOX_ENABLED") == "1":
        collections_sweep("sandbox")


def workspaces():
    with Session() as db:
        return list(db.scalars(select(Organization.id)))


@celery.task(name="payrecover.foundation_check", acks_late=True)
def run_foundation_check(event_id, organization_id=None):
    # Older broker messages carry only an event ID. Resolve those under
    # each workspace's policies before handing them to the existing handler.
    for org in [organization_id] if organization_id else workspaces():
        with processing_workspace(org):
            with Session() as db:
                found = db.scalar(select(Event.id).where(Event.id == event_id, Event.organization_id == org))
            if found:
                return complete(event_id)
    return False


def publish_pending(org, batch_size=20):
    dispatch(lambda event_id: run_foundation_check.delay(event_id, org), batch_size=batch_size)


@celery.task(name="payrecover.sweep")
def sweep():
    for org in workspaces():
        with processing_workspace(org):
            publish_pending(org)
            monitor_overdue(org)
            track_portals()
            receipt_match_sweep(org)
            buyer_due_sweep(org)
            monitor_collections()


@celery.task(name="payrecover.advance_voice")
def advance_voice():
    for org in workspaces():
        with processing_workspace(org):
            advance_voice_sessions()
            advance_live_calls()


def main():
    faulthandler.enable()
    parser = argparse.ArgumentParser()
    parser.add_argument("--inline", action="store_true", help="Local SQLite mode without Redis")
    options = parser.parse_args()
    if options.inline and os.getenv("APP_ENV") == "production":
        parser.error("Inline mode is for local development")
    logging.basicConfig(level=logging.INFO)
    if options.inline:
        logging.info("PayRecover local worker is running. Groq analysis is %s.",
                     "configured" if groq_configured() else "unconfigured")
    next_monitor = 0.0
    while True:
        try:
            # Process one event per cycle so Groq API calls remain sequential
            # and the per-key rate limit is not exhausted by a burst of requests.
            if options.inline:
                dispatch(complete, batch_size=1)
            else:
                for org in workspaces():
                    with processing_workspace(org):
                        publish_pending(org, batch_size=1)
            if options.inline:
                advance_voice_sessions()
                advance_live_calls()
            if options.inline and time.monotonic() >= next_monitor:
                monitor_overdue()
                track_portals()
                receipt_match_sweep()
                buyer_due_sweep()
                monitor_collections()
                next_monitor = time.monotonic() + 30
        except Exception:
            logging.exception("Outbox dispatch failed. Pending work remains in the database.")
        time.sleep(2)


if __name__ == "__main__":
    main()
