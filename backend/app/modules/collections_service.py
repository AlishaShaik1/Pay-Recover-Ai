import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from fastapi import HTTPException
from app.db import Session, now
from app.modules.buyer_access import require_active_buyer
from app.modules.buyer_mail import BuyerMail, BuyerReply, BuyerUpdate
from app.modules.buyer_payments_models import BuyerPaymentRequest
from app.modules.collections_intelligence import EXTENSION_REQUEST, classify, is_acknowledgement, promise_details, response_draft, routine_message
from app.modules.collections_mail import sandbox_mailbox
from app.modules.collections_models import (
    PORTAL_SOURCES, CollectionCase, CollectionTask, CollectionsPolicy, Communication, PaymentPromise, SandboxDelivery,
)
from app.modules.identity.models import Organization
from app.modules.receivables.invoice_models import Document, Invoice, Payment
from app.modules.receivables.models import Buyer
from app.modules.receivables.object_storage import StorageUnavailable, read_document
from app.modules.receivables.phase2 import money, today
from app.modules.recovery_service import ingest as ingest_dispute, is_open as open_dispute


def sandbox_address(policy):
    return policy.sandbox_address if policy else "collections@payrecover.example.com"


def verified_document(db, invoice, document_id=None):
    query = select(Document).where(Document.organization_id == invoice.organization_id, Document.invoice_id == invoice.id,
                                   Document.status == "reviewed")
    if document_id is not None:
        query = query.where(Document.id == document_id)
    return db.scalar(query.order_by(Document.id).limit(1))


def lock_invoice(db, org, invoice_id):
    key = db.execute(update(Invoice).where(Invoice.organization_id == org, Invoice.id == invoice_id)
                     .values(total_minor=Invoice.total_minor).returning(Invoice.id)).scalar_one_or_none()
    return db.get(Invoice, key, populate_existing=True) if key else None


def payment_references(db, invoice):
    # Same buyer and currency gate as A09. Candidates are evidence for review only.
    return list(db.scalars(select(Payment.reference).where(
        Payment.organization_id == invoice.organization_id, Payment.buyer_id == invoice.buyer_id,
        Payment.currency == invoice.currency, Payment.allocated_minor < Payment.amount_minor,
        (Payment.invoice_number == invoice.number) |
        (Payment.amount_minor - Payment.allocated_minor == invoice.total_minor - invoice.paid_minor),
    ).order_by(Payment.received_date.desc(), Payment.id).limit(20)))


def message_day(db, invoice, message):
    return datetime.fromtimestamp(
        message.received_at, ZoneInfo(db.get(Organization, invoice.organization_id).timezone),
    ).date()


def extract_message_promise(db, invoice, message):
    return promise_details(message.body, invoice.currency, invoice.total_minor - invoice.paid_minor,
                           message_day(db, invoice, message))


def payment_notice_ids(org=None):
    requests = select(BuyerPaymentRequest.id)
    promises = select(BuyerMail.id).where(BuyerMail.kind == "payment_promise")
    if org is not None:
        requests = requests.where(BuyerPaymentRequest.organization_id == org)
        promises = promises.where(BuyerMail.organization_id == org)
    return requests.union_all(promises)


def acknowledgement_messages(org, *, include_payment_notices=True):
    # The exact strings also cover common acknowledgements that arrived before intent tracking.
    ignored = (Communication.context_status == "no_reply_needed") | func.lower(func.trim(Communication.body)).in_((
        "thank you", "thank you.", "thanks", "thanks!", "noted",
        "thank you for the update — we have noted this on our side.",
        "thank you for the update - we have noted this on our side.",
    ))
    if include_payment_notices:
        ignored |= Communication.external_id.in_(payment_notice_ids(org))
    return select(Communication.id).where(
        Communication.organization_id == org, Communication.source == "portal", ignored,
    )


