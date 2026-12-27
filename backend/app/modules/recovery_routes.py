from datetime import date
from decimal import Decimal
import hashlib
from io import BytesIO
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
import pymupdf
from sqlalchemy import select, update
from starlette.concurrency import run_in_threadpool

from app.db import now
from app.modules.collections_models import CollectionCase
from app.modules.identity.models import Membership
from app.modules.identity.router import Db, Workspace, require_editor
from app.modules.receivables.invoice_models import Document, Invoice
from app.modules.receivables.models import Buyer
from app.modules.receivables.object_storage import StorageUnavailable, read_document, store_document
from app.modules.recovery_legal import retrieve
from app.modules.recovery_models import DisputeCase, DisputeEvent, DisputeEvidence, EvidenceRequest, RecoveryApproval, RecoveryRun
from app.modules.recovery_report import recovery_pdf
from app.modules.recovery_service import (
    KINDS, REQUIRED, evidence_view, fingerprint, ingest, lock_invoice, note, snapshot, sync_requests, queue_analysis,
)

router = APIRouter(prefix="/recovery")
Editor = Annotated[Membership, Depends(require_editor)]
Kind = Literal["invoice", "purchase_order", "delivery", "registration", "agreement", "correspondence", "resolution"]
ComplaintCategory = Literal["delivery", "purchase_order", "amount", "quality", "duplicate", "tax", "other"]
ProposalKind = Literal["corrective_action", "escalation", "close"]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
MAX_UPLOAD = 5 * 1024 * 1024
MEDIA = {"application/pdf": "pdf", "image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}


class ManualDispute(BaseModel):
    invoice_id: UUID
    request_id: UUID
    statement: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=4000)]
    category: ComplaintCategory | None = None


class EvidenceReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["verified", "rejected"]
    page: int | None = Field(default=None, ge=1, le=150)
    reference: Reference | None = None
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")] | None = None
    total: Decimal | None = Field(default=None, gt=0, lt=10**12, decimal_places=2)
    document_date: date | None = None
    classification: Literal["micro", "small", "medium", "unregistered"] | None = None
    delivery_outcome: Literal["accepted", "partial", "objected", "unknown"] | None = None
    explanation: ShortText


class EvidenceRequestInput(BaseModel):
    kind: Kind


class ProposalInput(BaseModel):
    request_id: UUID
    kind: ProposalKind
    explanation: ShortText
    buyer_message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1200)] | None = None


class DecisionInput(BaseModel):
    decision: Literal["approved", "rejected"]
    explanation: ShortText


def scoped_case(db, organization_id, case_id, *, lock=False):
    case = db.scalar(select(DisputeCase).where(DisputeCase.id == str(case_id),
                                               DisputeCase.organization_id == organization_id))
    if not case:
        raise HTTPException(404, "Dispute not found")
    if lock:
        invoice = lock_invoice(db, organization_id, case.invoice_id)
        db.refresh(case)
    else:
        invoice = db.get(Invoice, case.invoice_id)
    return case, invoice


def scoped_evidence(db, case, evidence_id):
    row = db.scalar(select(DisputeEvidence).where(DisputeEvidence.id == str(evidence_id),
                                                 DisputeEvidence.case_id == case.id))
    if not row:
        raise HTTPException(404, "Evidence not found")
    return row


def open_case(case):
    if case.status != "open":
        raise HTTPException(409, "This dispute is closed")


