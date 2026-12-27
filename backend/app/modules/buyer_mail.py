from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, StringConstraints
from sqlalchemy import BigInteger, Date, ForeignKey, ForeignKeyConstraint, String, Text, cast, func, literal, select, union_all, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, now
from app.modules.buyer_access import require_active_buyer
from app.modules.identity.router import Db, Workspace
from app.modules.receivables.invoice_models import Document, Invoice
from app.modules.receivables.models import Buyer
from app.modules.receivables.object_storage import StorageUnavailable, read_document
from app.modules.receivables.router import Editor

router = APIRouter(prefix="/buyer-mail")


class BuyerMail(Base):
    __tablename__ = "buyer_mail"
    __table_args__ = (ForeignKeyConstraint(["organization_id", "invoice_id"], ["invoices.organization_id", "invoices.id"]),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    organization_id: Mapped[str] = mapped_column(String(36), index=True)
    invoice_id: Mapped[str] = mapped_column(String(36))
    buyer_name: Mapped[str] = mapped_column(String(120))
    recipient: Mapped[str] = mapped_column(String(254))
    subject: Mapped[str] = mapped_column(String(180))
    body: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    message_id: Mapped[str] = mapped_column(String(254))
    created_at: Mapped[int] = mapped_column(default=now)
    sent_at: Mapped[int | None]


class BuyerReply(Base):
    __tablename__ = "buyer_portal_replies"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    message_id: Mapped[str] = mapped_column(ForeignKey("buyer_mail.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[int] = mapped_column(default=now)


class BuyerUpdate(Base):
    __tablename__ = "buyer_portal_updates"
    __table_args__ = (ForeignKeyConstraint(["organization_id", "buyer_id"], ["buyers.organization_id", "buyers.id"]),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    organization_id: Mapped[str] = mapped_column(String(36), index=True)
    buyer_id: Mapped[str] = mapped_column(String(36), index=True)
    author_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(25))
    body: Mapped[str] = mapped_column(Text)
    requested_date: Mapped[date | None]
    created_at: Mapped[int] = mapped_column(default=now)


def has_attachment_expr():
    from app.modules.collections_models import SandboxDelivery

    attachment = select(Document.id).where(
        Document.organization_id == BuyerMail.organization_id,
        Document.invoice_id == BuyerMail.invoice_id,
        Document.status == "reviewed",
    ).exists()
    delivery = select(SandboxDelivery.id).where(
        SandboxDelivery.task_id == BuyerMail.id,
        SandboxDelivery.organization_id == BuyerMail.organization_id,
    )
    return delivery.where(SandboxDelivery.attachment_type.is_not(None)).exists() | (~delivery.exists() & attachment)


def invoice_details(total_minor, paid_minor, currency, due_date, day):
    from app.modules.receivables.phase2 import money

    outstanding = total_minor - paid_minor
    days = (day - due_date).days if due_date else None
    status = "paid" if not outstanding else "overdue" if days is not None and days > 0 else (
        "unknown_due_date" if days is None else "open"
    )
    return {
        "invoice_currency": currency,
        "invoice_total": money(total_minor),
        "invoice_outstanding": money(outstanding),
        "invoice_due_date": due_date.isoformat() if due_date else None,
        "invoice_status": status,
    }


def _incoming_item(row, day):
    data = {
        "id": row["id"],
        "created_at": row["created_at"],
        "body": row["body"],
        "buyer": row["buyer"],
        "kind": row["kind"],
        "invoice_number": row["invoice_number"],
        "subject": row["subject"],
        "requested_date": row["requested_date"],
        "buyer_id": row["buyer_id"],
        "invoice_id": row["invoice_id"],
        "message_id": row["message_id"],
        "has_document": bool(row["has_document"]),
    }
    if row["invoice_total_minor"] is not None:
        data.update(invoice_details(
            row["invoice_total_minor"], row["invoice_paid_minor"],
            row["invoice_currency"], row["invoice_due_date"], day,
        ))
    else:
        data.update({
            "invoice_currency": None,
            "invoice_total": None,
            "invoice_outstanding": None,
            "invoice_due_date": None,
            "invoice_status": None,
        })
    return data


@router.get("/incoming")
def incoming(db: Db, member: Workspace, offset: Annotated[int, Query(ge=0)] = 0):
    from app.modules.receivables.phase2 import today

    org = member.organization_id
    attached = has_attachment_expr()
    replies = (select(
        BuyerReply.id, BuyerReply.created_at, BuyerReply.body, BuyerMail.buyer_name.label("buyer"),
        literal("reply").label("kind"), Invoice.number.label("invoice_number"),
        BuyerMail.subject, cast(literal(None), Date).label("requested_date"),
        BuyerMail.recipient.label("buyer_id"), BuyerMail.invoice_id.label("invoice_id"),
        BuyerMail.id.label("message_id"), attached.label("has_document"),
        Invoice.currency.label("invoice_currency"), Invoice.total_minor.label("invoice_total_minor"),
        Invoice.paid_minor.label("invoice_paid_minor"), Invoice.due_date.label("invoice_due_date"),
    ).join(BuyerMail, BuyerMail.id == BuyerReply.message_id)
        .join(Invoice, Invoice.id == BuyerMail.invoice_id)
        .where(BuyerMail.organization_id == org, BuyerMail.message_id.startswith("portal:")))
    updates = (select(
        BuyerUpdate.id, BuyerUpdate.created_at, BuyerUpdate.body, Buyer.name, BuyerUpdate.kind,
        cast(literal(None), String), cast(literal(None), String), BuyerUpdate.requested_date,
        BuyerUpdate.buyer_id, cast(literal(None), String), cast(literal(None), String), literal(False),
        cast(literal(None), String), cast(literal(None), BigInteger),
        cast(literal(None), BigInteger), cast(literal(None), Date),
    ).join(Buyer, Buyer.id == BuyerUpdate.buyer_id).where(BuyerUpdate.organization_id == org))
    feed = union_all(replies, updates).subquery()
    rows = db.execute(select(feed).order_by(feed.c.created_at.desc(), feed.c.id.desc()).offset(offset).limit(26)).mappings().all()
    day = today(db, org)
    return {"items": [_incoming_item(row, day) for row in rows[:25]], "has_more": len(rows) > 25}


def replies_by_message(db, message_ids):
    result = {}
    if message_ids:
        rows = db.scalars(select(BuyerReply).where(BuyerReply.message_id.in_(message_ids))
                          .order_by(BuyerReply.created_at, BuyerReply.id))
        for row in rows:
            result.setdefault(row.message_id, []).append(
                {"id": row.id, "body": row.body, "created_at": row.created_at})
    return result


class SendRequest(BaseModel):
    request_id: UUID
    invoice_id: UUID
    kind: Literal["invoice", "reminder", "follow_up", "update"]
    subject: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180, pattern=r"^[^\r\n]+$")]
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=6000)]
    recipient: UUID


