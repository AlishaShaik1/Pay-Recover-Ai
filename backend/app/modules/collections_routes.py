from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, EmailStr, Field, StringConstraints
from sqlalchemy import String, cast, func, literal, select, update
from sqlalchemy.exc import IntegrityError

from app.db import now
from app.modules.buyer_mail import BuyerMail
from app.modules.collections_intelligence import is_acknowledgement
from app.modules.due_extensions import apply_due_extension, approved_date, extension_preview
from app.modules.buyer_payments_models import BuyerPaymentRequest
from app.modules.collections_models import (
    PORTAL_SOURCES, CollectionCase, CollectionTask, CollectionsPolicy, Communication, PaymentPromise, SandboxDelivery,
)
from app.modules.collections_service import (
    acknowledgement_messages, analyze_fixture, deliver_sandbox, extract_message_promise, lock_invoice, payment_references, reminder_block, sandbox_address, schedule_organization,
    verified_document,
)
from app.modules.identity.router import Db, Workspace
from app.modules.receivables.invoice_models import Invoice
from app.modules.receivables.models import Buyer
from app.modules.receivables.object_storage import StorageUnavailable, read_document
from app.modules.receivables.phase2 import today
from app.modules.receivables.router import Editor

router = APIRouter(prefix="/collections")
TextLine = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Subject = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180, pattern=r"^[^\r\n]+$")]
MessageBody = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]


class Fixture(BaseModel):
    sender: EmailStr
    external_id: TextLine
    thread_id: TextLine
    subject: Subject
    body: MessageBody
    invoice_reference: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] | None = None


class PolicyInput(BaseModel):
    delivery_mode: Literal["portal", "sandbox"] = "portal"
    sandbox_address: EmailStr = "collections@payrecover.example.com"
    enabled: bool
    first_after: int = Field(ge=1, le=90)
    interval_days: int = Field(ge=1, le=90)
    contact_cap: int = Field(ge=1, le=5)


def policy_view(policy):
    return {"mode": policy.delivery_mode if policy else "portal", "sandbox_address": sandbox_address(policy),
            "enabled": bool(policy and policy.enabled), "first_after": policy.first_after if policy else 1,
            "interval_days": policy.interval_days if policy else 7, "contact_cap": policy.contact_cap if policy else 2}


@router.get("/policy")
def get_policy(db: Db, member: Workspace):
    return policy_view(db.get(CollectionsPolicy, member.organization_id))


@router.put("/policy")
def set_policy(body: PolicyInput, db: Db, member: Workspace):
    if member.role not in {"owner", "admin"}:
        raise HTTPException(403, "Only workspace administrators can change collection policy")
    org = member.organization_id
    values = body.model_dump()
    if not db.execute(update(CollectionsPolicy).where(CollectionsPolicy.organization_id == org).values(**values)).rowcount:
        try:
            with db.begin_nested():
                db.add(CollectionsPolicy(organization_id=org, **values))
        except IntegrityError:
            db.execute(update(CollectionsPolicy).where(CollectionsPolicy.organization_id == org).values(**values))
    db.commit()
    return policy_view(db.get(CollectionsPolicy, org))


@router.post("/fixtures")
def ingest_fixture(body: Fixture, db: Db, member: Editor):
    org = member.organization_id
    query = select(Communication).where(Communication.organization_id == org, Communication.source == "fixture",
                                         Communication.external_id == body.external_id)
    message = db.scalar(query)
    if message is None:
        values = body.model_dump()
        values["sender"] = body.sender.lower()
        message = Communication(organization_id=org, source="fixture", context_status="review", intents=[], **values)
        try:
            db.add(message)
            db.flush()
            analyze_fixture(db, message, requested_by=member.user_id)
            db.commit()
        except IntegrityError:
            db.rollback()
            message = db.scalar(query)
            if message is None:
                raise
    if any(getattr(message, key) != value for key, value in
           {**body.model_dump(), "sender": body.sender.lower()}.items()):
        raise HTTPException(409, "Message ID was already used for different content")
    return {"id": message.id, "intents": message.intents, "context_status": message.context_status}


