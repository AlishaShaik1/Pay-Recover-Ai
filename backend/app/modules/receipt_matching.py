from fastapi import HTTPException
from sqlalchemy import select, update

from app.db import Session, processing_workspace
from app.modules.buyer_payments_models import BuyerPaymentEvidence, BuyerPaymentRequest
from app.modules.identity.models import Membership, Organization
from app.modules.receivables.invoice_models import Allocation, Invoice, Payment
from app.modules.receivables.phase2 import apply_payment, lock_payment


def receipt_rows(org):
    return (select(BuyerPaymentEvidence, Invoice)
            .join(BuyerPaymentRequest, BuyerPaymentRequest.id == BuyerPaymentEvidence.request_id)
            .join(Invoice, (Invoice.id == BuyerPaymentRequest.invoice_id)
                  & (Invoice.organization_id == BuyerPaymentRequest.organization_id))
            .where(Invoice.organization_id == org, BuyerPaymentEvidence.amount_minor.is_not(None)))


def recorded_allocation(db, org, evidence_id):
    return db.scalar(select(Allocation).where(Allocation.organization_id == org, Allocation.request_id == evidence_id))


def lock_receipt(db, evidence):
    db.execute(update(BuyerPaymentEvidence).where(BuyerPaymentEvidence.id == evidence.id)
               .values(amount_minor=BuyerPaymentEvidence.amount_minor))


def receipt_match_sweep(organization_id=None):
    with Session() as db:
        organizations = [organization_id] if organization_id else list(db.scalars(select(Organization.id)))
    for org in organizations:
        with processing_workspace(org):
            reconcile_receipts(org)


def reconcile_receipts(org):
    with Session() as db:
        actor = db.scalar(select(Membership.user_id).where(
            Membership.organization_id == org, Membership.role.in_(("owner", "admin")),
        ).order_by(Membership.user_id).limit(1))
        if not actor:
            return
        matches = db.execute(receipt_rows(org)
            .join(Payment, (Payment.organization_id == Invoice.organization_id)
                  & (Payment.buyer_id == Invoice.buyer_id) & (Payment.currency == Invoice.currency)
                  & (Payment.reference == BuyerPaymentEvidence.reference))
            .with_only_columns(Payment.id, Payment.reference)
            .where(Payment.allocated_minor == 0, Payment.amount_minor == BuyerPaymentEvidence.amount_minor,
                   (Payment.invoice_number.is_(None) | (Payment.invoice_number == Invoice.number)),
                   Invoice.total_minor - Invoice.paid_minor >= BuyerPaymentEvidence.amount_minor,
                   ~select(Allocation.id).where(Allocation.organization_id == org,
                                                Allocation.payment_id == Payment.id).exists())
            .distinct().order_by(Payment.id).limit(50)).all()
    for payment_id, reference in matches:
        with Session.begin() as db:
            payment = db.get(Payment, payment_id)
            if payment is None:
                continue
            candidates = db.execute(receipt_rows(org).where(
                BuyerPaymentEvidence.reference == reference, BuyerPaymentEvidence.amount_minor == payment.amount_minor,
                Invoice.buyer_id == payment.buyer_id, Invoice.currency == payment.currency,
                *((Invoice.number == payment.invoice_number,) if payment.invoice_number else ()),
            ).limit(2)).all()
            if len(candidates) != 1:
                continue
            evidence, invoice = candidates[0]
            lock_receipt(db, evidence)
            payment = lock_payment(db, org, payment_id)
            if payment.allocated_minor or recorded_allocation(db, org, evidence.id) or db.scalar(
                select(Allocation.id).where(Allocation.organization_id == org, Allocation.payment_id == payment.id).limit(1)
            ):
                continue
            try:
                apply_payment(db, payment, invoice.id, evidence.amount_minor, actor, evidence.id, acknowledge=True)
            except HTTPException as error:
                if error.status_code != 409:
                    raise
