"""Tenant-scoped A10/A11/A12 dispute workflow and reviewed recovery snapshots."""
import hashlib
import json
import re

from sqlalchemy import select, update

from app.db import now
from app.modules.identity.models import Organization
from app.modules.receivables.invoice_models import Allocation, AllocationReversal, Document, Invoice, Payment
from app.modules.receivables.models import Buyer
from app.modules.recovery_models import DisputeCase, DisputeEvent, DisputeEvidence, DisputeSource, EvidenceRequest

KINDS = {
    "invoice": "Invoice document", "purchase_order": "Purchase order", "delivery": "Proof of delivery",
    "registration": "Supplier registration", "agreement": "Contract or written terms",
    "correspondence": "Buyer correspondence", "resolution": "Resolution confirmation",
}

CATEGORY_PATTERNS = {
    "delivery": r"\b(deliver\w*|shipment|received goods|proof of receipt)\b",
    "purchase_order": r"\b(p\.?o\.?|purchase order|order number)\b",
    "amount": r"\b(price|amount|overcharg\w*|total|rate|tax)\b",
    "quality": r"\b(quality|damage\w*|defect\w*)\b",
    "duplicate": r"\b(duplicate|billed twice)\b",
    "tax": r"\b(gst|cgst|sgst|igst|tds|vat|hsn)\b",
}

ALLOWED_CATEGORIES = {"delivery", "purchase_order", "amount", "quality", "duplicate", "tax", "other", "portal_rejection"}

REQUIRED = ("invoice", "purchase_order", "delivery")


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def note(db, case, action, message, actor=None):
    db.add(DisputeEvent(case_id=case.id, action=action, note=message, actor=actor))


def lock_invoice(db, org, invoice_id):
    key = db.execute(update(Invoice).where(Invoice.organization_id == org, Invoice.id == invoice_id)
                     .values(total_minor=Invoice.total_minor).returning(Invoice.id)).scalar_one_or_none()
    return db.get(Invoice, key, populate_existing=True) if key else None


def for_invoice(db, invoice):
    return db.scalar(select(DisputeCase).where(DisputeCase.organization_id == invoice.organization_id,
                                               DisputeCase.invoice_id == invoice.id))


def is_open(db, invoice):
    case = for_invoice(db, invoice)
    return bool(case and case.status == "open")


def sync_requests(db, case):
    if case.status != "open":
        return
    evidence = list(db.scalars(select(DisputeEvidence).where(
        DisputeEvidence.case_id == case.id, DisputeEvidence.review_state == "verified",
    ).order_by(DisputeEvidence.reviewed_at, DisputeEvidence.id)))
    available = {row.kind: row.id for row in evidence}
    has_invoice = db.scalar(select(Document.id).where(
        Document.organization_id == case.organization_id, Document.invoice_id == case.invoice_id,
        Document.status == "reviewed",
    ).limit(1))
    requested = {row.kind: row for row in db.scalars(select(EvidenceRequest).where(EvidenceRequest.case_id == case.id))}
    for kind in set(REQUIRED) | requested.keys():
        fulfilled = kind in available or (kind == "invoice" and has_invoice)
        row = requested.get(kind)
        if not fulfilled and row is None:
            db.add(EvidenceRequest(case_id=case.id, kind=kind))
        elif row is not None:
            row.fulfilled_at = (row.fulfilled_at or now()) if fulfilled else None
            row.fulfilled_by_evidence = available.get(kind)


