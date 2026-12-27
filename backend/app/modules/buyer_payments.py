import asyncio
from datetime import date
from typing import Annotated
from urllib.parse import unquote, urlencode
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from app.db import Session, new_id, now, processing_workspace
from app.modules.buyer_due import add_supplier_payment_request, buyer_balance_summary, shared_invoice
from app.modules.buyer_payments_models import BuyerPaymentEvidence, BuyerPaymentRequest, BuyerPaymentSettings
from app.modules.buyer_access import BuyerAccess, require_active_buyer
from app.modules.buyer_mail import BuyerMail, BuyerReply, BuyerUpdate
from app.modules.buyer_portal import SignedIn, linked_buyer
from app.modules.collections_service import lock_invoice, verified_document
from app.modules.identity.models import Membership, Organization
from app.modules.identity.router import Db, Workspace
from app.modules.receivables.invoice_models import Allocation, AllocationReversal, Invoice, Payment
from app.modules.receivables.invoice_pdf import render_invoice_pdf
from app.modules.receivables.models import Buyer
from app.modules.receivables.object_storage import StorageUnavailable, read_document
from app.modules.receivables.phase2 import (
    PDF, apply_payment, commit, invoice_file, lock_payment, money, today, validate_document_type,
)
from app.modules.receivables.router import Editor
from app.modules.receipt_matching import lock_receipt, receipt_rows, recorded_allocation

router = APIRouter(prefix="/buyer-payments")
Offset = Annotated[int, Query(ge=0)]


class PaymentSettingsInput(BaseModel):
    upi_id: Annotated[str, StringConstraints(
        strip_whitespace=True, max_length=100, pattern=r"^[A-Za-z0-9._-]+@[A-Za-z0-9.-]+$",
    )] | None = None


class PaymentRequestInput(BaseModel):
    invoice_id: UUID
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=6000)]


class PromiseInput(BaseModel):
    payment_date: date
    amount_minor: Annotated[int, Field(gt=0, le=10**15)]


@router.get("/settings")
def settings(db: Db, member: Workspace):
    row = db.get(BuyerPaymentSettings, member.organization_id)
    return {"upi_id": row.upi_id if row else None}


@router.put("/settings")
def save_settings(body: PaymentSettingsInput, db: Db, member: Workspace):
    if member.role not in {"owner", "admin"}:
        raise HTTPException(403, "Only workspace administrators can edit the receiving UPI ID")
    # Serialize edits, including initial creation.
    db.execute(update(Organization).where(Organization.id == member.organization_id)
               .values(name=Organization.name))
    row = db.get(BuyerPaymentSettings, member.organization_id)
    if body.upi_id:
        if row:
            row.upi_id = body.upi_id
        else:
            db.add(BuyerPaymentSettings(organization_id=member.organization_id, upi_id=body.upi_id))
    elif row:
        db.delete(row)
    commit(db)
    return {"upi_id": body.upi_id}


def request_rows(org):
    return (select(BuyerPaymentRequest, Invoice, Buyer.name)
            .join(Invoice, (Invoice.id == BuyerPaymentRequest.invoice_id)
                  & (Invoice.organization_id == BuyerPaymentRequest.organization_id))
            .join(Buyer, (Buyer.id == Invoice.buyer_id) & (Buyer.organization_id == Invoice.organization_id))
            .where(BuyerPaymentRequest.organization_id == org))


def evidence_rows(db, rows):
    matched = (select(func.sum(Allocation.amount_minor)).join(Payment, Payment.id == Allocation.payment_id)
               .where(Allocation.organization_id == BuyerPaymentRequest.organization_id,
                      Allocation.invoice_id == BuyerPaymentRequest.invoice_id,
                      Allocation.is_active(),
                      Payment.buyer_id == Invoice.buyer_id, Payment.currency == Invoice.currency,
                      or_(func.upper(Payment.reference) == BuyerPaymentEvidence.reference,
                          Allocation.request_id == BuyerPaymentEvidence.id))
               .correlate(BuyerPaymentEvidence, BuyerPaymentRequest, Invoice).scalar_subquery())
    result = {}
    for evidence, allocated in db.execute(
        select(BuyerPaymentEvidence, matched)
        .join(BuyerPaymentRequest, BuyerPaymentRequest.id == BuyerPaymentEvidence.request_id)
        .join(Invoice, Invoice.id == BuyerPaymentRequest.invoice_id)
        .where(BuyerPaymentEvidence.request_id.in_([row.id for row, _, _ in rows]))
        .order_by(BuyerPaymentEvidence.created_at.desc(), BuyerPaymentEvidence.id)
    ):
        result.setdefault(evidence.request_id, []).append({
            "id": evidence.id, "filename": evidence.filename, "reference": evidence.reference,
            "amount_minor": evidence.amount_minor, "created_at": evidence.created_at,
            "allocated_minor": allocated or 0,
        })
    return result


