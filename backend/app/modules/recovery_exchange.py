"""Real portal evidence exchange, original email import and analysis actions."""
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr
import hashlib
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, StringConstraints
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.db import new_id, now
from app.modules.buyer_access import require_active_buyer
from app.modules.buyer_mail import BuyerMail
from app.modules.buyer_portal import SignedIn, linked_buyer
from app.modules.identity.models import Organization
from app.modules.identity.router import Db
from app.modules.receivables.invoice_models import Invoice
from app.modules.receivables.models import Buyer
from app.modules.receivables.object_storage import StorageUnavailable, read_document, store_document
from app.modules.recovery_models import DisputeCase, DisputeEvent, DisputeEvidence, DisputeSource, EvidenceRequest, RecoveryApproval
from app.modules.recovery_routes import ComplaintCategory, Editor, Kind, MAX_UPLOAD, MEDIA, count_pages, open_case, scoped_case, scoped_evidence
from app.modules.recovery_service import KINDS, ingest, lock_invoice, note, queue_analysis

router = APIRouter(prefix="/recovery")
BUYER_VISIBLE_CHANNELS = ("buyer_portal", "portal", "ap_portal")
BUYER_VISIBLE_EVENTS = {
    "closed_paid": "Closed after verified payment allocation.",
    "resolved": "Resolved and closed by your supplier.",
    "reopened": "Reopened after a payment allocation reversal.",
}


class BuyerDisputeInput(BaseModel):
    invoice_id: UUID
    request_id: UUID
    category: ComplaintCategory = "other"
    statement: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=4000)]


class BuyerFollowupInput(BaseModel):
    request_id: UUID
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    mark_resolved: bool = False


class AnalyzeInput(BaseModel):
    request_id: UUID
    evidence_id: UUID | None = None
    provider_consent: bool = False


@router.post("/disputes/{case_id}/analyze", status_code=202)
def analyze(case_id: UUID, body: AnalyzeInput, db: Db, member: Editor):
    case, invoice = scoped_case(db, member.organization_id, case_id, lock=True)
    open_case(case)
    if body.evidence_id:
        scoped_evidence(db, case, body.evidence_id)
    try:
        row = queue_analysis(db, case, invoice, member.user_id, str(body.request_id),
                             evidence_id=str(body.evidence_id) if body.evidence_id else None, consent=body.provider_consent)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    db.commit()
    return {"id": row.id, "state": row.state}


@router.post("/disputes/{case_id}/requests/{request_id}/send")
def send_request(case_id: UUID, request_id: UUID, db: Db, member: Editor):
    case, invoice = scoped_case(db, member.organization_id, case_id, lock=True)
    row = db.scalar(select(EvidenceRequest).where(EvidenceRequest.id == str(request_id), EvidenceRequest.case_id == case.id))
    if not row:
        raise HTTPException(404, "Evidence request not found")
    if row.sent_at:
        return {"sent_at": row.sent_at}
    open_case(case)
    if row.fulfilled_at:
        raise HTTPException(409, "This document request is already fulfilled")
    require_active_buyer(db, case.organization_id, invoice.buyer_id)
    buyer = db.get(Buyer, invoice.buyer_id)
    message = BuyerMail(id=row.id, organization_id=case.organization_id, invoice_id=invoice.id, buyer_name=buyer.name,
                        recipient=buyer.id, subject=f"Document requested: {KINDS[row.kind]} · {invoice.number}"[:180],
                        body=f"Please share {KINDS[row.kind].lower()} for invoice {invoice.number}. "
                             "Open Documents in your Buyer Portal to upload the file for review.",
                        kind="update", status="sent", message_id=f"portal:evidence:{row.id}", sent_at=now())
    db.add(message)
    db.flush()
    row.sent_at, row.message_id = message.sent_at, message.id
    note(db, case, "evidence_request_sent", f"Requested {KINDS[row.kind]} from the buyer.", member.user_id)
    db.commit()
    return {"sent_at": row.sent_at}


