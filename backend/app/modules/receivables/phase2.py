import csv
import hashlib
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from io import StringIO
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, StringConstraints, ValidationError, model_validator
from sqlalchemy import case, exists, func, select, update
from sqlalchemy.exc import IntegrityError

from app.modules.ap import prepare_saved_invoice
from app.modules.ap_models import Workflow
from app.modules.automation.application import enqueue
from app.modules.automation.models import Delivery, Event, Job
from app.modules.collections_models import CollectionCase
from app.modules.identity.models import Organization, User
from app.modules.identity.router import Db, Name, Workspace
from app.modules.receivables.buyer_resolution import resolve_buyer
from app.modules.receivables.document_text import FORMATS, PDF
from app.modules.receivables.extraction import HANDLER, check_groq, extract_document, groq_configured
from app.modules.receivables.invoice_models import (
    Allocation, AllocationReversal, Document, Invoice, InvoiceItem, Payment, RecoveryCase,
)
from app.modules.receivables.models import Buyer
from app.modules.receivables.object_storage import StorageUnavailable, read_document, store_document
from app.modules.receivables.router import Editor, get_buyer
from app.modules.recovery_service import on_payment as update_dispute_for_payment
from app.db import Session, now

router = APIRouter()
Money = Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]
Currency = Literal["INR", "USD", "EUR", "CAD", "GBP"]
Offset = Annotated[int, Query(ge=0)]


class LineInput(BaseModel):
    description: Annotated[str, Field(min_length=1, max_length=240)]
    amount: Money


class InvoiceInput(BaseModel):
    buyer_id: UUID | None = None
    buyer_name: Name | None = None
    number: Name
    issue_date: date
    due_date: date | None = None
    total: Money
    currency: Currency = "INR"
    inr_rate: Annotated[Decimal, Field(gt=0, le=10000, max_digits=14, decimal_places=8)] | None = None
    rate_date: date | None = None
    rate_source: Name | None = None
    po_reference: Name | None = None
    po_total: Money | None = None
    items: list[LineInput] = Field(default_factory=list, max_length=100)
    document_id: UUID | None = None

    @model_validator(mode="after")
    def validate_invoice(self):
        if (self.buyer_id is None) == (self.buyer_name is None):
            raise ValueError("Choose an existing buyer or enter a new buyer name")
        rate_fields = (self.inr_rate, self.rate_date, self.rate_source)
        if self.currency != "INR" and not all(rate_fields):
            raise ValueError("Foreign currency requires an INR rate, rate date and source")
        if self.currency == "INR" and any(rate_fields):
            raise ValueError("INR invoices do not need an exchange rate")
        if self.due_date and self.due_date < self.issue_date:
            raise ValueError("Due date precedes issue date")
        if self.items and sum(row.amount for row in self.items) != self.total:
            raise ValueError("Line amounts must add up to the invoice total")
        if self.po_total is not None and not self.po_reference:
            raise ValueError("Enter a purchase order reference when supplying its total")
        return self


class PaymentInput(BaseModel):
    buyer_id: UUID
    reference: Name
    invoice_number: Name | None = None
    received_date: date
    amount: Money
    currency: Currency = "INR"


class AllocationInput(BaseModel):
    invoice_id: UUID
    amount: Money
    request_id: UUID