@router.get("/disputes")
def disputes(db: Db, member: Workspace, status: Literal["all", "open", "needs_action", "closed_paid", "resolved"] = "all",
             q: Annotated[str, Query(max_length=120)] = "", offset: Annotated[int, Query(ge=0)] = 0):
    from app.modules.recovery_models import DisputeSource

    all_cases = db.execute(select(DisputeCase.id, DisputeCase.status, DisputeCase.invoice_id)
                           .where(DisputeCase.organization_id == member.organization_id)).all()
    all_ids = [cid for cid, _, _ in all_cases]
    verified_by_case: dict[str, set[str]] = {}
    pending_ev_by_case: dict[str, int] = {}
    pending_ap_by_case: dict[str, int] = {}
    open_req_by_case: dict[str, int] = {}
    if all_ids:
        for cid, kind, rev_state in db.execute(
            select(DisputeEvidence.case_id, DisputeEvidence.kind, DisputeEvidence.review_state)
            .where(DisputeEvidence.case_id.in_(all_ids))
        ):
            if rev_state == "verified":
                verified_by_case.setdefault(cid, set()).add(kind)
            elif rev_state == "pending":
                pending_ev_by_case[cid] = pending_ev_by_case.get(cid, 0) + 1
        open_inv_ids = [inv_id for _, st, inv_id in all_cases if st == "open"]
        if open_inv_ids:
            reviewed_docs = set(db.scalars(select(Document.invoice_id).where(
                Document.organization_id == member.organization_id,
                Document.invoice_id.in_(open_inv_ids), Document.status == "reviewed",
            )))
            for cid, st, inv_id in all_cases:
                if st == "open" and inv_id in reviewed_docs:
                    verified_by_case.setdefault(cid, set()).add("invoice")
        for cid, in db.execute(
            select(RecoveryApproval.case_id).where(RecoveryApproval.case_id.in_(all_ids), RecoveryApproval.state == "pending")
        ):
            pending_ap_by_case[cid] = pending_ap_by_case.get(cid, 0) + 1
        for cid, sent_at, fulfilled_at in db.execute(
            select(EvidenceRequest.case_id, EvidenceRequest.sent_at, EvidenceRequest.fulfilled_at)
            .where(EvidenceRequest.case_id.in_(all_ids))
        ):
            if sent_at is not None and fulfilled_at is None:
                open_req_by_case[cid] = open_req_by_case.get(cid, 0) + 1

    def needs_action_case(cid, st):
        if st != "open":
            return False
        req_done = len(verified_by_case.get(cid, set()) & set(REQUIRED))
        return req_done < len(REQUIRED) or pending_ev_by_case.get(cid, 0) > 0 or pending_ap_by_case.get(cid, 0) > 0

    counts = {
        "total": len(all_cases),
        "open": sum(1 for _, st, _ in all_cases if st == "open"),
        "needs_action": sum(1 for cid, st, _ in all_cases if needs_action_case(cid, st)),
        "resolved": sum(1 for _, st, _ in all_cases if st == "resolved"),
        "closed_paid": sum(1 for _, st, _ in all_cases if st == "closed_paid"),
    }

    query = (select(DisputeCase, Invoice, Buyer.name).join(Invoice, Invoice.id == DisputeCase.invoice_id)
             .join(Buyer, Buyer.id == Invoice.buyer_id).where(DisputeCase.organization_id == member.organization_id))
    if status == "needs_action":
        action_ids = [cid for cid, st, _ in all_cases if needs_action_case(cid, st)]
        if not action_ids:
            return {"items": [], "has_more": False, "counts": counts}
        query = query.where(DisputeCase.id.in_(action_ids))
    elif status != "all":
        query = query.where(DisputeCase.status == status)
    if q.strip():
        query = query.where(Invoice.number.icontains(q.strip(), autoescape=True) | Buyer.name.icontains(q.strip(), autoescape=True))
    rows = db.execute(query.order_by(DisputeCase.opened_at.desc(), DisputeCase.id).offset(offset).limit(51)).all()
    page_rows = rows[:50]
    page_ids = [case.id for case, _, _ in page_rows]
    sources_by_case: dict[str, list] = {}
    if page_ids:
        for src in db.scalars(select(DisputeSource).where(DisputeSource.case_id.in_(page_ids))
                              .order_by(DisputeSource.received_at.desc(), DisputeSource.id)):
            sources_by_case.setdefault(src.case_id, []).append(src)
    items = []
    for case, invoice, buyer in page_rows:
        case_sources = sources_by_case.get(case.id, [])
        latest = case_sources[0] if case_sources else None
        req_done = len(verified_by_case.get(case.id, set()) & set(REQUIRED))
        items.append({
            "id": case.id, "status": case.status, "invoice_number": invoice.number, "buyer": buyer,
            "opened_at": case.opened_at, "closed_at": case.closed_at,
            "total_minor": invoice.total_minor, "paid_minor": invoice.paid_minor,
            "balance_minor": invoice.total_minor - invoice.paid_minor, "currency": invoice.currency,
            "due_date": invoice.due_date.isoformat() if invoice.due_date else None,
            "category": latest.category if latest else "other",
            "latest_statement": (latest.assertion[:220] + "…" if len(latest.assertion) > 220 else latest.assertion) if latest else "",
            "source_count": len(case_sources),
            "verified_required": req_done, "required_total": len(REQUIRED),
            "pending_evidence": pending_ev_by_case.get(case.id, 0),
            "pending_approvals": pending_ap_by_case.get(case.id, 0),
            "open_requests": open_req_by_case.get(case.id, 0),
        })
    return {"items": items, "has_more": len(rows) > 50, "counts": counts}