def buyer_request(db, buyer_id, user, request_id, *, lock=False):
    access = linked_buyer(db, buyer_id, user)
    found = db.execute(select(EvidenceRequest, DisputeCase, Invoice).join(DisputeCase, DisputeCase.id == EvidenceRequest.case_id)
                       .join(Invoice, Invoice.id == DisputeCase.invoice_id).where(
                           EvidenceRequest.id == str(request_id), EvidenceRequest.sent_at.is_not(None),
                           DisputeCase.organization_id == access.organization_id, Invoice.buyer_id == access.buyer_id)).first()
    if not found:
        raise HTTPException(404, "Document request not found")
    row, case, invoice = found
    if lock:
        invoice = lock_invoice(db, access.organization_id, invoice.id)
        db.refresh(case)
        db.refresh(row)
    return row, case, invoice


@router.get("/buyer/{buyer_id}/requests")
def buyer_requests(buyer_id: UUID, db: Db, user: SignedIn, offset: Annotated[int, Query(ge=0)] = 0):
    access = linked_buyer(db, buyer_id, user)
    rows = db.execute(select(EvidenceRequest, Invoice.number, DisputeCase.status)
                      .join(DisputeCase, DisputeCase.id == EvidenceRequest.case_id).join(Invoice, Invoice.id == DisputeCase.invoice_id)
                      .where(DisputeCase.organization_id == access.organization_id, Invoice.buyer_id == access.buyer_id,
                             EvidenceRequest.sent_at.is_not(None))
                      .order_by(EvidenceRequest.sent_at.desc(), EvidenceRequest.id).offset(offset).limit(26)).all()
    return {"items": [{"id": row.id, "kind": row.kind, "label": KINDS[row.kind], "invoice_number": number,
                       "sent_at": row.sent_at, "fulfilled_at": row.fulfilled_at, "case_status": status,
                       "uploads": [{"id": file.id, "filename": file.filename, "status": file.review_state,
                                    "created_at": file.created_at} for file in db.scalars(select(DisputeEvidence).where(
                                        DisputeEvidence.request_id == row.id, DisputeEvidence.created_by == user.id,
                                        DisputeEvidence.case_id == row.case_id).order_by(DisputeEvidence.created_at.desc()))]}
                      for row, number, status in rows[:25]], "has_more": len(rows) > 25}


async def read_upload(request):
    media = request.headers.get("content-type", "").partition(";")[0].lower()
    if media not in MEDIA:
        raise HTTPException(415, "Choose a PDF, PNG, JPEG or WebP file")
    contents = bytearray()
    async for chunk in request.stream():
        if len(contents) + len(chunk) > MAX_UPLOAD:
            raise HTTPException(413, "Evidence must be 5 MB or smaller")
        contents.extend(chunk)
    pages = await run_in_threadpool(count_pages, bytes(contents), media)
    return bytes(contents), media, pages


@router.post("/buyer/{buyer_id}/requests/{request_id}/upload", status_code=201)
async def buyer_upload(buyer_id: UUID, request_id: UUID, request: Request, db: Db, user: SignedIn,
                       filename: Annotated[str, Query(min_length=1, max_length=160)]):
    buyer_request(db, buyer_id, user, request_id)
    contents, media, pages = await read_upload(request)
    row, case, invoice = buyer_request(db, buyer_id, user, request_id, lock=True)
    open_case(case)
    if row.fulfilled_at:
        raise HTTPException(409, "This request has already been verified")
    digest = hashlib.sha256(contents).hexdigest()
    existing = db.scalar(select(DisputeEvidence).where(DisputeEvidence.case_id == case.id,
                                                       DisputeEvidence.kind == row.kind, DisputeEvidence.sha256 == digest))
    if existing:
        return {"status": existing.review_state}
    try:
        await run_in_threadpool(store_document, case.organization_id, digest, contents)
    except StorageUnavailable as error:
        raise HTTPException(503, str(error)) from error
    file = DisputeEvidence(case_id=case.id, kind=row.kind, request_id=row.id,
                           filename=filename.replace("\\", "/").rsplit("/", 1)[-1] or "Evidence",
                           sha256=digest, media_type=media, pages=pages, created_by=user.id)
    db.add(file)
    note(db, case, "buyer_evidence_received", f"Buyer uploaded {KINDS[row.kind]} for review.", user.id)
    db.flush()
    queue_analysis(db, case, invoice, user.id, new_id(), evidence_id=file.id)
    db.commit()
    return {"status": file.review_state}