def analyze_fixture(db, message, verified_reference=None, verified_invoice_id=None, requested_by=None,
                    portal_kind=None, allow_auto=True):
    previous_intents = message.intents
    message.intents = classify("" if message.source == "portal" else message.subject, message.body, include_callback=message.source in {"voice", "phone"})
    org = message.organization_id
    portal_source = message.source in PORTAL_SOURCES
    direct_portal = message.source == "portal"
    receipt = direct_portal and portal_kind in {"receipt", "supporting_document"}
    extension = direct_portal and (portal_kind == "extension_request" or "extension" in previous_intents
                                   or EXTENSION_REQUEST.search(message.body))
    if direct_portal and not receipt and is_acknowledgement(message.body):
        message.intents, message.context_status = ["acknowledgement"], "no_reply_needed"
        return
    if receipt:
        message.intents = ["attachment_review"]
    elif extension:
        message.intents = ["extension"]
    buyers = db.scalars(select(Buyer).where(Buyer.organization_id == org,
                                           (Buyer.id == message.sender if portal_source else func.lower(Buyer.email) == message.sender.lower())).limit(2)).all()
    if len(buyers) != 1:
        message.context_status = "unknown_sender" if not buyers else "ambiguous_sender"
        return
    buyer = buyers[0]
    query = select(Invoice).where(Invoice.organization_id == org, Invoice.buyer_id == buyer.id)
    reference = verified_reference or message.invoice_reference
    if verified_invoice_id:
        query = query.where(Invoice.id == verified_invoice_id)
    elif direct_portal:
        from app.modules.buyer_due import shared_invoice
        query = query.where(shared_invoice())
        if reference is None:
            references = set(re.findall(r"\binvoice\s*#?\s*([a-z0-9-]*\d[a-z0-9-]*)\b", message.body, re.I))
            if len(references) > 1:
                message.context_status = "invoice_review"
                return
            reference = next(iter(references), None)
        if reference:
            query = query.where(Invoice.number == reference.upper())
    else:
        query = query.where(Invoice.number == (reference or "").upper())
    invoices = db.scalars(query.limit(2)).all()
    if len(invoices) != 1:
        message.context_status = "invoice_review"
        return
    invoice = lock_invoice(db, org, invoices[0].id)
    if not invoice or invoice.buyer_id != buyer.id:
        message.context_status = "invoice_review"
        return
    # Ignore a standalone sign-off when interpreting the preceding request.
    reply_text = re.sub(r"(?:[.!?]\s+|\n+)\s*(?:thanks|thank you)[.!\s]*$", "", message.body, flags=re.I)
    routine = (routine_message(reply_text, invoice.number)
               if direct_portal and allow_auto and not (receipt or extension or message.reviewed_by) else None)
    if routine == "balance" and message.intents == ["unknown"]:
        message.intents = ["balance"]
    day = today(db, org)
    remaining = invoice.total_minor - invoice.paid_minor
    message.invoice_id = invoice.id
    message.invoice_reference = invoice.number
    message.context_status = "matched"
    if "dispute" in message.intents and message.source in PORTAL_SOURCES:
        ingest_dispute(db, invoice, message.source, message.id, message.body, message.received_at, requested_by)
    auto_body = None
    promised_date, amount = None, None
    if routine == "balance" and message.intents == ["balance"]:
        auto_body = (f"Invoice {invoice.number}: total {invoice.currency} {money(invoice.total_minor)}, "
                     f"paid {invoice.currency} {money(invoice.paid_minor)}, "
                     f"remaining {invoice.currency} {money(remaining)}.")
    if "promise" in message.intents and remaining > 0:
        promised_date, amount = extract_message_promise(db, invoice, message)
        if routine == "promise" and message.intents == ["promise"] and promised_date:
            if amount is None and re.search(r"\b(?:full|remaining|outstanding) balance\b", message.body, re.I):
                amount = remaining
            case_open = db.scalar(select(CollectionCase.id).where(
                CollectionCase.organization_id == org, CollectionCase.invoice_id == invoice.id,
                CollectionCase.status == "open",
            ).limit(1))
            if promised_date >= day and not case_open and not open_dispute(db, invoice):
                if amount:
                    db.execute(update(PaymentPromise).where(
                        PaymentPromise.organization_id == org, PaymentPromise.invoice_id == invoice.id,
                        PaymentPromise.status == "confirmed",
                    ).values(status="superseded"))
                    auto_body = (f"Thanks. We recorded your commitment to pay {invoice.currency} {money(amount)} "
                                 f"by {promised_date:%d %b %Y} for invoice {invoice.number}.")
                elif re.search(r"\b(?:pay|settle|transfer) (?:today|tomorrow|in|within|on|by)\b", message.body, re.I):
                    auto_body = (f"Thanks for letting us know you plan to pay by {promised_date:%d %b %Y}. "
                                 f"How much will you pay toward invoice {invoice.number}?")
        if amount is not None or not auto_body:
            db.add(PaymentPromise(organization_id=org, invoice_id=invoice.id, communication_id=message.id,
                                  promised_date=promised_date, amount_minor=amount,
                                  status="confirmed" if auto_body else "proposed",
                                  reviewed_at=now() if auto_body else None))
    for intent, kind in (("dispute", "dispute"), ("already_paid", "reconciliation")):
        if intent in message.intents and remaining > 0:
            if message.source in {"voice", "phone"} and db.scalar(select(CollectionCase.id).where(
                CollectionCase.organization_id == org, CollectionCase.invoice_id == invoice.id,
                CollectionCase.kind == kind, CollectionCase.status == "open",
            ).limit(1)):
                continue
            db.add(CollectionCase(organization_id=org, invoice_id=invoice.id, communication_id=message.id,
                                  kind=kind, status="open",
                                  payment_references=payment_references(db, invoice) if kind == "reconciliation" else []))
    if "already_paid" in message.intents and remaining > 0:
        from app.modules.buyer_access import BuyerAccess
        from app.modules.automation.application import enqueue
        if message.source in {"portal", "voice"}:
            access = db.get(BuyerAccess, buyer.id)
            requested_by = access.user_id if access else None
        if requested_by:
            enqueue(db, org, requested_by, handler="collections_reconciliation", commit=False)
    if message.source == "phone":
        from app.modules.buyer_access import BuyerAccess
        access = db.get(BuyerAccess, buyer.id)
        if not access or not access.user_id:
            return
    if direct_portal or message.intents != ["unknown"] or message.reviewed_by:
        document = verified_document(db, invoice) if "invoice_copy" in message.intents else None
        subject = re.sub(r"^(?:\s*re\s*:\s*)+", "", message.subject, flags=re.IGNORECASE).strip()
        body = response_draft(message.intents, bool(document))
        reason = None
        if direct_portal and not auto_body:
            if extension:
                from app.modules.due_extensions import extension_preview
                preview = extension_preview(db, message, invoice)
                body = (f"We approved your extension request for invoice {invoice.number}."
                        if preview["suggested_due"] else "")
                reason = "The buyer is asking for a new due date."
            elif receipt:
                body = f"Thanks for sending the file for invoice {invoice.number}. We will review it and follow up."
                reason = "Review the file in Payment requests before replying."
            elif message.intents == ["promise"]:
                if promised_date and amount:
                    body = (f"Thanks for proposing {invoice.currency} {money(amount)} by {promised_date:%d %b %Y} "
                            f"for invoice {invoice.number}.")
                elif remaining > 0:
                    missing = "payment amount" if promised_date else "payment date" if amount else "payment date and amount"
                    body = f"Could you confirm the {missing} for invoice {invoice.number}?"
                else:
                    body = ""
                reason = "Review the buyer's commitment before replying."
            elif message.intents in (["unknown"], ["balance"]):
                body = ""
                reason = "Write a reply to address the buyer's question."
        task = CollectionTask(organization_id=org, invoice_id=invoice.id, communication_id=message.id,
                              document_id=document.id if document else None, dedupe_key="response:" + message.id,
                              kind="response", status="approved" if auto_body else "draft", recipient=message.sender,
                              delivery_mode="portal" if portal_source else "sandbox",
                              subject=f"Re: {subject or 'Buyer message'}"[:180],
                              body=auto_body or body, reason=reason, scheduled_day=day,
                              balance_minor=remaining, due_date=invoice.due_date)
        db.add(task)
        if auto_body:
            db.flush()
            if not deliver_sandbox(db, task.id, automatic=True):
                # Confirm a promise only when its automatic acknowledgement is delivered.
                promise = db.scalar(select(PaymentPromise).where(PaymentPromise.communication_id == message.id))
                if promise:
                    promise.status, promise.reviewed_at = "proposed", None
                task.status = "draft"