@router.get("/invoice-options")
def invoice_options(db: Db, member: Editor, q: Annotated[str, Query(max_length=120)] = ""):
    query = (
        select(Invoice.id, Invoice.number, Buyer.name, Invoice.total_minor, Invoice.paid_minor,
               Invoice.currency, Invoice.due_date, DisputeCase.id, DisputeCase.status)
        .join(Buyer, Buyer.id == Invoice.buyer_id)
        .outerjoin(
            DisputeCase,
            (DisputeCase.organization_id == Invoice.organization_id) & (DisputeCase.invoice_id == Invoice.id),
        )
        .where(Invoice.organization_id == member.organization_id)
    )
    term = q.strip()
    if term:
        query = query.where(
            Invoice.number.icontains(term, autoescape=True) | Buyer.name.icontains(term, autoescape=True)
        )
    rows = db.execute(query.order_by(Invoice.issue_date.desc(), Invoice.id).limit(100)).all()
    return [
        {
            "id": key,
            "number": number,
            "buyer": name,
            "balance_minor": total - paid,
            "currency": currency,
            "due_date": due_date.isoformat() if due_date else None,
            "dispute_id": dispute_id,
            "dispute_status": dispute_status,
        }
        for key, number, name, total, paid, currency, due_date, dispute_id, dispute_status in rows
    ]


@router.post("/disputes", status_code=201)
def create_dispute(body: ManualDispute, db: Db, member: Editor):
    invoice = lock_invoice(db, member.organization_id, str(body.invoice_id))
    if not invoice:
        raise HTTPException(404, "Invoice not found")
    case = ingest(db, invoice, "staff", str(body.request_id), body.statement, actor=member.user_id, category=body.category)
    db.commit()
    return {"id": case.id}