@router.post("/invoices/{invoice_id}/import-email", status_code=201)
async def import_email(invoice_id: UUID, request: Request, db: Db, member: Editor,
                       confirmed_context: bool = False):
    """Import a real .eml, explicitly reviewed by staff; From alone is not authentication."""
    if not confirmed_context:
        raise HTTPException(422, "Confirm that you verified this email's sender and invoice context before import")
    contents = bytearray()
    async for chunk in request.stream():
        if len(contents) + len(chunk) > MAX_UPLOAD:
            raise HTTPException(413, "Email must be 5 MB or smaller")
        contents.extend(chunk)
    email = BytesParser(policy=policy.default).parsebytes(bytes(contents))
    plain = email.get_body(preferencelist=("plain",))
    if plain is None:
        raise HTTPException(422, "Choose an email containing a plain-text message")
    try:
        text = plain.get_content().strip()
    except (ValueError, LookupError):
        raise HTTPException(422, "The message encoding could not be read") from None
    if not text or len(text) > 4000:
        raise HTTPException(422, "The email body must contain 1–4000 characters")
    invoice = lock_invoice(db, member.organization_id, str(invoice_id))
    if not invoice:
        raise HTTPException(404, "Invoice not found")
    buyer = db.get(Buyer, invoice.buyer_id)
    sender = parseaddr(str(email.get("From", "")))[1].lower()
    if not buyer.email or sender != buyer.email.lower():
        raise HTTPException(422, "Email sender must match the saved buyer email; verify/update the buyer contact first")
    digest = hashlib.sha256(contents).hexdigest()
    case = ingest(db, invoice, "email", digest, text, actor=member.user_id)
    existing = db.scalar(select(DisputeEvidence).where(DisputeEvidence.case_id == case.id, DisputeEvidence.sha256 == digest))
    if not existing:
        try:
            store_document(case.organization_id, digest, bytes(contents))
        except StorageUnavailable as error:
            raise HTTPException(503, str(error)) from error
        db.add(DisputeEvidence(case_id=case.id, kind="correspondence", filename="buyer-message.eml",
                              media_type="message/rfc822", pages=1, sha256=digest, created_by=member.user_id,
                              facts={"sender": sender, "subject": str(email.get("Subject", ""))[:180],
                                     "message_id": str(email.get("Message-ID", ""))[:500],
                                     "thread_id": str(email.get("In-Reply-To", ""))[:500],
                                     "source_date": str(email.get("Date", ""))[:100],
                                     "note": "Sender and invoice context confirmed by importing staff; email headers are assertions."}))
    db.commit()
    return {"id": case.id}


def buyer_scoped_case(db, buyer_id, user, case_id, *, lock=False):
    access = linked_buyer(db, buyer_id, user)
    found = db.execute(
        select(DisputeCase, Invoice)
        .join(Invoice, Invoice.id == DisputeCase.invoice_id)
        .where(
            DisputeCase.id == str(case_id),
            DisputeCase.organization_id == access.organization_id,
            Invoice.buyer_id == access.buyer_id,
        )
    ).first()
    if not found:
        raise HTTPException(404, "Dispute not found")
    case, invoice = found
    if lock:
        invoice = lock_invoice(db, access.organization_id, invoice.id)
        db.refresh(case)
    return access, case, invoice


@router.get("/buyer/{buyer_id}/invoices")
def buyer_dispute_invoices(buyer_id: UUID, db: Db, user: SignedIn):
    access = linked_buyer(db, buyer_id, user)
    rows = db.execute(
        select(Invoice, DisputeCase.id, DisputeCase.status)
        .outerjoin(
            DisputeCase,
            (DisputeCase.organization_id == Invoice.organization_id) & (DisputeCase.invoice_id == Invoice.id),
        )
        .where(Invoice.organization_id == access.organization_id, Invoice.buyer_id == access.buyer_id)
        .order_by(Invoice.issue_date.desc(), Invoice.id)
        .limit(100)
    ).all()
    return [
        {
            "id": inv.id,
            "number": inv.number,
            "issue_date": inv.issue_date.isoformat(),
            "due_date": inv.due_date.isoformat() if inv.due_date else None,
            "currency": inv.currency,
            "total_minor": inv.total_minor,
            "paid_minor": inv.paid_minor,
            "balance_minor": inv.total_minor - inv.paid_minor,
            "dispute_id": dispute_id,
            "dispute_status": dispute_status,
        }
        for inv, dispute_id, dispute_status in rows
    ]