@router.post("/schedule")
def schedule(db: Db, member: Editor):
    created = schedule_organization(db, member.organization_id)
    db.commit()
    return {"created": created}


@router.get("/notifications")
def notifications(db: Db, member: Workspace):
    org = member.organization_id
    ignored = acknowledgement_messages(org)
    return {
        "drafts": db.scalar(select(func.count()).select_from(CollectionTask)
                            .where(CollectionTask.organization_id == org, CollectionTask.status == "draft",
                                   CollectionTask.communication_id.is_(None) | CollectionTask.communication_id.not_in(ignored))),
        "promises": db.scalar(select(func.count()).select_from(PaymentPromise)
                              .where(PaymentPromise.organization_id == org, PaymentPromise.status == "proposed")),
        "cases": db.scalar(select(func.count()).select_from(CollectionCase)
                           .where(CollectionCase.organization_id == org, CollectionCase.status == "open")),
        "communications": db.scalar(select(func.count()).select_from(Communication)
                                    .where(Communication.organization_id == org, Communication.reviewed_at.is_(None),
                                           Communication.id.not_in(ignored),
                                           (Communication.context_status != "matched") |
                                           (cast(Communication.intents, String) == '["unknown"]'))),
    }


def scoped(db, model, org, identifier):
    row = db.scalar(select(model).where(model.organization_id == org, model.id == str(identifier)))
    if row is None:
        raise HTTPException(404, "Collection record not found")
    return row


class ContextReview(BaseModel):
    decision: Literal["match", "dismiss"]
    invoice_reference: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] | None = None
    response: MessageBody | None = None


@router.post("/communications/{message_id}/review")
def review_communication(message_id: UUID, body: ContextReview, db: Db, member: Editor):
    row = scoped(db, Communication, member.organization_id, message_id)
    if row.source == "portal" and is_acknowledgement(row.body):
        raise HTTPException(409, "This acknowledgement needs no reply.")
    task_exists = db.scalar(select(CollectionTask.id).where(CollectionTask.communication_id == row.id))
    if row.context_status == "matched" and (row.intents != ["unknown"] or task_exists):
        raise HTTPException(409, "This message already has a verified context")
    claimed = db.execute(update(Communication).where(Communication.id == row.id, Communication.reviewed_at.is_(None))
                         .values(reviewed_by=member.user_id, reviewed_at=now())).rowcount
    if not claimed:
        raise HTTPException(409, "This message was already reviewed")
    db.refresh(row)
    if body.decision == "dismiss":
        row.context_status = "dismissed"
    else:
        analyze_fixture(db, row, verified_reference=body.invoice_reference, requested_by=member.user_id)
        if row.context_status != "matched":
            raise HTTPException(409, "Select an invoice belonging to the uniquely matched sender.")
        if body.response and row.source == "portal":
            db.flush()
            task = db.scalar(select(CollectionTask).where(CollectionTask.communication_id == row.id))
            task.body, task.status = body.response, "approved"
            task.approved_by, task.approved_at = member.user_id, now()
            db.flush()
            send_reviewed_reply(db, task, lock_invoice(db, member.organization_id, task.invoice_id))
    db.commit()
    return {"context_status": row.context_status}


class DraftDecision(BaseModel):
    version: int
    decision: Literal["approve", "discard"]
    subject: Subject
    body: Annotated[str, StringConstraints(strip_whitespace=True, max_length=12000)]
    new_due_date: date | None = None
    promise_date: date | None = None
    promise_amount_minor: int | None = Field(default=None, gt=0)