def list_requests(db, query, offset, org, buyer_side=False):
    rows = db.execute(query.order_by(BuyerPaymentRequest.superseded_at.is_not(None),
                                     BuyerPaymentRequest.created_at.desc(), BuyerPaymentRequest.id)
                      .offset(offset).limit(26)).all()
    page = rows[:25]
    evidence = evidence_rows(db, page)
    payment_settings = db.get(BuyerPaymentSettings, org) if buyer_side else None
    supplier = db.get(Organization, org).name if payment_settings else None
    items = []
    for row, invoice, buyer in page:
        balance = invoice.total_minor - invoice.paid_minor
        upi = payment_settings.upi_id if (
            payment_settings and row.accepted_at and row.superseded_at is None and invoice.currency == "INR" and balance > 0
        ) else None
        uri = "upi://pay?" + urlencode({"pa": upi, "pn": supplier, "am": money(balance),
                                        "cu": "INR", "tr": row.id.replace("-", ""),
                                        "tn": "Invoice " + invoice.number[:60]}) if upi else None
        items.append({
            "id": row.id, "number": invoice.number, "buyer": buyer, "currency": invoice.currency,
            "message": row.message, "amount_minor": row.amount_minor, "balance_minor": balance,
            "created_at": row.created_at, "due_date": invoice.due_date, "accepted_at": row.accepted_at,
            "superseded_at": row.superseded_at,
            "promised_date": row.promised_date, "promised_minor": row.promised_minor, "promised_at": row.promised_at,
            "upi_id": upi, "upi_uri": uri, "evidence": evidence.get(row.id, []),
        })
    return {"items": items, "has_more": len(rows) > 25, "as_of": today(db, org)}


@router.get("/requests")
def supplier_requests(db: Db, member: Workspace, offset: Offset = 0):
    return list_requests(db, request_rows(member.organization_id), offset, member.organization_id)


@router.get("/due-alerts")
def due_alerts(db: Db, member: Workspace, offset: Offset = 0):
    org = member.organization_id
    day = today(db, org)
    rows = db.execute(
        select(Invoice.id, Invoice.number, Invoice.due_date, Invoice.currency, Buyer.name.label("buyer_name"),
               (Invoice.total_minor - Invoice.paid_minor).label("balance_minor"))
        .join(Buyer, (Buyer.id == Invoice.buyer_id) & (Buyer.organization_id == Invoice.organization_id))
        .where(Invoice.organization_id == org, Invoice.due_date <= day,
               Invoice.paid_minor < Invoice.total_minor)
        .order_by(Invoice.due_date.desc(), Invoice.id).offset(offset).limit(51)
    ).mappings().all()
    return {"items": [dict(row) for row in rows[:50]], "as_of": day,
            "next_offset": offset + 50 if len(rows) > 50 else None}


@router.post("/requests")
def send_request(body: PaymentRequestInput, db: Db, member: Editor):
    org = member.organization_id
    invoice = lock_invoice(db, org, str(body.invoice_id))
    if invoice is None:
        raise HTTPException(404, "Invoice not found")
    require_active_buyer(db, org, invoice.buyer_id)
    balance = invoice.total_minor - invoice.paid_minor
    if balance <= 0:
        raise HTTPException(409, "This invoice has no outstanding balance")
    prior = db.scalar(select(BuyerPaymentRequest).where(
        BuyerPaymentRequest.organization_id == org, BuyerPaymentRequest.invoice_id == invoice.id,
        BuyerPaymentRequest.superseded_at.is_(None)))
    if prior:
        if balance >= prior.amount_minor:
            if prior.message == body.message:
                return {"id": prior.id}
            raise HTTPException(409, "A request is already open for this balance. Send a new request after a payment is recorded.")
        prior.superseded_at = now()
        db.flush()
    row = add_supplier_payment_request(db, invoice, member.user_id, body.message)
    commit(db)
    return {"id": row.id}