def collection_hold(db, invoice, day):
    org = invoice.organization_id
    if invoice.paid_minor >= invoice.total_minor:
        return "Invoice is paid."
    case = db.scalar(select(CollectionCase.kind).where(CollectionCase.organization_id == org,
                                                       CollectionCase.invoice_id == invoice.id,
                                                       CollectionCase.status == "open").limit(1))
    if case:
        return "Open dispute." if case == "dispute" else "Payment reconciliation pending."
    if open_dispute(db, invoice):
        return "Open dispute."
    promise = db.scalar(select(PaymentPromise.id).where(
        PaymentPromise.organization_id == org, PaymentPromise.invoice_id == invoice.id,
        PaymentPromise.status == "confirmed", PaymentPromise.promised_date >= day,
    ).limit(1))
    if promise:
        return "An active payment promise is on file."
    portal_promise = db.scalar(select(BuyerPaymentRequest.id).where(
        BuyerPaymentRequest.organization_id == org, BuyerPaymentRequest.invoice_id == invoice.id,
        BuyerPaymentRequest.promised_date >= day, BuyerPaymentRequest.superseded_at.is_(None),
    ))
    if portal_promise:
        return "The buyer has an active portal payment promise."
    return None


def reminder_block(db, invoice, policy, day):
    if not policy or not policy.enabled:
        return "Collection policy is disabled."
    if not invoice.due_date or (day - invoice.due_date).days < policy.first_after:
        return "Invoice is not eligible for an overdue reminder."
    hold = collection_hold(db, invoice, day)
    if hold:
        return hold
    contacts = db.scalar(select(func.count()).select_from(SandboxDelivery).join(
        CollectionTask, CollectionTask.id == SandboxDelivery.task_id,
    ).where(SandboxDelivery.organization_id == invoice.organization_id, SandboxDelivery.buyer_id == invoice.buyer_id,
            SandboxDelivery.delivered_day >= day - timedelta(days=6), CollectionTask.kind == "reminder",
            CollectionTask.delivery_mode == policy.delivery_mode))
    if contacts >= policy.contact_cap:
        return "Buyer contact cap reached for the last seven calendar days."
    return None