class AllocationReversalInput(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    request_id: UUID


class ImportResult(BaseModel):
    accepted: int
    errors: list[str]
    rows: list[dict]


def minor(value):
    return int(value * 100)


def money(value):
    return f"{Decimal(value) / 100:.2f}"


def inr_minor(invoice, amount_minor):
    if invoice.currency == "INR":
        return amount_minor
    return int((Decimal(amount_minor) * Decimal(invoice.inr_rate)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def scope(model, org):
    return select(model).where(model.organization_id == org)


def record(db, model, org, identifier):
    row = db.scalar(scope(model, org).where(model.id == str(identifier)))
    if row is None:
        raise HTTPException(404, "Record not found")
    return row


def commit(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Duplicate or conflicting record") from None


def today(db, org):
    return datetime.now(ZoneInfo(db.get(Organization, org).timezone)).date()


def monitor_overdue(organization_id=None):
    if organization_id:
        organizations = [organization_id]
    else:
        with Session() as db:
            organizations = list(db.scalars(select(Organization.id)))
    for org in organizations:
        with Session.begin() as db:
            predicate = (
                Invoice.organization_id == org, Invoice.due_date < today(db, org),
                Invoice.paid_minor < Invoice.total_minor,
                ~exists(select(RecoveryCase.id).where(RecoveryCase.organization_id == org,
                                                     RecoveryCase.invoice_id == Invoice.id)),
            )
            ids = list(db.scalars(select(Invoice.id).where(*predicate).order_by(Invoice.id).limit(100)))
            for invoice_id in ids:
                claimed = db.execute(update(Invoice).where(Invoice.id == invoice_id, *predicate)
                                     .values(paid_minor=Invoice.paid_minor)).rowcount
                if not claimed:
                    continue
                if not db.scalar(scope(RecoveryCase, org).where(RecoveryCase.invoice_id == invoice_id)):
                    db.add(RecoveryCase(organization_id=org, invoice_id=invoice_id, status="open"))


def invoice_view(row, day):
    outstanding = row.total_minor - row.paid_minor
    days = (day - row.due_date).days if row.due_date else None
    status = "paid" if not outstanding else "overdue" if days is not None and days > 0 else (
        "unknown_due_date" if days is None else "open"
    )
    return {
        "id": row.id, "buyer_id": row.buyer_id, "number": row.number, "issue_date": row.issue_date,
        "due_date": row.due_date, "total": money(row.total_minor), "paid": money(row.paid_minor),
        "outstanding": money(outstanding), "status": status, "days_overdue": max(days or 0, 0),
        "currency": row.currency, "po_reference": row.po_reference,
        "total_inr": money(inr_minor(row, row.total_minor)),
        "outstanding_inr": money(inr_minor(row, outstanding)),
        "inr_rate": row.inr_rate, "rate_date": row.rate_date, "rate_source": row.rate_source,
        "po_total": money(row.po_total_minor) if row.po_total_minor is not None else None,
        "po_total_matches": row.po_total_minor == row.total_minor if row.po_total_minor is not None else None,
        "priority": "high" if status == "overdue" and days >= 30 else "normal",
    }


@router.get("/buyer-financials")
def buyer_financials(db: Db, member: Workspace, buyer_ids: Annotated[list[UUID], Query(min_length=1, max_length=50)]):
    ids = [str(key) for key in buyer_ids]
    totals = {key: [0, 0, 0] for key in ids}
    for row in db.scalars(scope(Invoice, member.organization_id).where(Invoice.buyer_id.in_(ids))
                          .execution_options(yield_per=250)):
        values = totals[row.buyer_id]
        values[0] += 1
        values[1] += inr_minor(row, row.total_minor)
        values[2] += inr_minor(row, row.total_minor - row.paid_minor)
    return {key: {"bill_count": count, "billed_inr": money(billed), "received_inr": money(billed - outstanding),
                  "outstanding_inr": money(outstanding)}
            for key, (count, billed, outstanding) in totals.items()}


@router.get("/buyers/{buyer_id}/receipts")
def buyer_receipts(buyer_id: UUID, db: Db, member: Workspace, offset: Offset = 0):
    get_buyer(db, member, buyer_id)
    query = scope(Payment, member.organization_id).where(Payment.buyer_id == str(buyer_id))
    rows = db.scalars(query.order_by(Payment.received_date.desc(), Payment.id).offset(offset).limit(51)).all()
    totals = db.execute(query.with_only_columns(Payment.currency, func.sum(Payment.amount_minor))
                        .group_by(Payment.currency).order_by(Payment.currency)).all()
    linked = {}
    if rows:
        allocations = db.execute(select(Allocation.payment_id, Invoice.number, Allocation.amount_minor)
                                 .join(Invoice, (Invoice.id == Allocation.invoice_id) &
                                       (Invoice.organization_id == Allocation.organization_id))
                                 .where(Allocation.organization_id == member.organization_id,
                                        Allocation.is_active(),
                                        Allocation.payment_id.in_([row.id for row in rows[:50]]))
                                 .order_by(Invoice.number)).all()
        for payment_id, number, amount in allocations:
            linked.setdefault(payment_id, []).append({"number": number, "amount": money(amount)})
    return {"items": [{"id": row.id, "reference": row.reference, "invoice_number": row.invoice_number,
                       "received_date": row.received_date, "currency": row.currency, "amount": money(row.amount_minor),
                       "allocations": linked.get(row.id, []),
                       "unallocated": money(row.amount_minor - row.allocated_minor)} for row in rows[:50]],
            "has_more": len(rows) > 50, "totals": {currency: money(amount) for currency, amount in totals}}


def add_invoice(db, member, body):
    if body.buyer_id is not None:
        buyer = get_buyer(db, member, body.buyer_id)
    else:
        buyer = resolve_buyer(db, member.organization_id, body.buyer_name)
        if buyer is None:
            raise HTTPException(409, "Select the buyer from the directory because this name matches multiple records")
    fiscal_year = body.issue_date.year - (body.issue_date.month < 4)
    row = Invoice(
        organization_id=member.organization_id, buyer_id=buyer.id, number=body.number.upper(),
        fiscal_year=fiscal_year, issue_date=body.issue_date, due_date=body.due_date,
        total_minor=minor(body.total), po_reference=body.po_reference, currency=body.currency,
        inr_rate=format(body.inr_rate, "f") if body.inr_rate is not None else None,
        rate_date=body.rate_date, rate_source=body.rate_source,
        po_total_minor=minor(body.po_total) if body.po_total is not None else None,
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Invoice number already exists for this buyer and financial year") from None
    db.add_all(InvoiceItem(invoice_id=row.id, description=item.description, amount_minor=minor(item.amount))
               for item in body.items)
    if body.document_id:
        linked = db.execute(update(Document).where(
            Document.organization_id == member.organization_id, Document.id == str(body.document_id),
            Document.status == "needs_review", Document.invoice_id.is_(None),
        ).values(invoice_id=row.id, status="reviewed")).rowcount
        if not linked:
            raise HTTPException(409, "Select an available document that is ready for review")
    if body.due_date and body.due_date < today(db, member.organization_id):
        db.add(RecoveryCase(organization_id=member.organization_id, invoice_id=row.id, status="open"))
    return row


@router.post("/invoices", status_code=201)
def create_invoice(body: InvoiceInput, db: Db, member: Editor, prepare_ap: bool = False):
    row = add_invoice(db, member, body)
    workflow = prepare_saved_invoice(db, row, member.user_id) if prepare_ap else None
    commit(db)
    return {**invoice_view(row, today(db, member.organization_id)),
            "ap_workflow": {"id": workflow.id, "status": workflow.status} if workflow else None}


@router.get("/invoices")
def list_invoices(db: Db, member: Workspace, offset: Offset = 0, buyer_id: UUID | None = None,
                  status: Literal["paid", "open", "due", "overdue", "unknown_due_date"] | None = None):
    org = member.organization_id
    day = today(db, org)
    query = scope(Invoice, org)
    if buyer_id:
        query = query.where(Invoice.buyer_id == str(buyer_id))
    if status == "paid":
        query = query.where(Invoice.paid_minor == Invoice.total_minor)
    elif status:
        conditions = {"unknown_due_date": Invoice.due_date.is_(None), "open": Invoice.due_date >= day,
                      "due": Invoice.due_date <= day, "overdue": Invoice.due_date < day}
        query = query.where(Invoice.paid_minor < Invoice.total_minor, conditions[status])
    rows = db.scalars(query.order_by(Invoice.issue_date.desc(), Invoice.id).offset(offset).limit(51)).all()
    names = dict(db.execute(select(Buyer.id, Buyer.name).where(
        Buyer.organization_id == org, Buyer.id.in_({row.buyer_id for row in rows[:50]}),
    )).all())
    workflows = invoice_workflows(db, org, [row.id for row in rows[:50]])
    return {"items": [{**invoice_view(row, day), "buyer_name": names[row.buyer_id],
                       "ap_workflow": workflows.get(row.id)} for row in rows[:50]],
            "has_more": len(rows) > 50, "as_of": day}


def invoice_workflows(db, org, invoice_ids):
    if not invoice_ids:
        return {}
    rows = db.execute(select(Workflow.invoice_id, Workflow.id, Workflow.status).where(
        Workflow.organization_id == org, Workflow.invoice_id.in_(invoice_ids),
    ))
    return {invoice_id: {"id": workflow_id, "status": status} for invoice_id, workflow_id, status in rows}


@router.get("/invoices/{invoice_id}")
def invoice_detail(invoice_id: UUID, db: Db, member: Workspace):
    org = member.organization_id
    row = record(db, Invoice, org, invoice_id)
    items = db.scalars(select(InvoiceItem).where(InvoiceItem.invoice_id == row.id)).all()
    documents = db.scalars(scope(Document, org).where(Document.invoice_id == row.id)).all()
    allocations = db.scalars(scope(Allocation, org).where(Allocation.invoice_id == row.id, Allocation.is_active())).all()
    return {**invoice_view(row, today(db, org)), "documents": [doc.id for doc in documents],
            "ap_workflow": invoice_workflows(db, org, [row.id]).get(row.id),
            "items": [{"description": item.description, "amount": money(item.amount_minor)} for item in items],
            "allocations": [{"payment_id": item.payment_id, "amount": money(item.amount_minor)}
                            for item in allocations]}


async def read_upload(request: Request, content_type: str, maximum: int):
    if request.headers.get("content-type", "").split(";")[0] != content_type:
        raise HTTPException(415, f"Expected {content_type}")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > maximum:
            raise HTTPException(413, "File exceeds the upload limit")
        data.extend(chunk)
    return bytes(data)


async def invoice_file(request: Request):
    media_type = request.headers.get("content-type", "").split(";")[0]
    if media_type not in (PDF, *FORMATS):
        raise HTTPException(415, "Use PDF, JPEG, PNG or WebP")
    return media_type, await read_upload(request, media_type, 5 * 1024 * 1024)


def document_view(doc):
    return {"id": doc.id, "job_id": doc.job_id, "status": doc.status, "invoice_id": doc.invoice_id,
            "sha256": doc.sha256, "extraction": doc.extraction, "media_type": doc.media_type,
            "vision_consent": doc.vision_consent}


def document_with_job(doc, job, delivery):
    return {**document_view(doc), "job": {
        "queued_at": job.created_at, "finished_at": job.completed_at, "attempts": delivery.attempts if delivery else 0,
        "retry_at": (doc.extraction or {}).get("analysis_error", {}).get("retry_at"),
    }}


def document_queue(org):
    return (select(Document, Job, Delivery)
            .join(Job, (Job.id == Document.job_id) & (Job.organization_id == Document.organization_id))
            .outerjoin(Event, Event.job_id == Job.id)
            .outerjoin(Delivery, Delivery.event_id == Event.id)
            .where(Document.organization_id == org))


@router.get("/invoice-extraction/config")
def extraction_config(member: Workspace):
    return {"vision_configured": groq_configured()}


@router.post("/invoice-extraction/check")
def extraction_check(member: Editor):
    return check_groq()


@router.post("/purchase-order-extraction")
def purchase_order_extraction(member: Editor, file: Annotated[tuple[str, bytes], Depends(invoice_file)]):
    media_type, contents = file
    return extract_document(contents, media_type, True, purchase_order=True)


def queue_analysis(db, member, doc):
    if not groq_configured():
        raise HTTPException(503, "Set GROQ_API_KEY on the backend and worker to analyze documents")
    if doc.status not in {"queued", "needs_review"} or doc.invoice_id is not None:
        raise HTTPException(409, "Only unlinked drafts can be analyzed")
    if doc.status == "queued" and doc.vision_consent:
        return document_view(doc)
    job = enqueue(db, member.organization_id, member.user_id, handler=HANDLER, commit=False)
    changed = db.execute(update(Document).where(
        Document.id == doc.id, Document.organization_id == member.organization_id,
        Document.job_id == doc.job_id, Document.status == doc.status, Document.invoice_id.is_(None),
    ).values(job_id=job.id, vision_consent=True, status="queued")).rowcount
    if not changed:
        db.rollback()
        raise HTTPException(409, "Document review changed. Reload and try again.")
    commit(db)
    return document_view(doc)


def validate_document_type(media_type, contents):
    if media_type == PDF and not contents.startswith(b"%PDF-"):
        raise HTTPException(422, "Invalid PDF header")
    signatures = {"image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG\r\n\x1a\n", "image/webp": b"RIFF"}
    if media_type in signatures and (not contents.startswith(signatures[media_type])
                                    or media_type == "image/webp" and contents[8:12] != b"WEBP"):
        raise HTTPException(422, "File does not match its image type")


@router.post("/invoice-documents", status_code=202)
def upload_document(db: Db, member: Editor, file: Annotated[tuple[str, bytes], Depends(invoice_file)],
                    use_vision: bool = False):
    media_type, contents = file
    validate_document_type(media_type, contents)
    if use_vision and not groq_configured():
        raise HTTPException(503, "Vision extraction is not configured")
    checksum = hashlib.sha256(contents).hexdigest()
    existing = db.scalar(scope(Document, member.organization_id).where(Document.sha256 == checksum))
    if existing:
        if use_vision and not existing.vision_consent and existing.status == "needs_review":
            return queue_analysis(db, member, existing)
        return document_view(existing)
    try:
        store_document(member.organization_id, checksum, contents)
    except StorageUnavailable as error:
        raise HTTPException(503, str(error)) from error
    job = enqueue(db, member.organization_id, member.user_id, handler=HANDLER, commit=False)
    doc = Document(organization_id=member.organization_id, job_id=job.id, contents=b"", sha256=checksum,
                   media_type=media_type, vision_consent=use_vision)
    db.add(doc)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(scope(Document, member.organization_id).where(Document.sha256 == checksum))
        if existing:
            return document_view(existing)
        raise
    return document_view(doc)


@router.get("/invoice-documents")
def list_documents(db: Db, member: Workspace, offset: Offset = 0,
                   queue: Literal["queued", "needs_review", "attention"] | None = None):
    org = member.organization_id
    failed = Document.extraction["analysis_error"]["code"].as_string().is_not(None)
    query = document_queue(org).where(Document.invoice_id.is_(None))
    if queue == "attention":
        query = query.where((Document.status == "rejected") | ((Document.status == "needs_review") & failed))
    elif queue == "needs_review":
        query = query.where(Document.status == queue, ~failed)
    elif queue == "queued":
        query = query.where(Document.status == queue)
    rows = db.execute(query.order_by(Job.created_at.desc(), Document.id).offset(offset).limit(51)).all()
    grouped = db.execute(select(Document.status, failed.label("analysis_failed"), func.count()).where(
        Document.organization_id == org, Document.invoice_id.is_(None),
    ).group_by(Document.status, failed)).all()
    counts = {"queued": 0, "needs_review": 0, "attention": 0}
    for status, analysis_failed, total in grouped:
        bucket = "attention" if status == "rejected" or (status == "needs_review" and analysis_failed) else status
        if bucket in counts:
            counts[bucket] += total
    return {"items": [document_with_job(*row) for row in rows[:50]], "has_more": len(rows) > 50, "counts": counts}


@router.get("/invoice-documents/{document_id}")
def document_status(document_id: UUID, db: Db, member: Workspace):
    row = db.execute(document_queue(member.organization_id).where(Document.id == str(document_id))).one_or_none()
    if row is None:
        raise HTTPException(404, "Record not found")
    return document_with_job(*row)


@router.post("/invoice-documents/{document_id}/analyze", status_code=202)
def analyze_document(document_id: UUID, db: Db, member: Editor):
    return queue_analysis(db, member, record(db, Document, member.organization_id, document_id))


@router.post("/invoice-documents/{document_id}/review")
def review_document(document_id: UUID, db: Db, member: Editor):
    doc = record(db, Document, member.organization_id, document_id)
    if doc.status == "queued" and not doc.vision_consent:
        extraction = extract_document(download_contents(doc), doc.media_type, False)
        db.execute(update(Document).where(
            Document.id == doc.id, Document.organization_id == member.organization_id,
            Document.job_id == doc.job_id, Document.status == "queued", Document.vision_consent.is_(False),
        ).values(extraction=extraction, status="rejected" if extraction.get("rejected") else "needs_review"))
        commit(db)
        db.refresh(doc)
    return document_view(doc)


@router.get("/invoice-documents/{document_id}/download")
def download_document(document_id: UUID, db: Db, member: Workspace):
    doc = record(db, Document, member.organization_id, document_id)
    extension = {PDF: "pdf", "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}[doc.media_type]
    return Response(download_contents(doc), media_type=doc.media_type, headers={
        "Content-Disposition": f'attachment; filename="invoice.{extension}"', "X-Content-Type-Options": "nosniff",
    })


def download_contents(doc):
    try:
        return read_document(doc.organization_id, doc.sha256, doc.contents)
    except StorageUnavailable as error:
        raise HTTPException(503, str(error)) from error


async def csv_body(request: Request):
    return await read_upload(request, "text/csv", 1024 * 1024)


@router.post("/imports/{kind}", response_model=ImportResult)
def import_csv(kind: Literal["invoices", "payments"], db: Db, member: Editor,
               contents: Annotated[bytes, Depends(csv_body)], confirm: bool = False):
    org = member.organization_id
    schema = InvoiceInput if kind == "invoices" else PaymentInput
    required = {key for key, field in schema.model_fields.items() if field.is_required()} | {"buyer_id"}
    allowed = set(schema.model_fields) - {"items", "document_id", "buyer_name"}
    errors, rows, seen = [], [], set()
    try:
        reader = csv.DictReader(StringIO(contents.decode("utf-8-sig"), newline=""), strict=True)
        headers = reader.fieldnames or []
        if not required <= set(headers) <= allowed or len(headers) != len(set(headers)):
            raise HTTPException(422, "Invalid CSV headers. Required: " + ", ".join(sorted(required)))
        buyer_ids = set(db.scalars(scope(Buyer, org).with_only_columns(Buyer.id)))
        for index, raw in enumerate(reader, start=2):
            if index > 501:
                raise HTTPException(422, "CSV is limited to 500 rows")
            try:
                if None in raw or None in raw.values():
                    raise ValueError("Incorrect number of columns")
                body = schema.model_validate({k: v.strip() for k, v in raw.items() if v.strip()})
                if str(body.buyer_id) not in buyer_ids:
                    raise ValueError("Buyer is not in this workspace")
                if kind == "invoices":
                    year = body.issue_date.year - (body.issue_date.month < 4)
                    key = (str(body.buyer_id), year, body.number.upper())
                    duplicate = scope(Invoice, org).where(
                        Invoice.buyer_id == key[0], Invoice.fiscal_year == year, Invoice.number == key[2],
                    )
                else:
                    key = body.reference.upper()
                    duplicate = scope(Payment, org).where(Payment.reference == key)
                if key in seen or db.scalar(duplicate):
                    raise ValueError("Duplicate record")
                seen.add(key)
                rows.append(body)
            except ValidationError as error:
                errors.append(f"Row {index}: " + ", ".join(str(item["loc"][0]) for item in error.errors()) + " invalid")
            except ValueError as error:
                errors.append(f"Row {index}: {error}")
    except (UnicodeDecodeError, csv.Error) as error:
        raise HTTPException(422, "Invalid UTF-8 CSV") from error
    if not rows and not errors:
        errors.append("CSV has no data rows")
    if confirm and not errors:
        for row in rows:
            if kind == "invoices":
                add_invoice(db, member, row)
            else:
                db.add(Payment(organization_id=org, buyer_id=str(row.buyer_id), reference=row.reference.upper(),
                               invoice_number=row.invoice_number.upper() if row.invoice_number else None,
                               received_date=row.received_date, amount_minor=minor(row.amount), currency=row.currency))
        commit(db)
    return {"accepted": len(rows), "errors": errors, "rows": [row.model_dump(mode="json") for row in rows]}


@router.get("/payments")
def payments(db: Db, member: Workspace, offset: Offset = 0):
    org = member.organization_id
    query = scope(Payment, org)
    rows = db.scalars(query.order_by(
        Payment.received_date.desc(), Payment.id,
    ).offset(offset).limit(51)).all()
    totals = db.execute(query.with_only_columns(Payment.currency, func.sum(Payment.amount_minor),
                                               func.sum(Payment.allocated_minor))
                        .group_by(Payment.currency).order_by(Payment.currency)).all()
    allocations = {}
    ids = [row.id for row in rows[:50]]
    if ids:
        history = db.execute(select(Allocation, Invoice, AllocationReversal, User.name)
                             .join(Invoice, (Invoice.id == Allocation.invoice_id) &
                                   (Invoice.organization_id == Allocation.organization_id))
                             .outerjoin(AllocationReversal, (AllocationReversal.allocation_id == Allocation.id) &
                                        (AllocationReversal.organization_id == Allocation.organization_id))
                             .outerjoin(User, User.id == AllocationReversal.reversed_by)
                             .where(Allocation.organization_id == org, Allocation.payment_id.in_(ids))
                             .order_by(Allocation.created_at.desc().nulls_last(), Allocation.id)).all()
        for allocation, invoice, reversal, reversed_by_name in history:
            allocations.setdefault(allocation.payment_id, []).append({
                "id": allocation.id, "number": invoice.number, "issue_date": invoice.issue_date,
                "amount": money(allocation.amount_minor), "allocated_at": allocation.created_at,
                "invoice_total": money(invoice.total_minor), "invoice_paid": money(invoice.paid_minor),
                "invoice_outstanding": money(invoice.total_minor - invoice.paid_minor),
                "reversal": {
                    "id": reversal.id, "amount": money(allocation.amount_minor), "reason": reversal.reason,
                    "reversed_by": reversal.reversed_by, "reversed_by_name": reversed_by_name,
                    "reversed_at": reversal.created_at,
                } if reversal else None,
            })
    return {"items": [{"id": row.id, "buyer_id": row.buyer_id, "reference": row.reference,
                       "invoice_number": row.invoice_number, "amount": money(row.amount_minor),
                       "allocated": money(row.allocated_minor), "allocations": allocations.get(row.id, []),
                       "remaining": money(row.amount_minor - row.allocated_minor), "received_date": row.received_date,
                       "currency": row.currency} for row in rows[:50]], "has_more": len(rows) > 50,
            "totals": [{"currency": currency, "received": money(received), "allocated": money(allocated),
                        "remaining": money(received - allocated)} for currency, received, allocated in totals]}


@router.get("/payments/{payment_id}/candidates")
def candidates(payment_id: UUID, db: Db, member: Workspace):
    org = member.organization_id
    payment = record(db, Payment, org, payment_id)
    remaining = payment.amount_minor - payment.allocated_minor
    if remaining <= 0:
        return []
    rows = db.scalars(scope(Invoice, org).where(
        Invoice.buyer_id == payment.buyer_id, Invoice.currency == payment.currency,
        Invoice.paid_minor < Invoice.total_minor,
    ).order_by(Invoice.issue_date, Invoice.id)).all()
    day = today(db, org)
    def score(row):
        return (row.number != payment.invoice_number, row.total_minor - row.paid_minor != remaining)
    return [{**invoice_view(row, day), "suggested": money(min(remaining, row.total_minor - row.paid_minor)),
             "reference_match": row.number == payment.invoice_number}
            for row in sorted(rows, key=score)]


def lock_payment(db, org, payment_id):
    # Allocation and reversal acquire the payment lock before updating the invoice.
    payment = db.execute(update(Payment).where(
        Payment.id == str(payment_id), Payment.organization_id == org,
    ).values(allocated_minor=Payment.allocated_minor).returning(Payment)
      .execution_options(populate_existing=True)).scalar_one_or_none()
    if payment is None:
        raise HTTPException(404, "Payment not found")
    return payment


@router.post("/payments/{payment_id}/allocations", status_code=201)
def allocate(payment_id: UUID, body: AllocationInput, db: Db, member: Editor):
    org = member.organization_id
    payment = lock_payment(db, org, payment_id)
    allocation = apply_payment(db, payment, str(body.invoice_id), minor(body.amount), member.user_id, str(body.request_id))
    commit(db)
    return {"id": allocation.id}


def apply_payment(db, payment, invoice_id, amount, user_id, request_id, *, acknowledge=False):
    # The caller holds the payment lock. The invoice update then serializes competing allocations.
    org = payment.organization_id
    existing = db.scalar(scope(Allocation, org).where(
        Allocation.payment_id == payment.id, Allocation.request_id == request_id,
    ))
    if existing:
        if existing.amount_minor != amount or existing.invoice_id != invoice_id:
            raise HTTPException(409, "Request ID already used for a different allocation")
        return existing
    if payment.allocated_minor + amount > payment.amount_minor:
        raise HTTPException(409, "Amount exceeds the remaining payment")
    invoice = db.execute(update(Invoice).where(
        Invoice.id == invoice_id, Invoice.organization_id == org, Invoice.buyer_id == payment.buyer_id,
        Invoice.currency == payment.currency, Invoice.paid_minor + amount <= Invoice.total_minor,
    ).values(paid_minor=Invoice.paid_minor + amount).returning(Invoice)
      .execution_options(populate_existing=True)).scalar_one_or_none()
    if invoice is None:
        raise HTTPException(409, "Invoice buyer, currency or available balance does not match")
    payment.allocated_minor += amount
    allocation = Allocation(organization_id=org, invoice_id=invoice.id, payment_id=payment.id,
                            amount_minor=amount, approved_by=user_id, request_id=request_id)
    db.add(allocation)
    update_dispute_for_payment(db, invoice, user_id)
    if invoice.paid_minor == invoice.total_minor:
        db.execute(update(RecoveryCase).where(RecoveryCase.organization_id == org,
                   RecoveryCase.invoice_id == invoice.id).values(status="closed_paid"))
    if acknowledge:
        from app.modules.buyer_mail import BuyerMail
        db.flush()
        buyer = db.get(Buyer, invoice.buyer_id)
        balance = invoice.total_minor - invoice.paid_minor
        remaining = (f"The remaining balance is {invoice.currency} {money(balance)}."
                     if balance else "This invoice is paid in full.")
        db.add(BuyerMail(
            id=allocation.id, organization_id=org, invoice_id=invoice.id, buyer_name=buyer.name, recipient=buyer.id,
            subject=f"Payment received for invoice {invoice.number}",
            body=f"Thank you. We received {invoice.currency} {money(amount)} for invoice {invoice.number}. "
                 f"We’ve updated your balance. {remaining}",
            kind="update", status="sent", message_id=f"portal:{allocation.id}", sent_at=now(),
        ))
    db.flush()
    return allocation


@router.post("/payments/{payment_id}/allocations/{allocation_id}/reversal", status_code=201)
def reverse_allocation(
    payment_id: UUID, allocation_id: UUID, body: AllocationReversalInput, db: Db, member: Editor,
) -> dict[str, str]:
    org = member.organization_id
    payment = lock_payment(db, org, payment_id)
    allocation = db.scalar(scope(Allocation, org).where(
        Allocation.id == str(allocation_id), Allocation.payment_id == payment.id,
    ))
    if allocation is None:
        raise HTTPException(404, "Allocation not found for this payment")
    existing = db.scalar(scope(AllocationReversal, org).where(AllocationReversal.allocation_id == allocation.id))
    if existing:
        if (existing.request_id, existing.reason, existing.reversed_by) == (
            str(body.request_id), body.reason, member.user_id,
        ):
            return {"id": existing.id}
        raise HTTPException(409, "This allocation has already been reversed")

    amount = allocation.amount_minor
    if payment.allocated_minor < amount:
        raise HTTPException(409, "Payment balance conflicts with the allocation")
    invoice = db.execute(update(Invoice).where(
        Invoice.id == allocation.invoice_id, Invoice.organization_id == org, Invoice.buyer_id == payment.buyer_id,
        Invoice.currency == payment.currency, Invoice.paid_minor >= amount,
    ).values(paid_minor=Invoice.paid_minor - amount).returning(Invoice)).scalar_one_or_none()
    if invoice is None:
        raise HTTPException(409, "Invoice balance conflicts with the allocation")

    payment.allocated_minor -= amount
    reversal = AllocationReversal(
        organization_id=org, allocation_id=allocation.id, reversed_by=member.user_id,
        request_id=str(body.request_id), reason=body.reason,
    )
    db.add(reversal)
    update_dispute_for_payment(db, invoice, member.user_id)
    if invoice.due_date and invoice.due_date < today(db, org):
        recovery = db.scalar(scope(RecoveryCase, org).where(RecoveryCase.invoice_id == invoice.id))
        if recovery is None:
            db.add(RecoveryCase(organization_id=org, invoice_id=invoice.id, status="open"))
        elif recovery.status == "closed_paid":
            recovery.status = "open"
    if invoice.paid_minor + amount == invoice.total_minor:
        db.execute(update(CollectionCase).where(
            CollectionCase.organization_id == org, CollectionCase.invoice_id == invoice.id,
            CollectionCase.kind == "reconciliation", CollectionCase.status == "resolved",
            CollectionCase.resolved_by.is_(None),
        ).values(status="open", resolved_at=None))
    if db.scalar(select(CollectionCase.id).where(
        CollectionCase.organization_id == org, CollectionCase.invoice_id == invoice.id,
        CollectionCase.kind == "reconciliation", CollectionCase.status == "open",
    ).limit(1)):
        enqueue(db, org, member.user_id, handler="collections_reconciliation", commit=False)
    commit(db)
    return {"id": reversal.id}


@router.get("/dashboard/ageing")
def ageing(db: Db, member: Workspace):
    org = member.organization_id
    day = today(db, org)
    overdue_periods = ("1_30", "31_60", "61_90", "90_plus")
    buckets = dict.fromkeys(("not_due", "due_today", *overdue_periods, "unknown"), 0)
    buyer_balances = {}
    # Sum INR in the database. Keep foreign invoices separate so conversion
    # still rounds each invoice independently.
    foreign_id = case((Invoice.currency != "INR", Invoice.id))
    columns = (Invoice.buyer_id, Invoice.due_date, Invoice.currency, Invoice.inr_rate)
    balances = (select(*columns, func.sum(Invoice.total_minor - Invoice.paid_minor).label("remaining"))
                .where(Invoice.organization_id == org, Invoice.paid_minor < Invoice.total_minor)
                .group_by(*columns, foreign_id))
    for row in db.execute(balances):
        days = (day - row.due_date).days if row.due_date else None
        if days is None:
            key = "unknown"
        elif days < 0:
            key = "not_due"
        elif days == 0:
            key = "due_today"
        else:
            key = next((period for threshold, period in zip((30, 60, 90), overdue_periods)
                        if days <= threshold), "90_plus")
        balance = inr_minor(row, int(row.remaining))
        buckets[key] += balance
        buyer_balances[row.buyer_id] = buyer_balances.get(row.buyer_id, 0) + balance
    overdue = sum(buckets[key] for key in overdue_periods)
    return {"as_of": day, "currency": "INR", "outstanding": money(sum(buckets.values())),
            "overdue": money(overdue), "due_and_overdue": money(buckets["due_today"] + overdue),
            "buckets": {key: money(value) for key, value in buckets.items()},
            "buyers": {key: money(value) for key, value in buyer_balances.items()}}