@router.get("/disputes/{case_id}")
def detail(case_id: UUID, db: Db, member: Workspace):
    from app.modules.buyer_mail import BuyerMail

    case, invoice = scoped_case(db, member.organization_id, case_id)
    current = snapshot(db, case, invoice)
    digest = fingerprint(current)
    extracts = {row.id: row.extraction for row in db.scalars(select(DisputeEvidence).where(DisputeEvidence.case_id == case.id))}
    requests = db.scalars(select(EvidenceRequest).where(EvidenceRequest.case_id == case.id)
                          .order_by(EvidenceRequest.made_at, EvidenceRequest.kind)).all()
    events = db.scalars(select(DisputeEvent).where(DisputeEvent.case_id == case.id)
                        .order_by(DisputeEvent.created_at.desc(), DisputeEvent.id).limit(100))
    case_approvals = db.scalars(select(RecoveryApproval).where(RecoveryApproval.case_id == case.id)
                                .order_by(RecoveryApproval.requested_at.desc(), RecoveryApproval.id.desc())).all()
    sent_refs = {f"portal:recovery:{row.id}" for row in case_approvals if row.kind == "corrective_action"}
    sent_replies = []
    if sent_refs:
        for mail in db.scalars(select(BuyerMail).where(
            BuyerMail.organization_id == case.organization_id, BuyerMail.invoice_id == case.invoice_id,
            BuyerMail.message_id.in_(sent_refs),
        ).order_by(BuyerMail.sent_at, BuyerMail.id)):
            sent_replies.append({"id": mail.id, "subject": mail.subject, "body": mail.body, "sent_at": mail.sent_at})
    return {**current, "evidence": [{**row, "extraction": extracts.get(row["id"], {})} for row in current["evidence"]],
            "runs": [{"id": row.id, "state": row.state, "created_at": row.created_at, "completed_at": row.completed_at,
                      "evidence_id": row.evidence_id, "result": {key: value for key, value in row.result.items()
                                                                 if key in ("error", "trace", "ai", "issues")},
                      "stale": row.fingerprint != digest}
                     for row in db.scalars(select(RecoveryRun).where(RecoveryRun.case_id == case.id)
                                           .order_by(RecoveryRun.created_at.desc(), RecoveryRun.id).limit(10))],
            "requests": [{"id": row.id, "kind": row.kind, "made_at": row.made_at, "fulfilled_at": row.fulfilled_at,
                          "sent_at": row.sent_at}
                         for row in requests],
            "replies": sent_replies,
            "approvals": [{"id": row.id, "kind": row.kind, "state": row.state, "requested_at": row.requested_at,
                           "decided_at": row.decided_at} for row in case_approvals],
            "timeline": [{"action": row.action, "note": row.note, "time": row.created_at, "actor": row.actor}
                         for row in events]}


@router.post("/disputes/{case_id}/requests", status_code=201)
def request_evidence(case_id: UUID, body: EvidenceRequestInput, db: Db, member: Editor):
    case, invoice = scoped_case(db, member.organization_id, case_id, lock=True)
    open_case(case)
    row = db.scalar(select(EvidenceRequest).where(EvidenceRequest.case_id == case.id, EvidenceRequest.kind == body.kind))
    if row is None:
        row = EvidenceRequest(case_id=case.id, kind=body.kind)
        db.add(row)
        note(db, case, "evidence_requested", KINDS[body.kind], member.user_id)
    sync_requests(db, case)
    db.commit()
    return {"kind": row.kind, "fulfilled_at": row.fulfilled_at}


def count_pages(contents, media):
    try:
        if media == "application/pdf":
            if not contents.startswith(b"%PDF-"):
                raise ValueError
            with pymupdf.open(stream=contents, filetype="pdf") as pdf:
                if pdf.is_encrypted or not 1 <= len(pdf) <= 150:
                    raise ValueError
                return len(pdf)
        with Image.open(BytesIO(contents)) as image:
            if image.format != MEDIA[media] or image.width * image.height > 25_000_000 or image.n_frames != 1:
                raise ValueError
            image.verify()
            return 1
    except (ValueError, RuntimeError, OSError, Image.DecompressionBombError) as error:
        raise HTTPException(422, "Upload a valid, readable PDF or PNG/JPEG/WebP image") from error