def schedule_organization(db, org):
    # Serialize scheduled scans for the same workspace.
    enabled = db.execute(update(CollectionsPolicy).where(CollectionsPolicy.organization_id == org,
                                                        CollectionsPolicy.enabled.is_(True))
                         .values(enabled=CollectionsPolicy.enabled).returning(CollectionsPolicy.organization_id)).scalar_one_or_none()
    if not enabled:
        return 0
    policy = db.get(CollectionsPolicy, org)
    day = today(db, org)
    query = (select(Invoice, Buyer).join(Buyer, (Buyer.id == Invoice.buyer_id)
                                        & (Buyer.organization_id == Invoice.organization_id))
             .where(Invoice.organization_id == org, Invoice.due_date <= day - timedelta(days=policy.first_after),
                    Invoice.paid_minor < Invoice.total_minor)
             .order_by(Invoice.due_date, Invoice.id))
    created = 0
    for invoice, buyer in db.execute(query.execution_options(yield_per=100)):
        if policy.delivery_mode == "portal":
            try:
                require_active_buyer(db, org, buyer.id)
            except HTTPException:
                continue
        elif not buyer.email:
            continue
        overdue = (day - invoice.due_date).days
        stage = (overdue - policy.first_after) // policy.interval_days
        key = f"reminder:{invoice.id}:{invoice.due_date}:{policy.first_after}:{policy.interval_days}:{stage}"
        existing = db.scalar(select(CollectionTask.id).where(
            CollectionTask.organization_id == org, CollectionTask.invoice_id == invoice.id,
            CollectionTask.kind == "reminder",
            (CollectionTask.dedupe_key == key) | CollectionTask.status.in_(("draft", "approved")),
        ).limit(1))
        if existing or reminder_block(db, invoice, policy, day):
            continue
        try:
            with db.begin_nested():
                remaining = invoice.total_minor - invoice.paid_minor
                db.add(CollectionTask(organization_id=org, invoice_id=invoice.id, dedupe_key=key, kind="reminder",
                                      status="draft", delivery_mode=policy.delivery_mode,
                                      recipient=buyer.id if policy.delivery_mode == "portal" else buyer.email, subject=f"Payment reminder for {invoice.number}",
                                      body=f"Hello,\n\nInvoice {invoice.number} was due on {invoice.due_date}. "
                                           f"The current balance is {invoice.currency} {money(remaining)}. "
                                           "Could you share your expected payment date?\n\nThank you.",
                                      scheduled_day=day, balance_minor=remaining, due_date=invoice.due_date))
            created += 1
        except IntegrityError:
            # Another scheduler can already have persisted this occurrence.
            if not db.scalar(select(CollectionTask.id).where(CollectionTask.organization_id == org,
                                                              CollectionTask.dedupe_key == key)):
                raise
    return created


