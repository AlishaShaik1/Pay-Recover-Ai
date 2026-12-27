from uuid import UUID

from fastapi import APIRouter
from sqlalchemy import func, select, union_all

from app.db import now
from app.modules.ap_models import Approval, Submission, Workflow
from app.modules.ap_transports import LAB_MODES
from app.modules.buyer_mail import BuyerMail, BuyerReply, BuyerUpdate
from app.modules.buyer_payments_models import BuyerPaymentEvidence, BuyerPaymentRequest
from app.modules.buyer_portal import SignedIn, linked_buyer
from app.modules.collections_models import (
    PORTAL_SOURCES, CollectionCase, CollectionTask, Communication, PaymentPromise, SandboxDelivery,
)
from app.modules.collections_service import acknowledgement_messages
from app.modules.identity.router import EDITOR_ROLES, Db, Workspace
from app.modules.receivables.invoice_models import Invoice
from app.modules.receivables.models import Buyer
from app.modules.recovery_models import DisputeCase, DisputeEvent, EvidenceRequest

router = APIRouter(prefix="/portal-notifications")


def latest(db, *queries):
    # Count events tied at the newest second so simultaneous messages are visible.
    events = union_all(*queries).subquery() if len(queries) > 1 else queries[0].subquery()
    stamp = events.c.stamp
    row = db.execute(select(stamp, func.count()).where(stamp.is_not(None))
                     .group_by(stamp).order_by(stamp.desc()).limit(1)).one_or_none()
    return {"at": row[0], "count": row[1]} if row else {"at": 0, "count": 0}


def live_submissions(stamp, organization_id):
    return select(stamp.label("stamp")).select_from(Submission).join(Workflow).where(
        Workflow.organization_id == organization_id, Workflow.checkpoint["mode"].as_string() == "buyer_portal",
    )


def portal_communications(stamp, model, organization_id):
    return (select(stamp.label("stamp")).select_from(model)
            .join(Communication, Communication.id == model.communication_id)
            .where(model.organization_id == organization_id, Communication.source.in_(PORTAL_SOURCES)))


def pending_invoice_approvals(db, org):
    rows = db.execute(
        select(Workflow.id.label("workflow_id"), Workflow.version, Invoice.number, Buyer.name.label("buyer_name"))
        .join(Approval, (Approval.workflow_id == Workflow.id) & (Approval.version == Workflow.version))
        .join(Invoice, (Invoice.id == Workflow.invoice_id) & (Invoice.organization_id == Workflow.organization_id))
        .join(Buyer, (Buyer.id == Invoice.buyer_id) & (Buyer.organization_id == Invoice.organization_id))
        .where(Workflow.organization_id == org, Workflow.status == "awaiting_approval",
               Workflow.checkpoint["mode"].as_string().in_(("buyer_portal", *LAB_MODES)), Approval.decision.is_(None),
               Approval.expires_at > now())
        .order_by(Workflow.updated_at.desc(), Workflow.id)
    ).mappings()
    return [dict(row) for row in rows]


@router.get("/workspace")
def workspace_notifications(db: Db, member: Workspace):
    org = member.organization_id
    ignored = acknowledgement_messages(org).subquery()
    silent_replies = acknowledgement_messages(org, include_payment_notices=False).subquery()
    ignored_external = select(Communication.external_id).join(silent_replies, silent_replies.c.id == Communication.id)
    replies = select(BuyerReply.created_at.label("stamp")).join(BuyerMail).where(
        BuyerMail.organization_id == org, BuyerMail.message_id.startswith("portal:"), BuyerReply.id.not_in(ignored_external),
    )
    updates = select(BuyerUpdate.created_at.label("stamp")).where(BuyerUpdate.organization_id == org, BuyerUpdate.id.not_in(ignored_external))
    evidence = select(BuyerPaymentEvidence.created_at.label("stamp")).join(BuyerPaymentRequest).where(
        BuyerPaymentRequest.organization_id == org,
    )
    payment_updates = [select(stamp.label("stamp")).where(BuyerPaymentRequest.organization_id == org)
                       for stamp in (BuyerPaymentRequest.accepted_at, BuyerPaymentRequest.promised_at)]
    # Portal replies already ring through Inbox. Only independent collection
    # activity is eligible for a tab's optional sound.
    direct_messages = select(Communication.id).where(
        Communication.organization_id == org, Communication.source == "portal",
    )
    standalone_task = (CollectionTask.communication_id.is_(None)
                       | CollectionTask.communication_id.not_in(direct_messages))
    collection_sounds = {
        "incoming": latest(db, select(Communication.received_at.label("stamp")).where(
            Communication.organization_id == org, Communication.source.in_(("voice", "phone")))),
        "queue": latest(db, select(CollectionTask.created_at.label("stamp")).where(
            CollectionTask.organization_id == org, CollectionTask.delivery_mode == "portal",
            CollectionTask.status == "draft", standalone_task)),
        "promises": latest(db, portal_communications(Communication.received_at, PaymentPromise, org).where(
            Communication.source != "portal")),
        "cases": latest(db, portal_communications(CollectionCase.created_at, CollectionCase, org).where(
            Communication.source != "portal")),
        "sandbox": latest(db, select(SandboxDelivery.delivered_at.label("stamp")).join(CollectionTask).where(
            SandboxDelivery.organization_id == org, CollectionTask.delivery_mode == "portal", standalone_task)),
    }
    invoice_approvals = pending_invoice_approvals(db, org) if member.role in EDITOR_ROLES else []
    return {"scope": f"workspace:{org}:{member.user_id}", "invoice_approvals": invoice_approvals,
            "collection_sounds": collection_sounds, "sections": {
        "disputes": latest(db, select(DisputeEvent.created_at.label("stamp")).join(DisputeCase).where(
            DisputeCase.organization_id == org)),
        "inbox": latest(db, replies, updates),
        "submissions": latest(db, live_submissions(Submission.reviewed_at, org)),
        "requests": latest(db, *payment_updates, evidence),
        "incoming": latest(db, select(Communication.received_at.label("stamp")).where(
            Communication.organization_id == org, Communication.source.in_(PORTAL_SOURCES),
            Communication.id.not_in(select(ignored.c.id)))),
        "queue": latest(db, select(CollectionTask.created_at.label("stamp")).where(
            CollectionTask.organization_id == org, CollectionTask.delivery_mode == "portal",
            CollectionTask.communication_id.is_(None) | CollectionTask.communication_id.not_in(select(ignored.c.id)))),
        "promises": latest(db, portal_communications(Communication.received_at, PaymentPromise, org)),
        "cases": latest(db, portal_communications(CollectionCase.created_at, CollectionCase, org)),
        "sandbox": latest(db, select(SandboxDelivery.delivered_at.label("stamp")).join(CollectionTask).where(
            SandboxDelivery.organization_id == org, CollectionTask.delivery_mode == "portal")),
    }}