@router.get("/buyer/{buyer_id}/disputes")
def buyer_disputes(buyer_id: UUID, db: Db, user: SignedIn, offset: Annotated[int, Query(ge=0)] = 0):
    access = linked_buyer(db, buyer_id, user)
    all_rows = db.execute(
        select(DisputeCase, Invoice)
        .join(Invoice, Invoice.id == DisputeCase.invoice_id)
        .where(DisputeCase.organization_id == access.organization_id, Invoice.buyer_id == access.buyer_id)
        .order_by(DisputeCase.opened_at.desc(), DisputeCase.id)
    ).all()
    all_ids = [case.id for case, _ in all_rows]
    open_req_by_case: dict[str, int] = {}
    if all_ids:
        for cid, sent_at, fulfilled_at in db.execute(
            select(EvidenceRequest.case_id, EvidenceRequest.sent_at, EvidenceRequest.fulfilled_at)
            .where(EvidenceRequest.case_id.in_(all_ids))
        ):
            if sent_at is not None and fulfilled_at is None:
                open_req_by_case[cid] = open_req_by_case.get(cid, 0) + 1
    page_rows = all_rows[offset:offset + 25]
    page_ids = [case.id for case, _ in page_rows]
    sources_by_case: dict[str, list] = {}
    reply_counts: dict[str, int] = {}
    if page_ids:
        for src in db.scalars(
            select(DisputeSource)
            .where(DisputeSource.case_id.in_(page_ids), DisputeSource.channel.in_(BUYER_VISIBLE_CHANNELS))
            .order_by(DisputeSource.received_at.desc(), DisputeSource.id)
        ):
            sources_by_case.setdefault(src.case_id, []).append(src)
        inv_by_case = {case.id: inv.id for case, inv in page_rows}
        approvals = db.execute(
            select(RecoveryApproval.id, RecoveryApproval.case_id)
            .where(RecoveryApproval.case_id.in_(page_ids), RecoveryApproval.kind == "corrective_action")
        ).all()
        ref_to_case = {f"portal:recovery:{aid}": cid for aid, cid in approvals}
        if ref_to_case:
            for mail in db.scalars(select(BuyerMail).where(
                BuyerMail.organization_id == access.organization_id,
                BuyerMail.recipient == access.buyer_id,
                BuyerMail.invoice_id.in_(set(inv_by_case.values())),
                BuyerMail.message_id.in_(set(ref_to_case.keys())),
            )):
                cid = ref_to_case.get(mail.message_id)
                if cid:
                    reply_counts[cid] = reply_counts.get(cid, 0) + 1

    counts = {
        "total": len(all_rows),
        "open": sum(1 for case, _ in all_rows if case.status == "open"),
        "docs_needed": sum(1 for case, _ in all_rows if case.status == "open" and open_req_by_case.get(case.id, 0) > 0),
        "resolved": sum(1 for case, _ in all_rows if case.status in ("resolved", "closed_paid")),
    }
    items = []
    for case, inv in page_rows:
        srcs = sources_by_case.get(case.id, [])
        latest = srcs[0] if srcs else None
        items.append({
            "id": case.id,
            "invoice_id": inv.id,
            "invoice_number": inv.number,
            "status": case.status,
            "opened_at": case.opened_at,
            "closed_at": case.closed_at,
            "due_date": inv.due_date.isoformat() if inv.due_date else None,
            "currency": inv.currency,
            "total_minor": inv.total_minor,
            "paid_minor": inv.paid_minor,
            "balance_minor": inv.total_minor - inv.paid_minor,
            "category": latest.category if latest else "other",
            "latest_message": (latest.assertion[:200] + "…" if len(latest.assertion) > 200 else latest.assertion) if latest else "",
            "message_count": len(srcs) + reply_counts.get(case.id, 0),
            "supplier_replies": reply_counts.get(case.id, 0),
            "open_requests": open_req_by_case.get(case.id, 0),
        })
    return {"items": items, "has_more": len(all_rows) > offset + 25, "counts": counts}


@router.post("/buyer/{buyer_id}/disputes", status_code=201)
def create_buyer_dispute(buyer_id: UUID, body: BuyerDisputeInput, db: Db, user: SignedIn):
    access = linked_buyer(db, buyer_id, user)
    invoice = db.scalar(select(Invoice).where(
        Invoice.id == str(body.invoice_id),
        Invoice.organization_id == access.organization_id,
        Invoice.buyer_id == access.buyer_id,
    ))
    if not invoice:
        raise HTTPException(404, "Invoice not found")
    invoice = lock_invoice(db, access.organization_id, invoice.id)
    case = ingest(db, invoice, "buyer_portal", str(body.request_id), body.statement,
                  actor=user.id, category=body.category)
    db.commit()
    return {"id": case.id, "status": case.status}