@router.get("/inboxes/{buyer_id}")
def buyer_requests(buyer_id: UUID, db: Db, user: SignedIn, offset: Offset = 0):
    access = linked_buyer(db, buyer_id, user)
    return list_requests(db, request_rows(access.organization_id).where(Invoice.buyer_id == access.buyer_id),
                         offset, access.organization_id, buyer_side=True)


@router.get("/invoices/{buyer_id}")
def payable_invoices(buyer_id: UUID, db: Db, user: SignedIn, offset: Offset = 0):
    access = linked_buyer(db, buyer_id, user)
    rows = db.scalars(select(Invoice).where(
        Invoice.organization_id == access.organization_id, Invoice.buyer_id == access.buyer_id,
        shared_invoice(),
    ).order_by(Invoice.due_date.asc().nullslast(), Invoice.id).offset(offset).limit(13)).all()
    return {"items": [{"id": row.id, "number": row.number, "currency": row.currency,
                       "due_date": row.due_date, "total_minor": row.total_minor,
                       "paid_minor": row.paid_minor, "balance_minor": row.total_minor - row.paid_minor}
                      for row in rows[:12]], "has_more": len(rows) > 12,
            "as_of": today(db, access.organization_id)}


@router.post("/invoices/{buyer_id}/{invoice_id}/payment")
def open_invoice_payment(buyer_id: UUID, invoice_id: UUID, db: Db, user: SignedIn):
    access = linked_buyer(db, buyer_id, user)
    invoice = lock_invoice(db, access.organization_id, str(invoice_id))
    if not invoice or invoice.buyer_id != access.buyer_id or not db.scalar(
        select(Invoice.id).where(Invoice.id == invoice.id, shared_invoice())
    ):
        raise HTTPException(404, "Shared invoice not found")
    row = db.scalar(select(BuyerPaymentRequest).where(
        BuyerPaymentRequest.organization_id == access.organization_id,
        BuyerPaymentRequest.invoice_id == invoice.id, BuyerPaymentRequest.superseded_at.is_(None)))
    if not row:
        if invoice.total_minor <= invoice.paid_minor:
            raise HTTPException(409, "This invoice is already paid")
        row = BuyerPaymentRequest(organization_id=access.organization_id, invoice_id=invoice.id,
            sent_by=user.id, amount_minor=invoice.total_minor - invoice.paid_minor,
            message="Payment opened by the buyer from the shared invoice.")
        db.add(row)
        db.flush()
    commit(db)
    return list_requests(db, request_rows(access.organization_id).where(
        BuyerPaymentRequest.id == row.id), 0, access.organization_id, buyer_side=True)["items"][0]


@router.get("/summary/{buyer_id}")
def payment_summary(buyer_id: UUID, db: Db, user: SignedIn):
    access = linked_buyer(db, buyer_id, user)
    return buyer_balance_summary(db, access.organization_id, access.buyer_id)


def payment_cursor(org, user_id, buyer_id):
    with processing_workspace(org), Session() as db:
        if buyer_id:
            access = db.get(BuyerAccess, buyer_id)
            if not access or access.organization_id != org or access.user_id != user_id:
                return None
        elif not db.get(Membership, (user_id, org)):
            return None
        allocations = (select(func.count()).select_from(Allocation).join(Invoice, Invoice.id == Allocation.invoice_id)
                       .where(Allocation.organization_id == org))
        reversals = (select(func.count()).select_from(AllocationReversal).join(Allocation)
                     .join(Invoice, Invoice.id == Allocation.invoice_id).where(Allocation.organization_id == org))
        requests = (select(func.count()).select_from(BuyerPaymentRequest)
                    .join(Invoice, Invoice.id == BuyerPaymentRequest.invoice_id).where(Invoice.organization_id == org))
        uploads = (select(func.count()).select_from(BuyerPaymentEvidence).join(BuyerPaymentRequest)
                   .join(Invoice, Invoice.id == BuyerPaymentRequest.invoice_id).where(Invoice.organization_id == org))
        extensions = (select(func.count()).select_from(BuyerMail)
                      .join(Invoice, Invoice.id == BuyerMail.invoice_id)
                      .where(BuyerMail.organization_id == org, BuyerMail.kind.in_(("short_extension", "due_extension")),
                             BuyerMail.status == "sent"))
        queries = (allocations, reversals, requests, uploads, extensions)
        counts = (str(db.scalar(query.where(Invoice.buyer_id == buyer_id) if buyer_id else query))
                  for query in queries)
        return ".".join((today(db, org).isoformat(), *counts))