@router.get("/buyer/{buyer_id}")
def buyer_notifications(buyer_id: UUID, db: Db, user: SignedIn):
    access = linked_buyer(db, buyer_id, user)
    org = access.organization_id
    buyer = access.buyer_id
    payment_notices = db.execute(
        select(BuyerPaymentRequest.id, Invoice.number).join(
            Invoice, (Invoice.id == BuyerPaymentRequest.invoice_id) &
            (Invoice.organization_id == BuyerPaymentRequest.organization_id),
        ).where(Invoice.organization_id == org, Invoice.buyer_id == buyer,
                BuyerPaymentRequest.sent_by != user.id, BuyerPaymentRequest.accepted_at.is_(None),
                BuyerPaymentRequest.superseded_at.is_(None),
                Invoice.paid_minor < Invoice.total_minor)
        .order_by(BuyerPaymentRequest.created_at.desc(), BuyerPaymentRequest.id).limit(25)
    )
    message_notices = db.execute(
        select(BuyerMail.id, BuyerMail.subject).where(
            BuyerMail.organization_id == org, BuyerMail.recipient == buyer,
            BuyerMail.status == "sent", BuyerMail.message_id.startswith("portal:"),
            BuyerMail.kind != "payment_request",
        ).order_by(BuyerMail.sent_at.desc(), BuyerMail.id).limit(25)
    )
    document_notices = db.execute(
        select(EvidenceRequest.id, Invoice.number).select_from(EvidenceRequest)
        .join(DisputeCase, DisputeCase.id == EvidenceRequest.case_id)
        .join(Invoice, Invoice.id == DisputeCase.invoice_id)
        .where(DisputeCase.organization_id == org, Invoice.organization_id == org, Invoice.buyer_id == buyer,
               DisputeCase.status == "open", EvidenceRequest.sent_at.is_not(None), EvidenceRequest.fulfilled_at.is_(None))
        .order_by(EvidenceRequest.sent_at.desc(), EvidenceRequest.id).limit(25)
    )
    notices = ([{"id": id, "section": "payments", "title": f"Payment request for invoice {number}"}
                for id, number in payment_notices]
               + [{"id": id, "section": "messages", "title": subject} for id, subject in message_notices]
               + [{"id": id, "section": "documents", "title": f"Document requested for invoice {number}"}
                  for id, number in document_notices])
    return {"scope": f"buyer:{buyer}:{user.id}", "buyer_notices": notices, "sections": {
        "disputes": latest(
            db,
            select(EvidenceRequest.sent_at.label("stamp")).join(DisputeCase).join(
                Invoice, Invoice.id == DisputeCase.invoice_id,
            ).where(DisputeCase.organization_id == org, Invoice.buyer_id == buyer),
            select(BuyerMail.sent_at.label("stamp")).where(
                BuyerMail.organization_id == org, BuyerMail.recipient == buyer,
                BuyerMail.message_id.startswith("portal:recovery:"),
            ),
            select(DisputeCase.closed_at.label("stamp")).join(
                Invoice, Invoice.id == DisputeCase.invoice_id,
            ).where(DisputeCase.organization_id == org, Invoice.buyer_id == buyer),
        ),
        "documents": latest(db, select(EvidenceRequest.sent_at.label("stamp")).join(DisputeCase).join(
            Invoice, Invoice.id == DisputeCase.invoice_id).where(DisputeCase.organization_id == org, Invoice.buyer_id == buyer)),
        "messages": latest(db, select(BuyerMail.sent_at.label("stamp")).where(
            BuyerMail.organization_id == org, BuyerMail.recipient == buyer, BuyerMail.message_id.startswith("portal:"))),
        "payments": latest(db, select(BuyerPaymentRequest.created_at.label("stamp")).join(
            Invoice, Invoice.id == BuyerPaymentRequest.invoice_id,
        ).where(BuyerPaymentRequest.organization_id == org, Invoice.organization_id == org, Invoice.buyer_id == buyer)),
        "invoices": latest(db, live_submissions(Submission.submitted_at, org).join(
            Invoice, Invoice.id == Workflow.invoice_id,
        ).where(Invoice.organization_id == org, Invoice.buyer_id == buyer)),
    }}