@router.get("/buyer/{buyer_id}/disputes/{case_id}")
def buyer_dispute_detail(buyer_id: UUID, case_id: UUID, db: Db, user: SignedIn):
    access, case, invoice = buyer_scoped_case(db, buyer_id, user, case_id)
    supplier = db.get(Organization, access.organization_id).name
    buyer = db.get(Buyer, access.buyer_id).name
    thread = []
    for src in db.scalars(select(DisputeSource).where(
        DisputeSource.case_id == case.id, DisputeSource.channel.in_(BUYER_VISIBLE_CHANNELS),
    ).order_by(DisputeSource.received_at, DisputeSource.id)):
        thread.append({
            "id": "s:" + src.id,
            "author": "buyer",
            "channel": src.channel,
            "category": src.category,
            "body": src.assertion,
            "created_at": src.received_at,
        })
    approval_ids = list(db.scalars(select(RecoveryApproval.id).where(
        RecoveryApproval.case_id == case.id, RecoveryApproval.kind == "corrective_action",
    )))
    if approval_ids:
        refs = {f"portal:recovery:{aid}" for aid in approval_ids}
        for mail in db.scalars(select(BuyerMail).where(
            BuyerMail.organization_id == access.organization_id,
            BuyerMail.recipient == access.buyer_id,
            BuyerMail.invoice_id == invoice.id,
            BuyerMail.message_id.in_(refs),
        ).order_by(BuyerMail.sent_at, BuyerMail.id)):
            thread.append({
                "id": "m:" + mail.id,
                "author": "supplier",
                "channel": "supplier_reply",
                "category": "response",
                "body": mail.body,
                "created_at": mail.sent_at or mail.created_at,
            })
    for ev in db.scalars(select(DisputeEvent).where(
        DisputeEvent.case_id == case.id, DisputeEvent.action.in_(set(BUYER_VISIBLE_EVENTS.keys()) | {"buyer_confirmed_resolved"}),
    ).order_by(DisputeEvent.created_at, DisputeEvent.id)):
        thread.append({
            "id": "e:" + ev.id,
            "author": "system",
            "channel": ev.action,
            "category": "status",
            "body": "You indicated this issue is resolved. Waiting for supplier verification."
            if ev.action == "buyer_confirmed_resolved" else BUYER_VISIBLE_EVENTS[ev.action],
            "created_at": ev.created_at,
        })
    thread.sort(key=lambda item: (item["created_at"], item["id"]))
    buyer_files = list(db.scalars(select(DisputeEvidence).where(
        DisputeEvidence.case_id == case.id, DisputeEvidence.created_by == user.id,
    ).order_by(DisputeEvidence.created_at.desc(), DisputeEvidence.id)))
    requests = list(db.scalars(select(EvidenceRequest).where(
        EvidenceRequest.case_id == case.id, EvidenceRequest.sent_at.is_not(None),
    ).order_by(EvidenceRequest.sent_at.desc(), EvidenceRequest.id)))
    return {
        "id": case.id,
        "status": case.status,
        "opened_at": case.opened_at,
        "closed_at": case.closed_at,
        "supplier": supplier,
        "buyer": buyer,
        "invoice": {
            "id": invoice.id, "number": invoice.number, "issue_date": invoice.issue_date.isoformat(),
            "due_date": invoice.due_date.isoformat() if invoice.due_date else None,
            "currency": invoice.currency, "total_minor": invoice.total_minor,
            "paid_minor": invoice.paid_minor, "balance_minor": invoice.total_minor - invoice.paid_minor,
        },
        "thread": thread,
        "requests": [
            {
                "id": req.id, "kind": req.kind, "label": KINDS[req.kind],
                "sent_at": req.sent_at, "fulfilled_at": req.fulfilled_at,
                "uploads": [
                    {"id": file.id, "filename": file.filename, "status": file.review_state, "created_at": file.created_at}
                    for file in buyer_files if file.request_id == req.id
                ],
            }
            for req in requests
        ],
        "uploads": [
            {"id": file.id, "kind": file.kind, "label": KINDS[file.kind], "filename": file.filename,
             "status": file.review_state, "created_at": file.created_at, "request_id": file.request_id}
            for file in buyer_files
        ],
    }