def view(row, number):
    return {"id": row.id, "invoice_id": row.invoice_id, "number": number, "buyer_name": row.buyer_name,
            "recipient": row.recipient, "subject": row.subject, "body": row.body, "kind": row.kind,
            "status": row.status, "created_at": row.created_at, "sent_at": row.sent_at}


@router.get("")
def history(db: Db, member: Workspace, offset: Annotated[int, Query(ge=0)] = 0):
    from app.modules.receivables.phase2 import today

    org = member.organization_id
    scope = (BuyerMail.organization_id == org) & BuyerMail.message_id.startswith("portal:")
    attached = has_attachment_expr()
    rows = db.execute(select(BuyerMail, Invoice, attached).join(Invoice, Invoice.id == BuyerMail.invoice_id)
                      .where(scope).order_by(BuyerMail.created_at.desc(), BuyerMail.id).offset(offset).limit(26)).all()
    count = db.scalar(select(func.count()).select_from(BuyerMail).where(scope, BuyerMail.status == "sent"))
    companies = db.execute(select(BuyerMail.buyer_name, BuyerMail.recipient, func.count())
                           .where(scope, BuyerMail.status == "sent")
                           .group_by(BuyerMail.buyer_name, BuyerMail.recipient).order_by(BuyerMail.buyer_name)).all()
    replies = replies_by_message(db, [mail.id for mail, _, _ in rows[:25]])
    day = today(db, org)
    return {"sent": count, "companies": [
        {"name": name, "buyer_id": recipient, "sent": total} for name, recipient, total in companies
    ], "items": [{
        **view(mail, invoice.number),
        "has_document": bool(has_doc),
        **invoice_details(invoice.total_minor, invoice.paid_minor, invoice.currency, invoice.due_date, day),
        "replies": replies.get(mail.id, []),
    } for mail, invoice, has_doc in rows[:25]],
        "has_more": len(rows) > 25}