@router.post("/disputes/{case_id}/evidence", status_code=201)
async def upload_evidence(case_id: UUID, kind: Kind, filename: Annotated[str, Query(min_length=1, max_length=160)],
                          request: Request, db: Db, member: Editor):
    scoped_case(db, member.organization_id, case_id)
    media = request.headers.get("content-type", "").partition(";")[0].lower()
    if media not in MEDIA:
        raise HTTPException(415, "Choose a PDF, PNG, JPEG or WebP file")
    contents = bytearray()
    async for chunk in request.stream():
        if len(contents) + len(chunk) > MAX_UPLOAD:
            raise HTTPException(413, "Evidence must be 5 MB or smaller")
        contents.extend(chunk)
    pages = await run_in_threadpool(count_pages, bytes(contents), media)
    digest = hashlib.sha256(contents).hexdigest()
    case, _ = scoped_case(db, member.organization_id, case_id, lock=True)
    open_case(case)
    existing = db.scalar(select(DisputeEvidence).where(DisputeEvidence.case_id == case.id,
                                                       DisputeEvidence.kind == kind, DisputeEvidence.sha256 == digest))
    if existing:
        return evidence_view(existing)
    safe_name = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    try:
        await run_in_threadpool(store_document, case.organization_id, digest, bytes(contents))
    except StorageUnavailable as error:
        raise HTTPException(503, str(error)) from error
    row = DisputeEvidence(case_id=case.id, kind=kind, filename=safe_name or KINDS[kind], media_type=media,
                          sha256=digest, pages=pages, created_by=member.user_id)
    db.add(row)
    note(db, case, "evidence_uploaded", row.filename, member.user_id)
    db.flush()
    from app.db import new_id
    queue_analysis(db, case, db.get(Invoice, case.invoice_id), member.user_id, new_id(), evidence_id=row.id)
    db.commit()
    return evidence_view(row)


@router.get("/disputes/{case_id}/evidence/{evidence_id}")
def download_evidence(case_id: UUID, evidence_id: UUID, db: Db, member: Workspace, original: bool = False):
    case, _ = scoped_case(db, member.organization_id, case_id)
    if original:
        row = db.scalar(select(Document).where(Document.id == str(evidence_id), Document.organization_id == case.organization_id,
                                                Document.invoice_id == case.invoice_id, Document.status == "reviewed"))
        if not row:
            raise HTTPException(404, "Original invoice not found")
    else:
        row = scoped_evidence(db, case, evidence_id)
    try:
        data = read_document(case.organization_id, row.sha256, row.contents if original else None)
    except StorageUnavailable as error:
        raise HTTPException(503, str(error)) from error
    return Response(data, media_type=row.media_type,
                    headers={"Content-Disposition": "attachment", "X-Content-Type-Options": "nosniff"})


def reviewed_facts(row, body):
    if body.decision == "rejected":
        return {"note": body.explanation}
    if not body.page or body.page > row.pages:
        raise HTTPException(422, "Select a page that exists in the uploaded evidence")
    facts = {"page": body.page, "note": body.explanation}
    if row.kind in ("purchase_order", "delivery", "agreement", "registration"):
        if not body.reference:
            raise HTTPException(422, "Enter the reference shown on the reviewed page")
        facts["reference"] = body.reference
    if row.kind == "purchase_order":
        if body.total is None or not body.currency:
            raise HTTPException(422, "A purchase order requires its total and currency")
        facts.update(total_minor=int(body.total * 100), currency=body.currency)
    if row.kind in ("delivery", "agreement", "registration"):
        if not body.document_date:
            raise HTTPException(422, "Enter the relevant date from the reviewed page")
        facts["date"] = body.document_date.isoformat()
    if row.kind == "registration":
        if not body.classification:
            raise HTTPException(422, "Choose the verified enterprise classification")
        facts["classification"] = body.classification
    if row.kind == "delivery":
        if not body.delivery_outcome:
            raise HTTPException(422, "Choose the documented acceptance outcome")
        facts["delivery_outcome"] = body.delivery_outcome
    return facts


@router.post("/disputes/{case_id}/evidence/{evidence_id}/review")
def review_evidence(case_id: UUID, evidence_id: UUID, body: EvidenceReview, db: Db, member: Editor):
    case, invoice = scoped_case(db, member.organization_id, case_id, lock=True)
    open_case(case)
    row = scoped_evidence(db, case, evidence_id)
    facts = reviewed_facts(row, body)
    row.facts, row.review_state = facts, body.decision
    row.reviewed_by, row.reviewed_at = member.user_id, now()
    note(db, case, "evidence_reviewed", f"{row.filename}: {body.decision}. {body.explanation}"[:500], member.user_id)
    sync_requests(db, case)
    from app.db import new_id
    queue_analysis(db, case, invoice, member.user_id, new_id())
    db.commit()
    return evidence_view(row)