def payment_events(org, user_id, buyer_id=None):
    async def stream():
        previous = None
        # Periodic reconnects revalidate the access token. No database session is held between events.
        for _ in range(23):
            cursor = await run_in_threadpool(payment_cursor, org, user_id, buyer_id)
            if cursor is None:
                return
            if cursor != previous:
                yield f"data: {cursor}\n\n"
                previous = cursor
            await asyncio.sleep(2)
    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"})


@router.get("/events")
def workspace_payment_events(db: Db, member: Workspace):
    org, user_id = member.organization_id, member.user_id
    db.close()
    return payment_events(org, user_id)


@router.get("/events/{buyer_id}")
def buyer_payment_events(buyer_id: UUID, db: Db, user: SignedIn):
    access = linked_buyer(db, buyer_id, user)
    org, user_id = access.organization_id, user.id
    db.close()
    return payment_events(org, user_id, str(buyer_id))


def buyer_request(db, user, buyer_id, request_id, *, lock=False):
    access = linked_buyer(db, buyer_id, user)
    pair = db.execute(request_rows(access.organization_id).where(
        Invoice.buyer_id == access.buyer_id, BuyerPaymentRequest.id == str(request_id),
    )).one_or_none()
    if not pair:
        raise HTTPException(404, "Payment request not found")
    row, invoice, _ = pair
    if lock:
        invoice = lock_invoice(db, access.organization_id, invoice.id)
        db.refresh(row)
        if row.superseded_at is not None:
            raise HTTPException(409, "A newer payment request is available. Open it to continue.")
    return row, invoice


@router.post("/inboxes/{buyer_id}/{request_id}/accept")
def accept_request(buyer_id: UUID, request_id: UUID, db: Db, user: SignedIn):
    row, invoice = buyer_request(db, user, buyer_id, request_id, lock=True)
    if row.accepted_at is None:
        if invoice.total_minor <= invoice.paid_minor:
            raise HTTPException(409, "This invoice has already been paid")
        row.accepted_at, row.accepted_by = now(), user.id
        body = f"I accepted the payment request for invoice {invoice.number}."
        mail = db.get(BuyerMail, row.id)
        if (mail and mail.kind == "payment_request" and mail.organization_id == row.organization_id
                and mail.recipient == invoice.buyer_id):
            db.add(BuyerReply(id=row.id, message_id=mail.id, author_id=user.id, body=body))
        elif row.sent_by != user.id:
            db.add(BuyerUpdate(id=row.id, organization_id=row.organization_id, buyer_id=invoice.buyer_id,
                               author_id=user.id, kind="payment_accepted", body=body))
        commit(db)
    return {"accepted_at": row.accepted_at}


@router.post("/inboxes/{buyer_id}/{request_id}/promise")
def promise(buyer_id: UUID, request_id: UUID, body: PromiseInput, db: Db, user: SignedIn):
    row, invoice = buyer_request(db, user, buyer_id, request_id, lock=True)
    if row.accepted_at is None:
        raise HTTPException(409, "Accept the payment request first")
    if body.payment_date < today(db, row.organization_id) or body.amount_minor > invoice.total_minor - invoice.paid_minor:
        raise HTTPException(409, "Choose today or a future date and an amount within the outstanding balance")
    if (row.promised_date, row.promised_minor) != (body.payment_date, body.amount_minor):
        row.promised_date, row.promised_minor = body.payment_date, body.amount_minor
        row.promised_at, row.promised_by = now(), user.id
        notice_id = new_id()
        amount = f"{invoice.currency} {money(body.amount_minor)}"
        due = body.payment_date.isoformat()
        confirmation = BuyerMail(
            id=notice_id, organization_id=row.organization_id, invoice_id=invoice.id,
            buyer_name=db.get(Buyer, invoice.buyer_id).name, recipient=invoice.buyer_id,
            subject=f"Payment promise received for invoice {invoice.number}"[:180],
            body=f"Thank you for your promise to pay {amount} by {due} for invoice {invoice.number}. "
                 "We have recorded your commitment.",
            kind="payment_promise", status="sent", message_id=f"portal:{notice_id}", sent_at=row.promised_at,
        )
        db.add(confirmation)
        db.flush()
        original = db.get(BuyerMail, row.id)
        thread = original if (original and original.organization_id == row.organization_id
                              and original.recipient == invoice.buyer_id and original.invoice_id == invoice.id) else confirmation
        db.add(BuyerReply(
            id=notice_id, message_id=thread.id, author_id=user.id,
            body=f"I have promised to pay {amount} by {due} for invoice {invoice.number}.",
            created_at=row.promised_at,
        ))
        commit(db)
    return {"promised_date": row.promised_date, "promised_minor": row.promised_minor, "promised_at": row.promised_at}


