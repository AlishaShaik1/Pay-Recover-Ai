import secrets
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError

from app.db import bind_workspace, now
from app.modules.ap_models import Submission, Workflow
from app.modules.buyer_access import BuyerAccess
from app.modules.buyer_mail import BuyerMail, BuyerReply, BuyerUpdate, has_attachment_expr, replies_by_message, scoped_document, view
from app.modules.identity.models import Membership, Organization, User
from app.modules.identity.phone import PhoneUpdate
from app.modules.identity.router import (
    Credentials, Db, Workspace, check_origin, digest, fill_missing_phone, identity, passwords, start_session,
)
from app.modules.receivables.invoice_models import Invoice
from app.modules.receivables.models import Buyer
from app.modules.receivables.router import get_buyer

router = APIRouter(prefix="/buyer-portal")
SignedIn = Annotated[User, Depends(identity)]


def managed_buyer(db, member, buyer_id):
    if member.role not in {"owner", "admin"}:
        raise HTTPException(403, "Only workspace administrators can manage buyer portal access")
    return get_buyer(db, member, buyer_id)


@router.get("/access/{buyer_id}")
def access_status(buyer_id: UUID, db: Db, member: Workspace):
    buyer = managed_buyer(db, member, buyer_id)
    access = db.get(BuyerAccess, buyer.id)
    status = ("active" if access.user_id else "invited" if access.expires_at > now() else "expired") if access else "none"
    return {"status": status, "email": access.email if access else buyer.email}


@router.post("/access/{buyer_id}")
def invite(buyer_id: UUID, db: Db, member: Workspace):
    buyer = managed_buyer(db, member, buyer_id)
    db.execute(update(Buyer).where(Buyer.id == buyer.id).values(name=Buyer.name))
    db.refresh(buyer)
    if not buyer.email:
        raise HTTPException(422, "Set the buyer’s sign-in email in Buyers first")
    access = db.get(BuyerAccess, buyer.id)
    if access and access.user_id:
        raise HTTPException(409, "This buyer already has access")
    token = secrets.token_urlsafe(32)
    if access is None:
        access = BuyerAccess(buyer_id=buyer.id, organization_id=buyer.organization_id,
                             email=buyer.email.lower(), token_hash=digest(token), expires_at=now() + 86400)
        db.add(access)
    else:
        changed = db.execute(update(BuyerAccess).where(
            BuyerAccess.buyer_id == buyer.id, BuyerAccess.user_id.is_(None),
        ).values(email=buyer.email.lower(), token_hash=digest(token), expires_at=now() + 86400)).rowcount
        if not changed:
            raise HTTPException(409, "This buyer already has access")
    db.commit()
    return {"token": token, "email": buyer.email.lower(), "status": "invited"}


@router.delete("/access/{buyer_id}", status_code=204)
def revoke(buyer_id: UUID, db: Db, member: Workspace):
    buyer = managed_buyer(db, member, buyer_id)
    access = db.get(BuyerAccess, buyer.id)
    if access:
        db.delete(access)
        db.commit()


class AcceptInvite(Credentials):
    token: Annotated[str, StringConstraints(min_length=32, max_length=128)]


@router.post("/accept")
def accept(body: AcceptInvite, response: Response, db: Db, _: Annotated[None, Depends(check_origin)]):
    token_hash = digest(body.token)
    access = db.scalar(select(BuyerAccess).where(BuyerAccess.token_hash == token_hash,
                                                 BuyerAccess.expires_at > now(), BuyerAccess.user_id.is_(None)))
    if access is None or access.email != body.email.lower():
        raise HTTPException(400, "This invitation is invalid or expired")
    bind_workspace(db, access.organization_id)
    db.execute(update(Buyer).where(Buyer.id == access.buyer_id).values(name=Buyer.name))
    buyer = db.get(Buyer, access.buyer_id)
    if buyer is None or (buyer.email or "").lower() != access.email:
        raise HTTPException(400, "This invitation is invalid or expired")
    user = db.scalar(select(User).where(User.email == access.email))
    if user and not passwords.verify(body.password, user.password_hash):
        raise HTTPException(401, "Use the password for your existing PayRecover account")
    if user and db.scalar(select(Membership.user_id).where(
        Membership.organization_id == access.organization_id, Membership.user_id == user.id,
    )) is not None:
        raise HTTPException(409, "Use a buyer account outside the supplier workspace")
    try:
        if user is None:
            user = User(email=access.email, name=buyer.name,
                        password_hash=passwords.hash(body.password), phone=body.phone)
            db.add(user)
            db.flush()
        claimed = db.execute(update(BuyerAccess).where(
            BuyerAccess.buyer_id == access.buyer_id, BuyerAccess.token_hash == token_hash,
            BuyerAccess.expires_at > now(), BuyerAccess.user_id.is_(None),
        ).values(token_hash=None, user_id=user.id)).rowcount
        if not claimed:
            raise HTTPException(400, "This invitation is invalid or expired")
        fill_missing_phone(db, user.id, body.phone)
        if buyer.phone is None:
            buyer.phone = body.phone or user.phone
        return start_session(db, response, user.id)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Account or invitation changed. Try again.") from None