@router.post("/buyer/{buyer_id}/disputes/{case_id}/messages", status_code=201)
def buyer_dispute_message(buyer_id: UUID, case_id: UUID, body: BuyerFollowupInput, db: Db, user: SignedIn):
    _, case, _ = buyer_scoped_case(db, buyer_id, user, case_id, lock=True)
    existing = db.scalar(select(DisputeSource).where(
        DisputeSource.case_id == case.id, DisputeSource.channel == "buyer_portal",
        DisputeSource.reference == str(body.request_id),
    ))
    if existing:
        return {"id": existing.id, "created_at": existing.received_at}
    open_case(case)
    src = DisputeSource(
        case_id=case.id, channel="buyer_portal", reference=str(body.request_id),
        category="other", assertion=body.body, received_at=now(),
    )
    db.add(src)
    if body.mark_resolved:
        note(db, case, "buyer_confirmed_resolved", f"Buyer confirmed issue resolved: {body.body}"[:500], user.id)
    else:
        note(db, case, "buyer_followup", f"Buyer added a complaint update: {body.body}"[:500], user.id)
    db.commit()
    return {"id": src.id, "created_at": src.received_at}


@router.post("/buyer/{buyer_id}/disputes/{case_id}/evidence", status_code=201)
async def buyer_dispute_upload(buyer_id: UUID, case_id: UUID, kind: Kind, request: Request, db: Db, user: SignedIn,
                               filename: Annotated[str, Query(min_length=1, max_length=160)],
                               request_id: UUID | None = None):
    buyer_scoped_case(db, buyer_id, user, case_id)
    contents, media, pages = await read_upload(request)
    _, case, invoice = buyer_scoped_case(db, buyer_id, user, case_id, lock=True)
    open_case(case)
    linked_request_id = None
    if request_id is not None:
        req = db.scalar(select(EvidenceRequest).where(
            EvidenceRequest.id == str(request_id), EvidenceRequest.case_id == case.id, EvidenceRequest.sent_at.is_not(None),
        ))
        if not req:
            raise HTTPException(404, "Document request not found")
        if req.fulfilled_at:
            raise HTTPException(409, "This request has already been verified")
        linked_request_id = req.id
        kind = req.kind
    digest = hashlib.sha256(contents).hexdigest()
    existing = db.scalar(select(DisputeEvidence).where(
        DisputeEvidence.case_id == case.id, DisputeEvidence.kind == kind, DisputeEvidence.sha256 == digest,
    ))
    if existing:
        if existing.created_by == user.id:
            return {"id": existing.id, "status": existing.review_state}
        return {"status": existing.review_state}
    try:
        await run_in_threadpool(store_document, case.organization_id, digest, contents)
    except StorageUnavailable as error:
        raise HTTPException(503, str(error)) from error
    file = DisputeEvidence(
        case_id=case.id, kind=kind, request_id=linked_request_id,
        filename=filename.replace("\\", "/").rsplit("/", 1)[-1] or "Evidence",
        sha256=digest, media_type=media, pages=pages, created_by=user.id,
    )
    db.add(file)
    note(db, case, "buyer_evidence_received", f"Buyer uploaded {KINDS[kind]} for review.", user.id)
    db.flush()
    queue_analysis(db, case, invoice, user.id, new_id(), evidence_id=file.id)
    db.commit()
    return {"id": file.id, "status": file.review_state}


@router.get("/buyer/{buyer_id}/disputes/{case_id}/evidence/{evidence_id}")
def buyer_download_upload(buyer_id: UUID, case_id: UUID, evidence_id: UUID, db: Db, user: SignedIn):
    _, case, _ = buyer_scoped_case(db, buyer_id, user, case_id)
    row = db.scalar(select(DisputeEvidence).where(
        DisputeEvidence.id == str(evidence_id), DisputeEvidence.case_id == case.id,
        DisputeEvidence.created_by == user.id,
    ))
    if not row:
        raise HTTPException(404, "Uploaded file not found")
    try:
        data = read_document(case.organization_id, row.sha256, None)
    except StorageUnavailable as error:
        raise HTTPException(503, str(error)) from error
    return Response(data, media_type=row.media_type,
                    headers={"Content-Disposition": "attachment", "X-Content-Type-Options": "nosniff"})