def attachment_response(contents, media_type):
    return Response(contents, media_type=media_type, headers={
        "Content-Disposition": "attachment", "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
    })


@router.get("/inboxes/{buyer_id}/{request_id}/invoice")
def requested_invoice(buyer_id: UUID, request_id: UUID, db: Db, user: SignedIn):
    _, invoice = buyer_request(db, user, buyer_id, request_id)
    document = verified_document(db, invoice)
    if document is None:
        return attachment_response(render_invoice_pdf(db, invoice), PDF)
    try:
        contents = read_document(document.organization_id, document.sha256, document.contents)
    except StorageUnavailable as error:
        raise HTTPException(503, str(error)) from error
    return attachment_response(contents, document.media_type)


@router.put("/inboxes/{buyer_id}/{request_id}/evidence/{upload_id}", status_code=201)
def share_evidence(
    buyer_id: UUID, request_id: UUID, upload_id: UUID, db: Db, user: SignedIn,
    file: Annotated[tuple[str, bytes], Depends(invoice_file)],
    filename: Annotated[str, Header(alias="X-File-Name", max_length=2048)] = "Attachment",
    reference: Annotated[str | None, Header(alias="X-Payment-Reference", max_length=360)] = None,
    amount_minor: Annotated[int | None, Header(alias="X-Payment-Amount-Minor", gt=0, le=10**15)] = None,
):
    row, invoice = buyer_request(db, user, buyer_id, request_id, lock=True)
    reference = unquote(reference).strip().upper() if reference else None
    if bool(reference) != (amount_minor is not None) or (amount_minor and amount_minor > invoice.total_minor):
        raise HTTPException(422, "For payment proof, provide a transaction reference and an amount within the invoice total")
    if reference and row.accepted_at is None:
        raise HTTPException(409, "Accept the payment request before sharing payment proof")
    if reference and (len(reference) > 120 or not reference.isprintable()):
        raise HTTPException(422, "Enter a valid transaction reference")
    media_type, contents = file
    validate_document_type(media_type, contents)
    prior = db.get(BuyerPaymentEvidence, str(upload_id))
    if prior:
        if (prior.request_id, prior.shared_by, prior.reference, prior.amount_minor, prior.media_type) == (
            row.id, user.id, reference, amount_minor, media_type,
        ) and prior.contents == contents:
            return {"id": prior.id}
        raise HTTPException(409, "Upload ID is already in use")
    if reference and db.scalar(select(BuyerPaymentEvidence.id).where(
        BuyerPaymentEvidence.request_id == row.id, BuyerPaymentEvidence.reference == reference,
    )):
        raise HTTPException(409, "A receipt with that transaction reference is already on file")
    count = db.scalar(select(func.count()).select_from(BuyerPaymentEvidence)
                      .where(BuyerPaymentEvidence.request_id == row.id))
    if count >= 30:
        raise HTTPException(409, "This request already has 30 attachments")
    evidence = BuyerPaymentEvidence(
        id=str(upload_id), request_id=row.id, shared_by=user.id,
        reference=reference, amount_minor=amount_minor, filename=unquote(filename)[:160],
        media_type=media_type, contents=contents,
    )
    db.add(evidence)
    msg_id = str(uuid5(NAMESPACE_URL, f"receipt-msg:{evidence.id}"))
    if reference and amount_minor is not None:
        receipt_msg = (
            f"We have sent a payment receipt of {invoice.currency} {money(amount_minor)} "
            f"for invoice {invoice.number} (Ref: {reference}). Please check once."
        )
    else:
        receipt_msg = (
            f"We have shared a supporting document ({evidence.filename}) "
            f"for invoice {invoice.number}. Please check once."
        )
    latest_mail = db.scalar(
        select(BuyerMail)
        .where(
            BuyerMail.organization_id == row.organization_id,
            BuyerMail.invoice_id == invoice.id,
            BuyerMail.recipient == invoice.buyer_id,
            BuyerMail.message_id.startswith("portal:"),
        )
        .order_by((BuyerMail.id == row.id).desc(), BuyerMail.created_at.desc(), BuyerMail.id.desc())
        .limit(1)
    )
    if latest_mail is not None:
        db.add(BuyerReply(id=msg_id, message_id=latest_mail.id, author_id=user.id, body=receipt_msg))
    else:
        db.add(BuyerUpdate(
            id=msg_id, organization_id=row.organization_id, buyer_id=invoice.buyer_id,
            author_id=user.id, kind="payment_update", body=receipt_msg,
        ))
    from app.modules.collections_service import ingest_portal_message
    ingest_portal_message(
        db, external_id=msg_id, buyer_id=invoice.buyer_id, organization_id=row.organization_id,
        thread_id=latest_mail.id if latest_mail else msg_id, subject=f"File for invoice {invoice.number}",
        body=receipt_msg, invoice_id=invoice.id, portal_kind="receipt" if reference else "supporting_document",
    )
    commit(db)
    return {"id": evidence.id}