@router.post("/send")
def send(body: SendRequest, db: Db, member: Editor):
    org = member.organization_id
    prior = db.get(BuyerMail, str(body.request_id))
    if prior:
        if (prior.organization_id != org or prior.invoice_id != str(body.invoice_id)
                or not prior.message_id.startswith("portal:")):
            raise HTTPException(409, "Request ID is already in use")
        return {"status": prior.status}
    row = db.execute(select(Invoice, Buyer).join(Buyer, (Buyer.id == Invoice.buyer_id) &
                     (Buyer.organization_id == Invoice.organization_id))
                     .where(Invoice.organization_id == org, Invoice.id == str(body.invoice_id))).one_or_none()
    if row is None:
        raise HTTPException(404, "Invoice not found")
    invoice, buyer = row
    if str(body.recipient) != buyer.id:
        raise HTTPException(409, "The invoice buyer changed. Select the invoice again.")
    require_active_buyer(db, org, buyer.id)
    if body.kind in ("invoice", "reminder", "follow_up") and invoice.paid_minor >= invoice.total_minor:
        raise HTTPException(409, "This invoice has no outstanding balance.")
    from app.modules.collections_service import lock_invoice
    from app.modules.due_extensions import apply_due_extension, approved_date

    invoice = lock_invoice(db, org, invoice.id)
    if not invoice or invoice.buyer_id != buyer.id:
        raise HTTPException(409, "The invoice buyer changed. Select the invoice again.")
    due = approved_date(body.body, invoice.due_date) if body.kind in {"update", "follow_up"} else None
    kind = apply_due_extension(db, invoice, due) if due else None
    entry = BuyerMail(id=str(body.request_id), organization_id=org, invoice_id=invoice.id, buyer_name=buyer.name,
                      recipient=buyer.id, subject=body.subject, body=body.body, kind=kind or body.kind,
                      status="sent", message_id=f"portal:{body.request_id}", sent_at=now())
    db.add(entry)
    if kind:
        from app.modules.collections_models import CollectionTask, Communication
        latest = db.scalar(select(CollectionTask.id).join(Communication).where(
            CollectionTask.organization_id == org, CollectionTask.invoice_id == invoice.id,
            CollectionTask.status == "draft", CollectionTask.delivery_mode == "portal",
            Communication.sender == buyer.id, Communication.intents[0].as_string() == "extension",
        ).order_by(Communication.received_at.desc(), CollectionTask.id.desc()).limit(1))
        if latest:
            db.execute(update(CollectionTask).where(CollectionTask.id == latest, CollectionTask.status == "draft")
                       .values(status="discarded", reason="Extension handled in Messages."))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        prior = db.get(BuyerMail, str(body.request_id))
        if (prior and prior.organization_id == org and prior.invoice_id == invoice.id
                and prior.message_id.startswith("portal:")):
            return {"status": prior.status}
        raise HTTPException(409, "This send request is already recorded") from None
    return {"status": entry.status}


@router.get("/{message_id}/document")
def inbox_document(message_id: UUID, db: Db, member: Workspace):
    return scoped_document(message_id, db, member.organization_id)


def scoped_document(message_id, db, organization_id, recipient=None):
    message = db.scalar(select(BuyerMail).where(
        BuyerMail.id == str(message_id), BuyerMail.organization_id == organization_id,
        BuyerMail.message_id.startswith("portal:"),
    ))
    if not message or (recipient is not None and message.recipient != recipient):
        raise HTTPException(404, "Portal message not found")
    from app.modules.collections_models import SandboxDelivery
    receipt = db.scalar(select(SandboxDelivery).where(SandboxDelivery.task_id == message.id,
                        SandboxDelivery.organization_id == organization_id,
                        SandboxDelivery.buyer_id == message.recipient))
    if receipt is not None:
        if receipt.attachment is None:
            raise HTTPException(404, "This message has no attachment")
        return Response(receipt.attachment, media_type=receipt.attachment_type,
                        headers={"Content-Disposition": "attachment", "X-Content-Type-Options": "nosniff"})
    source = db.scalar(select(Document).where(
        Document.organization_id == organization_id, Document.invoice_id == message.invoice_id,
        Document.status == "reviewed",
    ).order_by(Document.id).limit(1))
    if not source:
        raise HTTPException(404, "This invoice has no linked original")
    try:
        contents = read_document(source.organization_id, source.sha256, source.contents)
    except StorageUnavailable as error:
        raise HTTPException(503, str(error)) from error
    return Response(contents, media_type=source.media_type, headers={
        "Content-Disposition": "attachment", "X-Content-Type-Options": "nosniff",
    })