def linked_buyer(db, buyer_id, user):
    access = db.scalar(select(BuyerAccess).where(BuyerAccess.buyer_id == str(buyer_id), BuyerAccess.user_id == user.id))
    if access is None or db.scalar(select(Membership.user_id).where(
        Membership.organization_id == access.organization_id, Membership.user_id == user.id,
    )) is not None:
        raise HTTPException(404, "Buyer inbox not found")
    bind_workspace(db, access.organization_id)
    return access


@router.get("/inboxes/{buyer_id}/phone", response_model=PhoneUpdate)
def buyer_phone(buyer_id: UUID, db: Db, user: SignedIn):
    access = linked_buyer(db, buyer_id, user)
    return PhoneUpdate(phone=db.get(Buyer, access.buyer_id).phone)


@router.patch("/inboxes/{buyer_id}/phone", response_model=PhoneUpdate)
def update_buyer_phone(buyer_id: UUID, body: PhoneUpdate, db: Db, user: SignedIn):
    access = linked_buyer(db, buyer_id, user)
    db.get(Buyer, access.buyer_id).phone = body.phone
    db.commit()
    return body


def buyer_submissions(access):
    return (select(Submission, Invoice.number, Invoice.currency, Invoice.total_minor, Invoice.paid_minor, Invoice.due_date)
            .join(Workflow, Workflow.id == Submission.workflow_id)
            .join(Invoice, (Invoice.id == Workflow.invoice_id) & (Invoice.organization_id == Workflow.organization_id))
            .where(Workflow.organization_id == access.organization_id, Invoice.buyer_id == access.buyer_id,
                   Workflow.checkpoint["mode"].as_string() == "buyer_portal"))


@router.get("/inboxes/{buyer_id}/submissions")
def submissions(buyer_id: UUID, db: Db, user: SignedIn, offset: Annotated[int, Query(ge=0)] = 0):
    from app.modules.receivables.phase2 import today

    access = linked_buyer(db, buyer_id, user)
    rows = db.execute(buyer_submissions(access)
                      .order_by(Submission.submitted_at.desc(), Submission.id).offset(offset).limit(26)).all()
    return {"items": [{"id": receipt.id, "number": number, "currency": currency, "total_minor": amount,
                       "paid_minor": paid, "balance_minor": amount - paid, "due_date": due_date,
                       "status": receipt.status, "submitted_at": receipt.submitted_at}
                      for receipt, number, currency, amount, paid, due_date in rows[:25]], "has_more": len(rows) > 25,
            "as_of": today(db, access.organization_id)}


class SubmissionDecision(BaseModel):
    status: Literal["accepted", "rejected"]
    reason: str | None = Field(default=None, max_length=500)


@router.post("/inboxes/{buyer_id}/submissions/{submission_id}/decision")
def decide_submission(buyer_id: UUID, submission_id: UUID, body: SubmissionDecision, db: Db, user: SignedIn):
    receipt = db.scalars(buyer_submissions(linked_buyer(db, buyer_id, user))
                        .where(Submission.id == str(submission_id))).first()
    if receipt is None:
        raise HTTPException(404, "Invoice submission not found")
    from app.modules.recovery_service import ingest, lock_invoice

    workflow = db.get(Workflow, receipt.workflow_id)
    invoice = lock_invoice(db, workflow.organization_id, workflow.invoice_id)
    changed = db.execute(update(Submission).where(Submission.id == receipt.id, Submission.status == "pending")
                         .values(status=body.status, reviewed_by=user.id, reviewed_at=now())).rowcount
    if not changed:
        raise HTTPException(409, "This submission was already reviewed")
    if body.status == "rejected":
        ingest(db, invoice, "ap_portal", receipt.id,
               (body.reason or "").strip() or "The buyer rejected the invoice without a stated reason.", actor=user.id)
    db.commit()
    return {"status": body.status}


@router.get("/inboxes/{buyer_id}/submissions/{submission_id}/document")
def submitted_document(buyer_id: UUID, submission_id: UUID, db: Db, user: SignedIn):
    receipt = db.scalars(buyer_submissions(linked_buyer(db, buyer_id, user))
                        .where(Submission.id == str(submission_id))).first()
    if receipt is None:
        raise HTTPException(404, "Invoice submission not found")
    return Response(receipt.contents, media_type=receipt.media_type, headers={
        "Content-Disposition": "attachment", "X-Content-Type-Options": "nosniff",
    })


@router.get("/me")
def accounts(db: Db, user: SignedIn):
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT set_config('payrecover.portal_user', :user_id, true)"), {"user_id": user.id})
    rows = db.execute(select(BuyerAccess, Buyer.name, Organization.name)
                      .join(Buyer, Buyer.id == BuyerAccess.buyer_id)
                      .join(Organization, Organization.id == BuyerAccess.organization_id)
                      .where(BuyerAccess.user_id == user.id).order_by(Organization.name, Buyer.name)).all()
    return [{"id": access.buyer_id, "buyer": buyer, "supplier": supplier} for access, buyer, supplier in rows]