def deliver_sandbox(db, task_id, *, automatic=False):
    # The claim and mailbox write share a transaction. A restart before commit can safely retry.
    approval = (CollectionTask.approved_by.is_(None) & (CollectionTask.kind == "response") &
                (CollectionTask.delivery_mode == "portal")) if automatic else CollectionTask.approved_by.is_not(None)
    claim = db.execute(update(CollectionTask).where(CollectionTask.id == task_id, CollectionTask.status == "approved",
                                                    approval)
                       .values(status="dispatching")).rowcount
    if not claim:
        return False
    task = db.get(CollectionTask, task_id)
    invoice = lock_invoice(db, task.organization_id, task.invoice_id)
    if invoice is None:
        task.status, task.reason = "blocked", "Invoice is unavailable."
        return False
    db.execute(update(Buyer).where(Buyer.id == invoice.buyer_id, Buyer.organization_id == task.organization_id)
               .values(name=Buyer.name))
    buyer = db.get(Buyer, invoice.buyer_id, populate_existing=True)
    policy = db.get(CollectionsPolicy, task.organization_id)
    day = today(db, task.organization_id)
    reason = None
    attachment = None
    media_type = None
    if task.delivery_mode == "portal":
        if not buyer or buyer.id != task.recipient:
            reason = "The invoice buyer changed."
        else:
            try:
                require_active_buyer(db, task.organization_id, buyer.id)
            except HTTPException:
                reason = "Buyer portal access is inactive."
    elif not buyer or not buyer.email or buyer.email.lower() != task.recipient.lower():
        reason = "The buyer address changed after the proposal was created."
    if not reason and task.kind == "reminder":
        reason = ("The reminder delivery channel changed." if policy and policy.delivery_mode != task.delivery_mode
                  else reminder_block(db, invoice, policy, day))
        if not reason and (invoice.total_minor - invoice.paid_minor != task.balance_minor or
                           invoice.due_date != task.due_date):
            reason = "Invoice balance or due date changed. A fresh review is required."
    if not reason and day < task.scheduled_day:
        reason = "The scheduled delivery date has not arrived."
    if not reason and invoice.total_minor - invoice.paid_minor != task.balance_minor:
        reason = "Invoice balance changed. A fresh review is required."
    if not reason and task.document_id:
        document = verified_document(db, invoice, task.document_id)
        if document is None:
            reason = "The approved attachment is unavailable or belongs to another invoice."
        else:
            try:
                attachment = read_document(document.organization_id, document.sha256, document.contents)
                media_type = document.media_type
            except StorageUnavailable:
                reason = "The approved attachment could not be retrieved."
    if reason:
        task.status, task.reason = "blocked", reason
        return False
    message = db.get(Communication, task.communication_id) if task.communication_id else None
    sandbox_mailbox.deliver(db, SandboxDelivery(
        task_id=task.id, organization_id=task.organization_id, buyer_id=invoice.buyer_id,
        sender=sandbox_address(policy), recipient=task.recipient, subject=task.subject, body=task.body,
        thread_id=message.thread_id if message else task.invoice_id, attachment=attachment,
        attachment_type=media_type, delivered_day=day,
    ))
    if task.delivery_mode == "portal":
        db.add(BuyerMail(id=task.id, organization_id=task.organization_id, invoice_id=invoice.id,
                         buyer_name=buyer.name, recipient=buyer.id, subject=task.subject, body=task.body,
                         kind="reminder" if task.kind == "reminder" else "update", status="sent",
                         message_id="portal:" + task.id, sent_at=now()))
    task.status = "delivered"
    return True