def ingest(db, invoice, channel, reference, assertion, received_at=None, actor=None, category=None):
    """Caller holds the invoice lock. The same source may arrive through retries or backfill."""
    case = for_invoice(db, invoice)
    if case:
        duplicate = db.scalar(select(DisputeSource.id).where(
            DisputeSource.case_id == case.id, DisputeSource.channel == channel, DisputeSource.reference == reference,
        ))
        if duplicate:
            return case
    else:
        opened = received_at if received_at is not None else now()
        case = DisputeCase(organization_id=invoice.organization_id, invoice_id=invoice.id, opened_at=opened)
        db.add(case)
        db.flush()
    assertion = assertion[:4000]
    if category in ALLOWED_CATEGORIES:
        chosen_category = category
    else:
        chosen_category = next((key for key, pattern in CATEGORY_PATTERNS.items() if re.search(pattern, assertion, re.I)),
                               "portal_rejection" if channel == "ap_portal" else "other")
    db.add(DisputeSource(case_id=case.id, channel=channel, reference=reference, assertion=assertion, category=chosen_category,
                         received_at=received_at if received_at is not None else now()))
    if invoice.paid_minor == invoice.total_minor:
        case.status, case.closed_at = "closed_paid", case.closed_at or now()
    elif case.status != "open":
        case.status, case.closed_at = "open", None
    note(db, case, "source_linked", f"Linked {channel.replace('_', ' ')} source {reference}.", actor)
    sync_requests(db, case)
    if case.status == "open":
        from app.db import new_id
        from app.modules.identity.models import Membership
        owner = db.scalar(select(Membership.user_id).where(Membership.organization_id == case.organization_id,
                                                           Membership.role.in_(("owner", "admin"))).limit(1))
        if owner:
            queue_analysis(db, case, invoice, owner, new_id())
    return case


def on_payment(db, invoice, actor):
    case = for_invoice(db, invoice)
    if not case:
        return
    if invoice.paid_minor == invoice.total_minor and case.status == "open":
        case.status, case.closed_at = "closed_paid", now()
        note(db, case, "closed_paid", "The invoice balance cleared through a verified payment allocation.", actor)
    elif invoice.paid_minor < invoice.total_minor and case.status == "closed_paid":
        case.status, case.closed_at = "open", None
        note(db, case, "reopened", "A payment reversal restored the invoice balance.", actor)
        sync_requests(db, case)


def funds(db, invoice):
    amounts = db.execute(select(Allocation.id, Payment.reference, Payment.received_date, Allocation.amount_minor,
                                AllocationReversal.id, Allocation.created_at)
                         .join(Payment, (Payment.organization_id == Allocation.organization_id)
                               & (Payment.id == Allocation.payment_id))
                         .outerjoin(AllocationReversal, (AllocationReversal.organization_id == Allocation.organization_id)
                                    & (AllocationReversal.allocation_id == Allocation.id))
                         .where(Allocation.organization_id == invoice.organization_id, Allocation.invoice_id == invoice.id)
                         .order_by(Allocation.created_at, Allocation.id))
    return [{"id": key, "reference": ref, "date": day.isoformat(), "amount_minor": amount, "reversed": bool(reversal)}
            for key, ref, day, amount, reversal, _ in amounts]


def evidence_view(row):
    return {"id": row.id, "kind": row.kind, "label": row.filename, "sha256": row.sha256, "pages": row.pages,
            "review_state": row.review_state, "facts": row.facts, "reviewed_at": row.reviewed_at,
            "reviewed_by": row.reviewed_by, "extraction": row.extraction or {}, "request_id": row.request_id}


def queue_analysis(db, case, invoice, actor, request_id, *, evidence_id=None, consent=False):
    from app.modules.automation.application import enqueue
    from app.modules.recovery_models import RecoveryRun
    existing = db.scalar(select(RecoveryRun).where(RecoveryRun.case_id == case.id, RecoveryRun.request_id == request_id))
    if existing:
        if existing.evidence_id != evidence_id or existing.provider_consent != consent:
            raise ValueError("Request ID already used for a different analysis")
        return existing
    job = enqueue(db, case.organization_id, actor, handler="recovery_analysis", commit=False)
    run = RecoveryRun(case_id=case.id, job_id=job.id, request_id=request_id,
                      evidence_id=evidence_id, provider_consent=consent, fingerprint=fingerprint(snapshot(db, case, invoice)))
    db.add(run)
    db.flush()
    return run