@router.get("/legal")
def legal(db: Db, member: Workspace, q: Annotated[str, Query(min_length=2, max_length=200)], originals: bool = False):
    rows, engine = retrieve(db, q, originals=originals)
    return {"items": rows, "index": engine}


@router.get("/legal/sources")
def legal_sources(member: Workspace):
    from app.modules.recovery_legal import manifest
    return {"items": list(manifest().values())}


@router.get("/legal/archive")
def legal_archive(member: Workspace):
    from app.modules.recovery_archive import entries
    return [{key: value for key, value in row.items() if key not in ("pages", "filename")} for row in entries()]


@router.get("/legal/archive/{archive_id}")
def legal_original(archive_id: str, member: Workspace):
    from app.modules.recovery_archive import ROOT, entries
    row = next((row for row in entries() if row["id"] == archive_id and row["status"] == "archived"), None)
    if not row:
        raise HTTPException(404, "Archived source not found")
    is_pdf = row["filename"].endswith(".pdf")
    return Response((ROOT / row["filename"]).read_bytes(), media_type="application/pdf" if is_pdf else "text/plain",
                    headers={"Content-Disposition": 'attachment; filename="official-source.' + ("pdf" if is_pdf else "html") + '"',
                             "X-Content-Type-Options": "nosniff"})


def proposal_view(row, *, include_snapshot=False):
    value = {"id": row.id, "case_id": row.case_id, "kind": row.kind, "state": row.state,
             "invoice_number": row.snapshot["invoice"]["number"], "buyer": row.snapshot["buyer"],
             "requested_by": row.requested_by, "requested_at": row.requested_at,
             "decided_by": row.decided_by, "decided_at": row.decided_at, "decision_note": row.decision_note}
    return {**value, "snapshot": row.snapshot} if include_snapshot else value


@router.get("/approvals")
def approvals(db: Db, member: Workspace, case_id: UUID | None = None, offset: Annotated[int, Query(ge=0)] = 0,
              reports: bool = False):
    from app.modules.buyer_mail import BuyerMail

    base_query = select(RecoveryApproval).join(DisputeCase).where(DisputeCase.organization_id == member.organization_id)
    if case_id:
        base_query = base_query.where(DisputeCase.id == str(case_id))
    if reports:
        base_query = base_query.where(RecoveryApproval.kind == "escalation")
    all_rows = db.scalars(base_query).all()
    counts = {
        "total": len(all_rows),
        "pending": sum(1 for row in all_rows if row.state == "pending"),
        "approved": sum(1 for row in all_rows if row.state == "approved"),
        "rejected": sum(1 for row in all_rows if row.state == "rejected"),
        "stale": sum(1 for row in all_rows if row.state == "stale"),
    }
    rows = db.scalars(base_query.order_by(RecoveryApproval.requested_at.desc(), RecoveryApproval.id.desc())
                      .offset(offset).limit(51)).all()
    page_rows = rows[:50]
    sent_map: dict[str, int | None] = {}
    if page_rows:
        ids = [row.id for row in page_rows]
        for mail in db.scalars(select(BuyerMail).where(
            BuyerMail.organization_id == member.organization_id, BuyerMail.id.in_(ids),
        )):
            sent_map[mail.id] = mail.sent_at
    return {
        "items": [{**proposal_view(row), "sent_at": sent_map.get(row.id)} for row in page_rows],
        "has_more": len(rows) > 50,
        "counts": counts,
    }