class ConfirmReceipt(BaseModel):
    bank_reference: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120,
                                                     pattern=r"^[^@\r\n]+$")]
    received_date: date


@router.post("/requests/{request_id}/evidence/{evidence_id}/confirm")
def confirm_receipt(request_id: UUID, evidence_id: UUID, body: ConfirmReceipt, db: Db, member: Editor):
    """Record a payment the supplier has independently confirmed in their bank records."""
    org = member.organization_id
    row = db.execute(receipt_rows(org).where(BuyerPaymentEvidence.request_id == str(request_id),
                                            BuyerPaymentEvidence.id == str(evidence_id))).one_or_none()
    if row is None:
        raise HTTPException(404, "Payment receipt not found")
    evidence, invoice = row
    lock_receipt(db, evidence)
    reference = body.bank_reference.upper()
    if body.received_date > today(db, org) or not reference.isprintable():
        raise HTTPException(422, "Enter a bank transaction reference and a received date of today or earlier")
    recorded = recorded_allocation(db, org, evidence.id)
    if recorded:
        return {"id": recorded.id}
    payment = db.scalar(select(Payment).where(Payment.organization_id == org, Payment.reference == reference))
    if payment is None:
        payment = Payment(organization_id=org, buyer_id=invoice.buyer_id, invoice_number=invoice.number,
                          reference=reference, received_date=body.received_date,
                          amount_minor=evidence.amount_minor, currency=invoice.currency)
        db.add(payment)
        try:
            db.flush()
        except IntegrityError:
            raise HTTPException(409, "This bank reference was just recorded. Try again.") from None
    else:
        payment = lock_payment(db, org, payment.id)
        if (payment.amount_minor != evidence.amount_minor or payment.received_date != body.received_date
                or payment.invoice_number not in (None, invoice.number)):
            raise HTTPException(409, "The existing bank payment has different details. Check the payment record.")
        if payment.allocated_minor:
            raise HTTPException(409, "This bank payment has already been applied.")
    allocation = apply_payment(db, payment, invoice.id, evidence.amount_minor, member.user_id, evidence.id,
                               acknowledge=True)
    commit(db)
    return {"id": allocation.id}


@router.get("/requests/{request_id}/evidence/{evidence_id}")
def supplier_evidence(request_id: UUID, evidence_id: UUID, db: Db, member: Workspace):
    evidence = db.scalar(select(BuyerPaymentEvidence).join(
        BuyerPaymentRequest, BuyerPaymentRequest.id == BuyerPaymentEvidence.request_id,
    ).where(BuyerPaymentRequest.organization_id == member.organization_id,
            BuyerPaymentRequest.id == str(request_id), BuyerPaymentEvidence.id == str(evidence_id)))
    if not evidence:
        raise HTTPException(404, "Attachment not found")
    return attachment_response(evidence.contents, evidence.media_type)