def send_reviewed_reply(db, task, invoice, new_due_date=None):
    if not invoice:
        raise HTTPException(409, "Invoice is unavailable.")
    from_text = approved_date(task.body, invoice.due_date)
    if new_due_date and from_text and from_text != new_due_date:
        raise HTTPException(422, "Use the same due date in the reply and the date field.")
    target = new_due_date or from_text
    if target and task.due_date != invoice.due_date:
        raise HTTPException(409, "The due date changed after this request. Review the current invoice before replying.")
    if target and not from_text:
        task.body += f"\n\nThe new invoice due date is {target.isoformat()}."
    db.flush()
    if not deliver_sandbox(db, task.id):
        raise HTTPException(409, task.reason or "Reply could not be delivered.")
    if target:
        kind = apply_due_extension(db, invoice, target)
        if kind:
            db.flush()
            db.get(BuyerMail, task.id).kind = kind


@router.post("/tasks/{task_id}/decision")
def decide_draft(task_id: UUID, body: DraftDecision, db: Db, member: Editor):
    org = member.organization_id
    task = scoped(db, CollectionTask, org, task_id)
    invoice = lock_invoice(db, org, task.invoice_id)
    if invoice is None:
        raise HTTPException(409, "Invoice is unavailable")
    claimed = db.execute(update(CollectionTask).where(
        CollectionTask.id == task.id, CollectionTask.organization_id == org,
        CollectionTask.status == "draft", CollectionTask.version == body.version,
    ).values(version=CollectionTask.version)).rowcount
    if not claimed:
        raise HTTPException(409, "This draft was already reviewed")
    source = db.get(Communication, task.communication_id) if task.communication_id else None
    if body.decision == "approve" and source and source.source == "portal":
        if is_acknowledgement(source.body) or db.scalar(acknowledgement_messages(org).where(Communication.id == source.id)):
            raise HTTPException(409, "This notification needs no reply.")
    if body.decision == "approve" and not body.body:
        raise HTTPException(422, "Write a reply before sending.")
    if body.decision == "approve" and task.kind == "reminder":
        reason = reminder_block(db, invoice, db.get(CollectionsPolicy, org), today(db, org))
        if reason or task.balance_minor != invoice.total_minor - invoice.paid_minor or task.due_date != invoice.due_date:
            raise HTTPException(409, reason or "Invoice balance or due date changed. Discard this draft.")
    status = "approved" if body.decision == "approve" else "discarded"
    task.status, task.version = status, body.version + 1
    task.subject, task.body = body.subject, body.body
    if body.decision == "approve":
        task.approved_by, task.approved_at = member.user_id, now()
        if task.kind == "response" and task.delivery_mode == "portal":
            if body.promise_date is not None or body.promise_amount_minor is not None:
                promise = db.scalar(select(PaymentPromise).where(
                    PaymentPromise.communication_id == task.communication_id,
                    PaymentPromise.organization_id == org, PaymentPromise.status == "proposed",
                ))
                if (not promise or not body.promise_date or body.promise_date < today(db, org)
                        or not body.promise_amount_minor or body.promise_amount_minor > invoice.total_minor - invoice.paid_minor):
                    raise HTTPException(422, "Enter a current or future promise date and an amount within the balance.")
                promise.promised_date, promise.amount_minor = body.promise_date, body.promise_amount_minor
                promise.status, promise.reviewed_by, promise.reviewed_at = "confirmed", member.user_id, now()
            if body.new_due_date and (not source or "extension" not in source.intents):
                raise HTTPException(422, "Select a due date on an extension request.")
            send_reviewed_reply(db, task, invoice, body.new_due_date)
            status = task.status
    db.commit()
    return {"status": status}


class PromiseDecision(BaseModel):
    decision: Literal["confirm", "dismiss"]
    promised_date: date | None = None
    amount_minor: int | None = Field(default=None, gt=0)