@router.post("/disputes/{case_id}/proposals", status_code=201)
def prepare_proposal(case_id: UUID, body: ProposalInput, db: Db, member: Editor):
    case, invoice = scoped_case(db, member.organization_id, case_id, lock=True)
    existing = db.scalar(select(RecoveryApproval).where(RecoveryApproval.case_id == case.id,
                                                        RecoveryApproval.request_id == str(body.request_id)))
    if existing:
        if (existing.kind != body.kind or existing.snapshot["proposal_note"] != body.explanation
                or existing.snapshot.get("buyer_message") != body.buyer_message):
            raise HTTPException(409, "Request ID is already used for another proposal")
        return proposal_view(existing)
    open_case(case)
    if (body.kind == "corrective_action") != bool(body.buyer_message):
        raise HTTPException(422, "Provide the exact buyer message for a corrective action only")
    current = snapshot(db, case, invoice)
    if body.kind == "close" and not any(file["kind"] == "resolution" and file["review_state"] == "verified"
                                        for file in current["evidence"]):
        raise HTTPException(409, "Review a resolution confirmation before asking to close this dispute")
    row = RecoveryApproval(case_id=case.id, request_id=str(body.request_id), kind=body.kind,
                           fingerprint=fingerprint(current), snapshot={**current, "proposal_note": body.explanation,
                                                                       "buyer_message": body.buyer_message},
                           requested_by=member.user_id)
    db.add(row)
    note(db, case, "approval_requested", body.kind.replace("_", " "), member.user_id)
    db.commit()
    return proposal_view(row)


def scoped_proposal(db, org, approval_id):
    row = db.scalar(select(RecoveryApproval).join(DisputeCase).where(
        RecoveryApproval.id == str(approval_id), DisputeCase.organization_id == org))
    if not row:
        raise HTTPException(404, "Approval not found")
    return row


@router.get("/approvals/{approval_id}")
def approval_detail(approval_id: UUID, db: Db, member: Workspace):
    from app.modules.buyer_mail import BuyerMail

    row = scoped_proposal(db, member.organization_id, approval_id)
    case, invoice = scoped_case(db, member.organization_id, row.case_id)
    stale = row.state == "stale" or (
        (row.state == "pending" or row.state == "approved" and row.kind in ("escalation", "corrective_action"))
        and fingerprint(snapshot(db, case, invoice)) != row.fingerprint
    )
    delivery = db.scalar(select(BuyerMail.sent_at).where(
        BuyerMail.id == row.id, BuyerMail.organization_id == case.organization_id,
        BuyerMail.invoice_id == case.invoice_id, BuyerMail.message_id == f"portal:recovery:{row.id}",
    ))
    return {**proposal_view(row, include_snapshot=True), "stale": stale, "sent_at": delivery}


@router.post("/approvals/{approval_id}/decision")
def decide(approval_id: UUID, body: DecisionInput, db: Db, member: Workspace):
    if member.role not in ("owner", "admin"):
        raise HTTPException(403, "Only workspace owners and admins decide recovery proposals")
    row = scoped_proposal(db, member.organization_id, approval_id)
    case, invoice = scoped_case(db, member.organization_id, row.case_id, lock=True)
    db.refresh(row)
    if row.state != "pending":
        raise HTTPException(409, "This proposal already has a decision")
    row.state = body.decision
    row.decided_by, row.decided_at, row.decision_note = member.user_id, now(), body.explanation
    if fingerprint(snapshot(db, case, invoice)) != row.fingerprint:
        row.state = "stale"
        note(db, case, "approval_stale", "Case evidence or invoice facts changed.", member.user_id)
        db.commit()
        raise HTTPException(409, "The case changed. Prepare a new proposal for review.")
    if row.kind == "close" and row.state == "approved":
        case.status, case.closed_at = "resolved", now()
        db.execute(update(CollectionCase).where(
            CollectionCase.organization_id == case.organization_id, CollectionCase.invoice_id == case.invoice_id,
            CollectionCase.kind == "dispute", CollectionCase.status == "open",
        ).values(status="resolved", resolved_by=member.user_id, resolved_at=case.closed_at))
        note(db, case, "resolved", "Verified resolution confirmation approved.", member.user_id)
    note(db, case, f"approval_{row.state}", body.explanation, member.user_id)
    db.commit()
    return proposal_view(row)