def investigate(invoice, files):
    """Facts and citations are generated only from server-selected records and verified page anchors."""
    index = {file["id"]: file for file in files}
    verified = [row for row in files if row["review_state"] == "verified"]
    findings = []

    def add(code, text, citations, difference_minor=None):
        if not citations or any(key not in index for key in citations):
            raise ValueError("Finding contains an unknown evidence reference")
        findings.append({"code": code, "message": text, "citations": citations, "difference_minor": difference_minor})

    ledger = f"invoice:{invoice.id}"
    orders = [row for row in verified if row["kind"] == "purchase_order"]
    if not orders:
        orders = [row for row in files if row["kind"] == "recorded_po"]
    for po in orders:
        facts = po["facts"]
        if facts["currency"] != invoice.currency:
            add("currency_mismatch", "The invoice and PO currencies differ; no amount comparison was made.", [ledger, po["id"]])
        else:
            delta = invoice.total_minor - facts["total_minor"]
            confidence = "Saved PO values (document verification pending)" if po["kind"] == "recorded_po" else "Verified PO"
            message = f"{confidence}: invoice exceeds PO by" if delta > 0 else f"{confidence}: invoice is below PO by"
            add("po_difference" if delta else "po_match",
                f"{message} {invoice.currency} {abs(delta) // 100}.{abs(delta) % 100:02d}." if delta else
                f"{confidence}: totals match.", [ledger, po["id"]], delta)
        if invoice.po_reference and facts["reference"].strip().casefold() != invoice.po_reference.strip().casefold():
            add("po_reference_conflict", "The PO document reference differs from the saved invoice reference.", [ledger, po["id"]])

    for row in (item for item in verified if item["kind"] == "delivery"):
        facts = row["facts"]
        if facts["reference"].strip().casefold() != invoice.number.strip().casefold():
            add("delivery_reference_conflict", "The delivery document reference differs from the invoice number.", [ledger, row["id"]])
        elif facts["delivery_outcome"] == "accepted":
            add("delivery_supported", "The reviewed delivery document records acceptance for this invoice.", [ledger, row["id"]])
        else:
            add("delivery_disputed", "The delivery document does not confirm full acceptance.", [ledger, row["id"]])

    for kind in ("purchase_order", "delivery", "registration", "agreement"):
        rows = [row for row in verified if row["kind"] == kind]
        values = {fingerprint({key: value for key, value in row["facts"].items() if key not in ("page", "note")})
                  for row in rows}
        if len(values) > 1:
            add("conflicting_records", f"Reviewed {KINDS[kind].lower()} records contain conflicting facts.",
                [row["id"] for row in rows])
    return findings


def compliance_review(invoice, evidence, findings, day):
    from app.modules.recovery_legal import source

    verified = {kind: [row for row in evidence if row["kind"] == kind and row["review_state"] == "verified"]
                for kind in ("registration", "agreement", "delivery")}
    flags = []

    def flag(status, message, *refs):
        flags.append({"status": status, "message": message, "citations": list(refs)})

    registered = verified["registration"]
    agreements = verified["agreement"]
    deliveries = verified["delivery"]
    if len(registered) != 1:
        flag("review", "Verify one registration record covering the supplier's classification and registration date.", "act-s2", "udyam")
    else:
        row, = registered
        classification = row["facts"]["classification"]
        flag("ineligible" if classification in ("medium", "unregistered") else "supported",
             f"Reviewed supplier classification: {classification}. Confirm classification for the relevant period.",
             row["id"], "act-s2", "classification")
        if len(agreements) == 1:
            contract_date = agreements[0]["facts"]["date"]
            if row["facts"]["date"] > contract_date:
                flag("review", "Registration postdates the recorded contract; check temporal eligibility with an adviser.",
                     row["id"], agreements[0]["id"], "registration-timing")

    if len(agreements) != 1 or len(deliveries) != 1:
        flag("review", "The statutory payment start date needs reviewed contract and acceptance evidence.", "act-s2", "act-s15")
    else:
        agreement, = agreements
        delivery, = deliveries
        facts = delivery["facts"]
        if (facts["delivery_outcome"] != "accepted" or facts["reference"].strip().casefold() != invoice.number.strip().casefold()
                or facts["date"] > day or agreement["facts"]["date"] > facts["date"]):
            flag("review", "Delivery acceptance, reference or event chronology needs review.",
                 agreement["id"], delivery["id"], "act-s2", "act-s15")
        else:
            flag("review", "Check any timely written objection and applicable payment date; the ledger due date is not a statutory finding.",
                 agreement["id"], delivery["id"], "act-s2", "act-s15")
    if any(item["code"] == "conflicting_records" for item in findings):
        flag("review", "Resolve conflicting reviewed evidence before relying on the case assessment.", "act-s15")
    if invoice.paid_minor >= invoice.total_minor:
        flag("no_principal", "No outstanding invoice principal remains on the ledger.", f"invoice:{invoice.id}")
    if invoice.currency != "INR":
        flag("review", "Foreign currency treatment and the applicable forum need qualified review.", "act-s18")

    return {"flags": flags, "interest_status": "requires_review", "interest_minor": None,
            "interest_reason": "Interest is disabled. Date rules, applicable bank rate history and calculation conventions have not been validated for this case.",
            "sources": [source(key) for key in ("act-s2", "act-s15", "act-s16", "act-s18", "udyam",
                                                "classification", "registration-timing", "odr", "rbi")]}