@router.post("/promises/{promise_id}/decision")
def review_promise(promise_id: UUID, body: PromiseDecision, db: Db, member: Editor):
    org = member.organization_id
    promise = scoped(db, PaymentPromise, org, promise_id)
    invoice = lock_invoice(db, org, promise.invoice_id)
    if body.decision == "confirm":
        if (not invoice or not body.promised_date or body.promised_date < today(db, org) or not body.amount_minor
                or body.amount_minor > invoice.total_minor - invoice.paid_minor):
            raise HTTPException(422, "Confirm a current or future date and an amount within the outstanding balance.")
    status = "confirmed" if body.decision == "confirm" else "dismissed"
    eligible = ("proposed",) if body.decision == "confirm" else ("proposed", "confirmed")
    values = {"status": status, "reviewed_by": member.user_id, "reviewed_at": now()}
    if body.decision == "confirm":
        values.update(promised_date=body.promised_date, amount_minor=body.amount_minor)
    changed = db.execute(update(PaymentPromise).where(PaymentPromise.id == promise.id, PaymentPromise.status.in_(eligible))
                         .values(**values)).rowcount
    if not changed:
        raise HTTPException(409, "This promise was already reviewed")
    db.commit()
    return {"status": status}


@router.post("/cases/{case_id}/resolve")
def resolve_case(case_id: UUID, db: Db, member: Editor):
    case = scoped(db, CollectionCase, member.organization_id, case_id)
    invoice = lock_invoice(db, member.organization_id, case.invoice_id)
    if case.kind == "dispute" and invoice:
        from app.modules.recovery_service import is_open

        if is_open(db, invoice):
            raise HTTPException(409, "Review and resolve this case in Dispute Centre")
    result = db.execute(update(CollectionCase).where(CollectionCase.id == case.id, CollectionCase.status == "open")
                        .values(status="resolved", resolved_by=member.user_id, resolved_at=now())).rowcount
    if not result:
        raise HTTPException(409, "Case was already resolved")
    db.commit()
    return {"status": "resolved"}


@router.get("/tasks/{task_id}/attachment")
def preview_attachment(task_id: UUID, db: Db, member: Workspace):
    task = scoped(db, CollectionTask, member.organization_id, task_id)
    invoice = scoped(db, Invoice, member.organization_id, task.invoice_id)
    document = verified_document(db, invoice, task.document_id) if task.document_id else None
    if document is None:
        raise HTTPException(404, "No verified attachment on this draft")
    try:
        contents = read_document(document.organization_id, document.sha256, document.contents)
    except StorageUnavailable as error:
        raise HTTPException(503, str(error)) from error
    return attachment_response(contents, document.media_type)


def attachment_response(contents, media_type):
    return Response(contents, media_type=media_type, headers={
        "Content-Disposition": "attachment", "X-Content-Type-Options": "nosniff",
    })


@router.get("/sandbox/{receipt_id}/attachment")
def delivered_attachment(receipt_id: UUID, db: Db, member: Workspace):
    receipt = scoped(db, SandboxDelivery, member.organization_id, receipt_id)
    if receipt.attachment is None:
        raise HTTPException(404, "No attachment on this sandbox message")
    return attachment_response(receipt.attachment, receipt.attachment_type)


def activity_lookup(db, model, org, ids):
    ids = {key for key in ids if key}
    if not ids:
        return {}
    return {row.id: row for row in db.scalars(select(model).where(
        model.organization_id == org, model.id.in_(ids),
    ))}