def collections_sweep(mode="sandbox"):
    if mode == "portal":
        recover_portal_messages()
    with Session() as db:
        organizations = list(db.scalars(select(CollectionsPolicy.organization_id).where(CollectionsPolicy.enabled.is_(True), CollectionsPolicy.delivery_mode == mode)))
        tasks = list(db.scalars(select(CollectionTask.id).where(CollectionTask.status == "approved", CollectionTask.delivery_mode == mode)
                               .order_by(CollectionTask.approved_at, CollectionTask.id).limit(50)))
    with Session() as db, db.begin():
        case_orgs = list(db.scalars(select(CollectionCase.organization_id).where(
            CollectionCase.status == "open", CollectionCase.kind == "reconciliation").distinct()))
        for case_org in case_orgs:
            reconcile_collection_cases(db, case_org)
    for org in organizations:
        with Session() as db, db.begin():
            schedule_organization(db, org)
    for task_id in tasks:
        with Session() as db, db.begin():
            deliver_sandbox(db, task_id)


def ingest_portal_message(
    db, *, external_id, buyer_id, organization_id, thread_id, subject, body, invoice_id=None, received_at=None,
    source="portal", requested_by=None, portal_kind=None, allow_auto=True,
):
    existing = db.scalar(select(Communication).where(Communication.organization_id == organization_id,
                         Communication.source == source, Communication.external_id == external_id))
    if existing:
        return existing
    invoice = db.get(Invoice, invoice_id) if invoice_id else None
    message = Communication(organization_id=organization_id, source=source, external_id=external_id,
                            thread_id=thread_id, sender=buyer_id, subject=subject, body=body,
                            invoice_reference=invoice.number if invoice else None, intents=[], context_status="review",
                            received_at=received_at if received_at is not None else now())
    db.add(message)
    db.flush()
    analyze_fixture(db, message, verified_invoice_id=invoice_id, requested_by=requested_by,
                    portal_kind=portal_kind, allow_auto=allow_auto)
    return message


def reconcile_collection_cases(db, org):
    """A09 consumes durable reconciliation cases and refreshes candidate bank evidence."""
    cases = db.scalars(select(CollectionCase).where(CollectionCase.organization_id == org,
                       CollectionCase.kind == "reconciliation", CollectionCase.status == "open"))
    for case in cases:
        invoice = lock_invoice(db, org, case.invoice_id)
        if invoice:
            case.payment_references = payment_references(db, invoice)
            if invoice.paid_minor >= invoice.total_minor:
                case.status = "resolved"
                case.resolved_at = now()


def recover_portal_messages():
    """Recover unclassified replies, including messages stored before automation was enabled."""
    with Session() as db, db.begin():
        seen_reply = select(Communication.id).where(Communication.source == "portal",
                                                    Communication.external_id == BuyerReply.id).exists()
        replies = db.execute(select(BuyerReply, BuyerMail).join(BuyerMail, BuyerMail.id == BuyerReply.message_id)
                              .where(~seen_reply, BuyerMail.message_id.startswith("portal:"),
                                     BuyerReply.id.not_in(payment_notice_ids()))
                              .order_by(BuyerReply.created_at, BuyerReply.id).limit(50)).all()
        for reply, mail in replies:
            try:
                with db.begin_nested():
                    ingest_portal_message(db, external_id=reply.id, buyer_id=mail.recipient,
                                          organization_id=mail.organization_id, thread_id=mail.id,
                                          subject=mail.subject, body=reply.body, invoice_id=mail.invoice_id,
                                          received_at=reply.created_at, allow_auto=False)
            except IntegrityError:
                if not db.scalar(select(Communication.id).where(Communication.source == "portal",
                                                                Communication.external_id == reply.id)):
                    raise
        seen_update = select(Communication.id).where(Communication.source == "portal",
                                                     Communication.external_id == BuyerUpdate.id).exists()
        updates = db.scalars(select(BuyerUpdate).where(~seen_update, BuyerUpdate.kind != "payment_accepted")
                             .order_by(BuyerUpdate.created_at, BuyerUpdate.id).limit(50)).all()
        for message in updates:
            try:
                with db.begin_nested():
                    ingest_portal_message(db, external_id=message.id, buyer_id=message.buyer_id,
                                          organization_id=message.organization_id, thread_id=message.id,
                                          subject="Buyer update", body=message.body, received_at=message.created_at,
                                          portal_kind=message.kind, allow_auto=False)
            except IntegrityError:
                if not db.scalar(select(Communication.id).where(Communication.source == "portal",
                                                                Communication.external_id == message.id)):
                    raise