def snapshot(db, case, invoice):
    from app.modules.collections_service import today

    uploads = list(db.scalars(select(DisputeEvidence).where(DisputeEvidence.case_id == case.id).order_by(DisputeEvidence.id)))
    files = [{key: value for key, value in evidence_view(row).items() if key != "extraction"} for row in uploads]
    originals = db.scalars(select(Document).where(Document.organization_id == case.organization_id,
                                                  Document.invoice_id == case.invoice_id, Document.status == "reviewed")
                           .order_by(Document.id)).all()
    files.extend({"id": f"document:{row.id}", "kind": "invoice", "label": "Reviewed original invoice",
                  "sha256": row.sha256, "review_state": "verified", "facts": {}} for row in originals)
    files.append({"id": f"invoice:{invoice.id}", "kind": "ledger", "label": "Saved invoice ledger", "review_state": "verified",
                  "facts": {"invoice_number": invoice.number, "currency": invoice.currency, "total_minor": invoice.total_minor,
                            "po_reference": invoice.po_reference, "po_total_minor": invoice.po_total_minor}})
    if invoice.po_reference and invoice.po_total_minor is not None:
        files.append({"id": f"saved-po:{invoice.id}", "kind": "recorded_po", "label": "Saved PO fields on invoice",
                      "review_state": "recorded", "facts": {"reference": invoice.po_reference, "currency": invoice.currency,
                                                           "total_minor": invoice.po_total_minor}})
    sources = [{"id": row.id, "channel": row.channel, "reference": row.reference, "category": row.category,
                "assertion": row.assertion, "received_at": row.received_at}
               for row in db.scalars(select(DisputeSource).where(DisputeSource.case_id == case.id)
                                     .order_by(DisputeSource.received_at, DisputeSource.id))]
    findings = investigate(invoice, files)
    missing = [kind for kind in REQUIRED if not any(row["kind"] == kind and row["review_state"] == "verified" for row in files)]
    compliance_missing = [kind for kind in ("registration", "agreement")
                          if not any(row["kind"] == kind and row["review_state"] == "verified" for row in files)]
    balance = invoice.total_minor - invoice.paid_minor
    if not balance:
        recommendation = "Confirm the cleared ledger balance and retain the dispute history."
    elif missing:
        recommendation = "Collect and review the missing documents before proposing corrective action."
    elif any(item["code"] in ("po_difference", "po_reference_conflict", "conflicting_records",
                              "currency_mismatch", "delivery_disputed", "delivery_reference_conflict") for item in findings):
        recommendation = "Reconcile the conflicting evidence with the buyer and record the agreed correction."
    else:
        recommendation = "Seek an operational resolution. If unresolved, prepare a report for qualified review."
    return {
        "rule_version": "phase6.1", "case_id": case.id, "status": case.status,
        "supplier": db.get(Organization, case.organization_id).name, "buyer": db.get(Buyer, invoice.buyer_id).name,
        "invoice": {"id": invoice.id, "number": invoice.number, "issue_date": invoice.issue_date.isoformat(),
                    "due_date": invoice.due_date.isoformat() if invoice.due_date else None, "currency": invoice.currency,
                    "total_minor": invoice.total_minor, "paid_minor": invoice.paid_minor, "balance_minor": balance},
        "allocations": funds(db, invoice), "sources": sources, "evidence": files, "findings": findings,
        "missing": missing, "compliance_missing": compliance_missing, "recommendation": recommendation,
        "compliance": compliance_review(invoice, files, findings, today(db, case.organization_id)),
    }