@router.get("/activity")
def activity(db: Db, member: Workspace, section: Literal["incoming", "queue", "promises", "cases", "sandbox"],
             offset: Annotated[int, Query(ge=0)] = 0, mode: Literal["portal", "sandbox"] | None = None,
             case_id: UUID | None = None, pending: bool = False):
    org = member.organization_id
    model, stamp = {
        "incoming": (Communication, Communication.received_at), "queue": (CollectionTask, CollectionTask.created_at),
        "promises": (PaymentPromise, PaymentPromise.reviewed_at), "cases": (CollectionCase, CollectionCase.created_at),
        "sandbox": (SandboxDelivery, SandboxDelivery.delivered_at),
    }[section]
    query = select(model).where(model.organization_id == org)
    ignored = acknowledgement_messages(org)
    if section == "queue":
        query = query.where(CollectionTask.communication_id.is_(None) | CollectionTask.communication_id.not_in(ignored))
        if pending:
            query = query.where(CollectionTask.status == "draft", CollectionTask.kind == "response")
    if section == "incoming":
        query = query.where(Communication.id.not_in(ignored))
        if pending:
            query = query.where(Communication.source == "portal", Communication.reviewed_at.is_(None),
                                Communication.context_status == "invoice_review")
    if section == "cases" and case_id:
        query = query.where(CollectionCase.id == str(case_id))
    if mode:
        sources = PORTAL_SOURCES if mode == "portal" else ("fixture",)
        if section == "incoming":
            query = query.where(Communication.source.in_(sources))
        elif section == "queue":
            query = query.where(CollectionTask.delivery_mode == mode)
        elif section == "sandbox":
            query = query.join(CollectionTask, CollectionTask.id == SandboxDelivery.task_id).where(CollectionTask.delivery_mode == mode)
        else:
            query = query.join(Communication, Communication.id == model.communication_id).where(
                Communication.source.in_(sources))
    if section == "promises":
        if not mode:
            query = query.join(Communication, Communication.id == PaymentPromise.communication_id)
        stamp = Communication.received_at
    if section == "promises" and mode != "sandbox":
        extracted = query.with_only_columns(
            PaymentPromise.id.label("id"), stamp.label("recorded_at"), literal("extracted").label("origin"),
        )
        confirmed = select(BuyerPaymentRequest.id, BuyerPaymentRequest.promised_at, literal("buyer_payment_request")).where(
            BuyerPaymentRequest.organization_id == org, BuyerPaymentRequest.promised_date.is_not(None),
            BuyerPaymentRequest.promised_minor.is_not(None), BuyerPaymentRequest.promised_at.is_not(None),
        )
        combined = extracted.union_all(confirmed).subquery()
        records = db.execute(select(combined).order_by(
            combined.c.recorded_at.desc().nulls_last(), combined.c.id.desc(), combined.c.origin,
        ).offset(offset).limit(26)).all()
        sources = {
            "extracted": activity_lookup(db, PaymentPromise, org, (r.id for r in records if r.origin == "extracted")),
            "buyer_payment_request": activity_lookup(
                db, BuyerPaymentRequest, org, (r.id for r in records if r.origin == "buyer_payment_request"),
            ),
        }
        rows = [sources[r.origin][r.id] for r in records if r.id in sources[r.origin]]
    else:
        rows = db.scalars(query.order_by(stamp.desc().nulls_last(), model.id.desc()).offset(offset).limit(26)).all()
    page = rows[:25]
    delivery_tasks = activity_lookup(db, CollectionTask, org, (row.task_id for row in page)) if section == "sandbox" else {}
    subjects = [delivery_tasks.get(row.task_id) for row in page] if section == "sandbox" else page
    messages = activity_lookup(db, Communication, org, (getattr(row, "communication_id", None) for row in subjects))
    invoices = activity_lookup(db, Invoice, org, (getattr(row, "invoice_id", None) for row in subjects))
    buyer_ids = [invoice.buyer_id for invoice in invoices.values()]
    if section == "incoming":
        buyer_ids.extend(row.sender for row in page if row.source in PORTAL_SOURCES)
    if section == "sandbox":
        buyer_ids.extend(row.buyer_id for row in page)
    buyers = activity_lookup(db, Buyer, org, buyer_ids)
    message_ids = [row.id for row in page] if section == "incoming" else list(messages)
    response_tasks = {task.communication_id: task for task in db.scalars(select(CollectionTask).where(
        CollectionTask.organization_id == org, CollectionTask.communication_id.in_(message_ids),
    ))} if section in {"incoming", "promises"} else {}
    proposals = {promise.communication_id: promise for promise in db.scalars(select(PaymentPromise).where(
        PaymentPromise.organization_id == org, PaymentPromise.communication_id.in_(message_ids),
        PaymentPromise.status == "proposed",
    ))} if section == "queue" else {}
    result = []
    for row, related in zip(page, subjects):
        invoice = invoices.get(getattr(related, "invoice_id", None))
        message = messages.get(getattr(related, "communication_id", None))
        buyer_id = invoice.buyer_id if invoice else None
        if section == "incoming" and row.source in PORTAL_SOURCES:
            buyer_id = row.sender
        elif section == "sandbox":
            buyer_id = row.buyer_id
        buyer = buyers.get(buyer_id)
        if section == "incoming":
            message = row
            item = {key: getattr(row, key) for key in (
                "id", "source", "external_id", "thread_id", "sender", "subject", "body",
                "invoice_reference", "intents", "context_status", "received_at", "reviewed_at",
            )}
            task = response_tasks.get(row.id)
            if task:
                item["response_status"] = task.status
        elif section == "queue":
            item = {key: getattr(row, key) for key in (
                "id", "status", "kind", "subject", "body", "recipient", "document_id", "scheduled_day",
                "reason", "version", "created_at", "approved_at", "delivery_mode",
            )}
            promise = proposals.get(row.communication_id)
            if promise and invoice and row.status == "draft":
                item["promise_proposal"] = {"date": promise.promised_date, "amount_minor": promise.amount_minor}
                item["currency"] = invoice.currency
        elif isinstance(row, BuyerPaymentRequest):
            item = {"id": row.id, "promised_date": row.promised_date, "amount_minor": row.promised_minor,
                    "status": "superseded" if row.superseded_at is not None else "confirmed",
                    "source": "buyer_payment_request", "received_at": row.promised_at,
                    "currency": invoice.currency if invoice else None}
        elif section == "promises":
            item = {key: getattr(row, key) for key in (
                "id", "communication_id", "promised_date", "amount_minor", "status",
            )}
            if invoice and message and row.status == "proposed" and (row.promised_date is None or row.amount_minor is None):
                extracted_date, extracted_amount = extract_message_promise(db, invoice, message)
                item["promised_date"] = row.promised_date or extracted_date
                item["amount_minor"] = row.amount_minor if row.amount_minor is not None else extracted_amount
            item["currency"] = invoice.currency if invoice else None
            task = response_tasks.get(row.communication_id)
            if task:
                item["response_status"] = task.status
        elif section == "cases":
            item = {key: getattr(row, key) for key in ("id", "communication_id", "kind", "status", "created_at")}
            item["payment_references"] = (payment_references(db, invoice)
                                          if invoice and row.kind == "reconciliation" and row.status == "open"
                                          else row.payment_references)
        else:
            item = {key: getattr(row, key) for key in (
                "id", "task_id", "sender", "recipient", "subject", "body", "thread_id", "delivered_at",
            )}
            item.update(has_attachment=row.attachment_type is not None)
        if section in {"queue", "incoming"} and invoice and message and "extension" in message.intents:
            item["extension"] = extension_preview(db, message, invoice)
        if buyer:
            item["buyer_name"] = buyer.name
        if invoice:
            item["invoice_number"] = invoice.number
        if message:
            item["buyer_message"] = message.body
            item["received_at"] = message.received_at
            if section == "cases":
                item["source"] = message.source
        result.append(item)
    count = db.scalar(select(func.count()).select_from(CollectionTask).where(CollectionTask.organization_id == org,
                                                                            CollectionTask.status == "draft"))
    return {"items": result, "has_more": len(rows) > 25, "pending_review": count}