@router.get("/inboxes/{buyer_id}")
def inbox(buyer_id: UUID, db: Db, user: SignedIn, offset: Annotated[int, Query(ge=0)] = 0):
    access = linked_buyer(db, buyer_id, user)
    attachment = has_attachment_expr()
    rows = db.execute(select(BuyerMail, Invoice.number, attachment).join(Invoice, Invoice.id == BuyerMail.invoice_id)
                      .where(BuyerMail.organization_id == access.organization_id, BuyerMail.recipient == access.buyer_id,
                             BuyerMail.message_id.startswith("portal:"))
                      .order_by(BuyerMail.created_at.desc(), BuyerMail.id).offset(offset).limit(26)).all()
    replies = replies_by_message(db, [mail.id for mail, _, _ in rows[:25]])
    return {"items": [{**view(mail, number), "has_document": attached, "replies": replies.get(mail.id, [])}
                      for mail, number, attached in rows[:25]],
            "has_more": len(rows) > 25}


class ReplyInput(BaseModel):
    request_id: UUID
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=6000)]


class UpdateInput(ReplyInput):
    kind: Literal["payment_update", "extension_request", "general"]
    requested_date: date | None = None


def update_view(row):
    return {"id": row.id, "kind": row.kind, "body": row.body, "requested_date": row.requested_date,
            "created_at": row.created_at}


@router.get("/inboxes/{buyer_id}/updates")
def buyer_updates(buyer_id: UUID, db: Db, user: SignedIn, offset: Annotated[int, Query(ge=0)] = 0):
    access = linked_buyer(db, buyer_id, user)
    rows = db.scalars(select(BuyerUpdate).where(BuyerUpdate.buyer_id == access.buyer_id,
                                               BuyerUpdate.organization_id == access.organization_id)
                      .order_by(BuyerUpdate.created_at.desc(), BuyerUpdate.id.desc()).offset(offset).limit(26)).all()
    return {"items": [update_view(row) for row in rows[:25]], "has_more": len(rows) > 25}


@router.post("/inboxes/{buyer_id}/updates", status_code=201)
def send_update(buyer_id: UUID, body: UpdateInput, db: Db, user: SignedIn):
    access = linked_buyer(db, buyer_id, user)
    row = BuyerUpdate(id=str(body.request_id), organization_id=access.organization_id, buyer_id=access.buyer_id,
                      author_id=user.id, kind=body.kind, body=body.body, requested_date=body.requested_date)
    try:
        db.add(row)
        db.flush()
        from app.modules.collections_service import ingest_portal_message
        ingest_portal_message(db, external_id=row.id, buyer_id=access.buyer_id,
                              organization_id=access.organization_id, thread_id=row.id,
                              subject="Buyer update", body=row.body, portal_kind=row.kind)
        db.commit()
    except IntegrityError:
        db.rollback()
        row = db.get(BuyerUpdate, str(body.request_id))
        if (row is None or row.buyer_id != access.buyer_id or row.author_id != user.id
                or row.kind != body.kind or row.body != body.body or row.requested_date != body.requested_date):
            raise HTTPException(409, "Update request was already used") from None
    return update_view(row)


@router.post("/inboxes/{buyer_id}/{message_id}/replies", status_code=201)
def reply(buyer_id: UUID, message_id: UUID, body: ReplyInput, db: Db, user: SignedIn):
    access = linked_buyer(db, buyer_id, user)
    message = db.scalar(select(BuyerMail).where(
        BuyerMail.id == str(message_id), BuyerMail.organization_id == access.organization_id,
        BuyerMail.recipient == access.buyer_id, BuyerMail.message_id.startswith("portal:"),
    ))
    if message is None:
        raise HTTPException(404, "Portal message not found")
    row = BuyerReply(id=str(body.request_id), message_id=message.id, author_id=user.id, body=body.body)
    try:
        db.add(row)
        db.flush()
        from app.modules.collections_service import ingest_portal_message
        ingest_portal_message(db, external_id=row.id, buyer_id=access.buyer_id,
                              organization_id=access.organization_id, thread_id=message.id,
                              subject=message.subject, body=row.body, invoice_id=message.invoice_id)
        db.commit()
    except IntegrityError:
        db.rollback()
        row = db.get(BuyerReply, str(body.request_id))
        if (row is None or row.message_id != message.id or row.author_id != user.id or row.body != body.body):
            raise HTTPException(409, "Reply request was already used") from None
    return {"id": row.id, "body": row.body, "created_at": row.created_at}


@router.get("/inboxes/{buyer_id}/{message_id}/document")
def document(buyer_id: UUID, message_id: UUID, db: Db, user: SignedIn):
    access = linked_buyer(db, buyer_id, user)
    return scoped_document(message_id, db, access.organization_id, recipient=access.buyer_id)