@router.post("/approvals/{approval_id}/send")
def send_correction(approval_id: UUID, db: Db, member: Editor):
    from app.modules.buyer_access import require_active_buyer
    from app.modules.buyer_mail import BuyerMail

    row = scoped_proposal(db, member.organization_id, approval_id)
    case, invoice = scoped_case(db, member.organization_id, row.case_id, lock=True)
    db.refresh(row)
    if row.kind != "corrective_action" or row.state != "approved" or not row.snapshot.get("buyer_message"):
        raise HTTPException(409, "Approve a corrective message before sending")
    reference = f"portal:recovery:{row.id}"
    prior = db.get(BuyerMail, row.id)
    if prior:
        if prior.organization_id != case.organization_id or prior.message_id != reference:
            raise HTTPException(409, "Message ID is already in use")
        return {"sent_at": prior.sent_at}
    if fingerprint(snapshot(db, case, invoice)) != row.fingerprint:
        raise HTTPException(409, "Case facts changed. Prepare a new corrective message.")
    require_active_buyer(db, case.organization_id, invoice.buyer_id)
    sent_at = now()
    db.add(BuyerMail(id=row.id, organization_id=case.organization_id, invoice_id=invoice.id,
                     buyer_name=row.snapshot["buyer"], recipient=invoice.buyer_id,
                     subject=f"Dispute follow-up for invoice {invoice.number}"[:180], body=row.snapshot["buyer_message"],
                     kind="update", status="sent", message_id=reference, sent_at=sent_at))
    note(db, case, "buyer_message_sent", "Approved corrective message delivered to the Buyer Portal.", member.user_id)
    db.commit()
    return {"sent_at": sent_at}


@router.get("/approvals/{approval_id}/report")
def report(approval_id: UUID, db: Db, member: Workspace, format: Literal["pdf", "index", "package"] = "pdf"):
    row = scoped_proposal(db, member.organization_id, approval_id)
    case, invoice = scoped_case(db, member.organization_id, row.case_id, lock=True)
    db.refresh(row)
    if row.kind != "escalation" or row.state != "approved":
        raise HTTPException(409, "Approve the escalation report before export")
    if fingerprint(snapshot(db, case, invoice)) != row.fingerprint:
        raise HTTPException(409, "The approved report is out of date. Prepare a new proposal.")
    if format == "index":
        return {"case_id": case.id, "approval_id": row.id, "evidence": row.snapshot["evidence"]}
    if format == "package":
        import json
        from zipfile import ZipFile, ZIP_DEFLATED
        output = BytesIO()
        with ZipFile(output, "w", ZIP_DEFLATED) as bundle:
            bundle.writestr("recovery-report.pdf", recovery_pdf(row.snapshot, row))
            bundle.writestr("case-snapshot.json", json.dumps(row.snapshot, indent=2, ensure_ascii=False))
            total = 0
            for item in row.snapshot["evidence"]:
                if not item.get("sha256"):
                    continue
                try:
                    original = db.get(Document, item["id"][9:]) if item["id"].startswith("document:") else None
                    contents = read_document(case.organization_id, item["sha256"], original.contents if original else None)
                except StorageUnavailable as error:
                    raise HTTPException(503, "An evidence file is unavailable; package export was stopped.") from error
                total += len(contents)
                if total > 50 * 1024 * 1024:
                    raise HTTPException(413, "Evidence exceeds 50 MB; download the report and files individually")
                # Archive entries use server IDs rather than user-controlled paths.
                media_type = original.media_type if original else db.get(DisputeEvidence, item["id"]).media_type
                extension = {"application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg",
                             "image/webp": ".webp", "message/rfc822": ".eml"}.get(media_type, ".bin")
                bundle.writestr("evidence/" + item["id"].replace(":", "-") + extension, contents)
        return Response(output.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="recovery-package.zip"'})
    return Response(recovery_pdf(row.snapshot, row), media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="recovery-report.pdf"',
                             "X-Content-Type-Options": "nosniff"})

