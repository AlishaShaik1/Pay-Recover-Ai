from datetime import timedelta
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException
from sqlalchemy import and_, case, func, or_, select

from app.db import Session, new_id, now, processing_workspace
from app.modules.ap_models import Submission, Workflow
from app.modules.buyer_access import BuyerAccess, require_active_buyer
from app.modules.buyer_mail import BuyerMail
from app.modules.buyer_payments_models import BuyerPaymentRequest
from app.modules.collections_service import collection_hold, lock_invoice
from app.modules.identity.models import Membership, Organization
from app.modules.receivables.invoice_models import Invoice
from app.modules.receivables.models import Buyer
from app.modules.receivables.phase2 import money, today


def payment_requested():
    return select(BuyerPaymentRequest.id).where(
        BuyerPaymentRequest.organization_id == Invoice.organization_id,
        BuyerPaymentRequest.invoice_id == Invoice.id,
    ).exists()


def shared_invoice():
    submitted = select(Submission.id).join(Workflow).where(
        Workflow.organization_id == Invoice.organization_id, Workflow.invoice_id == Invoice.id,
        Workflow.checkpoint["mode"].as_string() == "buyer_portal",
    ).exists()
    mailed = select(BuyerMail.id).where(
        BuyerMail.organization_id == Invoice.organization_id, BuyerMail.invoice_id == Invoice.id,
        BuyerMail.recipient == Invoice.buyer_id, BuyerMail.kind == "invoice",
        BuyerMail.status == "sent", BuyerMail.message_id.startswith("portal:"),
    ).exists()
    return or_(submitted, mailed, payment_requested())


def add_supplier_payment_request(db, invoice, sender, message):
    request_id = new_id()
    row = BuyerPaymentRequest(
        id=request_id, organization_id=invoice.organization_id, invoice_id=invoice.id,
        sent_by=sender, amount_minor=invoice.total_minor - invoice.paid_minor, message=message,
    )
    buyer = db.get(Buyer, invoice.buyer_id)
    db.add_all([row, BuyerMail(
        id=request_id, organization_id=invoice.organization_id, invoice_id=invoice.id, buyer_name=buyer.name,
        recipient=buyer.id, subject=f"Payment request for invoice {invoice.number}"[:180],
        body=f"We sent you a payment request for invoice {invoice.number}. Please open Payment requests to accept it, "
             f"then choose a payment date if you are making a promise to pay.\n\n{message}",
        kind="payment_request", status="sent", message_id=f"portal:{request_id}", sent_at=now(),
    )])
    return row


def send_due_updates(db, org, day):
    """Deliver once per stage for invoices already shared with an active buyer."""
    sender = db.scalar(select(Membership.user_id).where(
        Membership.organization_id == org, Membership.role.in_(("owner", "admin")),
    ).order_by(case((Membership.role == "owner", 0), else_=1), Membership.user_id).limit(1))
    if not sender:
        return
    last_reminder_day = day + timedelta(days=5)
    notified = select(BuyerMail.id).where(
        BuyerMail.organization_id == org, BuyerMail.invoice_id == Invoice.id, BuyerMail.kind == "due_soon",
    ).exists()
    active = select(BuyerAccess.buyer_id).where(
        BuyerAccess.organization_id == org, BuyerAccess.buyer_id == Invoice.buyer_id,
        BuyerAccess.user_id.is_not(None),
    ).exists()
    candidates = db.scalars(select(Invoice.id).where(
        Invoice.organization_id == org, Invoice.paid_minor < Invoice.total_minor, active, shared_invoice(),
        or_(and_(Invoice.due_date >= day, Invoice.due_date <= last_reminder_day, ~notified),
            and_(Invoice.due_date < day, ~payment_requested())),
    ).order_by(Invoice.id)).all()
    for invoice_id in candidates:
        invoice = lock_invoice(db, org, invoice_id)
        if not invoice or not invoice.due_date or invoice.due_date > last_reminder_day:
            continue
        try:
            require_active_buyer(db, org, invoice.buyer_id)
        except HTTPException as error:
            if error.status_code != 409:
                raise
            continue
        if collection_hold(db, invoice, day):
            continue
        balance = invoice.total_minor - invoice.paid_minor
        amount = f"{invoice.currency} {money(balance)}"
        if invoice.due_date < day:
            if not db.scalar(select(BuyerPaymentRequest.id).where(
                BuyerPaymentRequest.organization_id == org, BuyerPaymentRequest.invoice_id == invoice_id,
            )):
                add_supplier_payment_request(db, invoice, sender,
                    f"Invoice {invoice.number} was due on {invoice.due_date}. "
                    f"Please pay the outstanding {amount} or let us know when you can pay.")
        else:
            reminder_id = str(uuid5(NAMESPACE_URL, f"payrecover:due-soon:{org}:{invoice_id}"))
            if db.get(BuyerMail, reminder_id):
                continue
            days = (invoice.due_date - day).days
            when = "today" if days == 0 else f"in {days} {'day' if days == 1 else 'days'}"
            buyer = db.get(Buyer, invoice.buyer_id)
            db.add(BuyerMail(
                id=reminder_id, organization_id=org, invoice_id=invoice_id, buyer_name=buyer.name,
                recipient=buyer.id, subject=f"Invoice {invoice.number} is due {when}",
                body=f"Invoice {invoice.number} is due {when} ({invoice.due_date}). "
                     f"Please arrange payment of the outstanding {amount} by the due date.",
                kind="due_soon", status="sent", message_id=f"portal:{reminder_id}", sent_at=now(),
            ))


def buyer_due_sweep(organization_id=None):
    with Session() as db:
        organizations = [organization_id] if organization_id else list(db.scalars(select(Organization.id)))
    for org in organizations:
        with processing_workspace(org), Session.begin() as db:
            send_due_updates(db, org, today(db, org))


def buyer_balance_summary(db, org, buyer_id):
    day = today(db, org)
    balance = Invoice.total_minor - Invoice.paid_minor
    scope = (Invoice.organization_id == org, Invoice.buyer_id == buyer_id, shared_invoice())
    totals = db.execute(select(
        Invoice.currency, func.sum(Invoice.total_minor), func.sum(Invoice.paid_minor), func.sum(balance),
        func.sum(case((Invoice.due_date < day, balance), else_=0)),
        func.sum(case((Invoice.due_date.between(day, day + timedelta(days=5)), balance), else_=0)),
    ).where(*scope).group_by(Invoice.currency).order_by(Invoice.currency))

    def due_rows(condition):
        invoices = db.scalars(select(Invoice).where(*scope, balance > 0, condition)
                              .order_by(Invoice.due_date, Invoice.id).limit(5))
        return [{"id": row.id, "number": row.number, "currency": row.currency, "due_date": row.due_date,
                 "days_until_due": (row.due_date - day).days, "total_minor": row.total_minor,
                 "paid_minor": row.paid_minor, "balance_minor": row.total_minor - row.paid_minor}
                for row in invoices]

    return {"as_of": day, "totals": [
        {"currency": currency, "billed_minor": billed, "paid_minor": paid, "balance_minor": pending,
         "overdue_minor": overdue, "due_soon_minor": due_soon}
        for currency, billed, paid, pending, overdue, due_soon in totals
    ], "upcoming": due_rows(Invoice.due_date >= day), "overdue": due_rows(Invoice.due_date < day)}
