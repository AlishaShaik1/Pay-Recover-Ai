import logging

from sqlalchemy import select, update

from app.db import Session, now, worker_workspace
from app.modules.ap import HANDLER as AP_HANDLER, process_delivery as process_ap_delivery
from app.modules.automation.models import Delivery, Event, Job, ProcessedEvent
from app.modules.receivables.buyer_resolution import link_extracted_buyer, lock_buyer_directory
from app.modules.receivables.extraction import HANDLER as PDF_HANDLER, LEGACY_HANDLER, analysis_failure, extract_document
from app.modules.receivables.invoice_models import Document
from app.modules.receivables.object_storage import StorageUnavailable, read_document
from app.modules.voice_service import FOLLOWUP_HANDLER

HANDLER = "foundation_check"
DOCUMENT_HANDLERS = (PDF_HANDLER, LEGACY_HANDLER)
SUPPORTED_HANDLERS = (HANDLER, AP_HANDLER, "collections_reconciliation", "recovery_analysis", FOLLOWUP_HANDLER, *DOCUMENT_HANDLERS)
MAX_RATE_LIMIT_ATTEMPTS = 3
MAX_RATE_LIMIT_DELAY_SECONDS = 300
logger = logging.getLogger(__name__)


def enqueue(db, organization_id, user_id, *, handler=HANDLER, commit=True):
    job = Job(organization_id=organization_id, requested_by=user_id)
    db.add(job)
    db.flush()
    event = Event(organization_id=organization_id, job_id=job.id, kind=handler + ".requested")
    db.add(event)
    db.flush()
    db.add(Delivery(event_id=event.id, handler=handler))
    if commit:
        db.commit()
    return job


def dispatch(publish, batch_size=20):
    """Pick due deliveries and publish them for processing.

    batch_size=20 is kept as the default so callers (including tests) that do
    not pass an explicit size continue to process a full batch.  The inline
    local worker passes batch_size=1 so that it processes one invoice at a
    time, keeping Groq API calls sequential and well below the rate limit.
    """
    with Session() as db, db.begin():
        query = select(Delivery.event_id, Delivery.handler).where(
            Delivery.handler.in_(SUPPORTED_HANDLERS), Delivery.completed_at.is_(None),
            Delivery.next_attempt_at <= now(),
        )
        if org := worker_workspace.get():
            query = query.join(Event, Event.id == Delivery.event_id).where(Event.organization_id == org)
        due = db.execute(query.order_by(Delivery.next_attempt_at).limit(batch_size)).all()

    for event_id, handler in due:
        with Session() as db, db.begin():
            claimed = db.execute(update(Delivery).where(
                Delivery.event_id == event_id, Delivery.handler.in_(SUPPORTED_HANDLERS),
                Delivery.completed_at.is_(None), Delivery.next_attempt_at <= now(),
            ).values(next_attempt_at=now() + (600 if handler == "recovery_analysis" else 180 if handler in DOCUMENT_HANDLERS else 30),
                     attempts=Delivery.attempts + 1)).rowcount
        if claimed:
            publish(event_id)


def complete(event_id):
    with Session() as db:
        event = db.get(Event, event_id)
        if event is not None and event.kind == AP_HANDLER + ".requested":
            return process_ap_delivery(event_id)
        if event is not None and event.kind == "recovery_analysis.requested":
            from app.modules.recovery_agents import process
            return process(event_id)
    # Load input first so model calls run outside the database write transaction.
    with Session() as db:
        source = db.execute(select(Document.contents, Document.media_type, Document.vision_consent,
                                   Document.organization_id, Document.sha256,
                                   Delivery.handler, Delivery.attempts, Document.extraction)
                            .join(Event, (Event.job_id == Document.job_id)
                                  & (Event.organization_id == Document.organization_id))
                            .join(Delivery, Delivery.event_id == Event.id)
                            .where(Event.id == event_id, Delivery.handler.in_(DOCUMENT_HANDLERS),
                                   Delivery.completed_at.is_(None))).one_or_none()
    if source is not None and (source.extraction or {}).get("analysis_error", {}).get("retry_at", 0) > now():
        return False
    if source is not None:
        logger.info("Processing invoice analysis event %s (attempt %s)", event_id, source.attempts)
    # An older outbox entry only authorized the previous provider.
    extraction = None
    if source is not None:
        try:
            contents = read_document(source.organization_id, source.sha256, source.contents)
            extraction = extract_document(contents, source.media_type,
                                          source.vision_consent and source.handler == PDF_HANDLER)
        except StorageUnavailable as error:
            extraction = analysis_failure("document_storage_unavailable", str(error))
    with Session() as db, db.begin():
        timestamp = now()
        retry_after = (extraction or {}).get("analysis_error", {}).get("retry_after_seconds")
        if retry_after and retry_after <= MAX_RATE_LIMIT_DELAY_SECONDS and source.attempts < MAX_RATE_LIMIT_ATTEMPTS:
            retry_at = timestamp + retry_after
            deferred = db.execute(update(Delivery).where(
                Delivery.event_id == event_id, Delivery.handler == source.handler,
                Delivery.completed_at.is_(None), Delivery.attempts == source.attempts,
            ).values(next_attempt_at=retry_at)).rowcount
            if deferred:
                extraction["analysis_error"]["retry_at"] = retry_at
                db.execute(update(Document).where(
                    Document.job_id == select(Event.job_id).where(Event.id == event_id).scalar_subquery(),
                    Document.status == "queued",
                ).values(extraction=extraction))
                logger.info("Invoice analysis event %s will retry in %s seconds after a Groq rate limit",
                            event_id, retry_after)
            return bool(deferred)
        claimed = db.execute(update(Delivery).where(
            Delivery.event_id == event_id, Delivery.handler.in_(SUPPORTED_HANDLERS),
            Delivery.completed_at.is_(None),
        ).values(completed_at=timestamp).returning(Delivery.handler)).scalar_one_or_none()
        if claimed is None:
            return False
        event = db.get(Event, event_id)
        job_status = "succeeded"
        if claimed == "collections_reconciliation":
            from app.modules.collections_service import reconcile_collection_cases
            reconcile_collection_cases(db, event.organization_id)
        if claimed == FOLLOWUP_HANDLER:
            from app.modules.voice_service import route_followup
            if not route_followup(db, event):
                job_status = "failed"
        if claimed in DOCUMENT_HANDLERS:
            if extraction is not None:
                if extraction.get("fields", {}).get("buyer"):
                    lock_buyer_directory(db, event.organization_id)
                document = db.execute(update(Document).where(
                    Document.job_id == event.job_id, Document.organization_id == event.organization_id,
                    Document.status == "queued",
                ).values(extraction=extraction,
                         vision_consent=source.vision_consent and claimed == PDF_HANDLER,
                         status="rejected" if extraction.get("rejected") else "needs_review")
                    .returning(Document)).scalar_one_or_none()
                if document is not None and document.vision_consent and document.status == "needs_review":
                    document.extraction = link_extracted_buyer(db, event.organization_id, extraction)
                if document is not None and (extraction.get("analysis_error") or extraction.get("rejected")):
                    job_status = "failed"
                    failure_code = extraction.get("analysis_error", {}).get("code", "document_rejected")
                    logger.warning("Invoice analysis failed for job %s (%s)", event.job_id, failure_code)
        job = db.scalar(select(Job).where(Job.id == event.job_id, Job.organization_id == event.organization_id))
        job.status = job_status
        job.completed_at = timestamp
        db.add(ProcessedEvent(event_id=event_id, handler=claimed, processed_at=timestamp))
    return True
