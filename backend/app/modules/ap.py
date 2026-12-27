from hashlib import sha256
from typing import Annotated, Literal, TypedDict
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.db import Session, new_id, now
from app.modules.ap_connector import test_portal
from app.modules.ap_models import AgentRun, Approval, Dispute, Operation, PortalConnection, Submission, Workflow
from app.modules.ap_transports import LAB_MODES, LabConfigurationError, PortalRejected, PortalUnavailable, lab_connector
from app.modules.automation.models import Delivery, Event, Job, ProcessedEvent
from app.modules.buyer_access import BuyerAccess, require_active_buyer
from app.modules.identity.router import Db, Workspace
from app.modules.receivables.invoice_models import Allocation, Document, Invoice, RecoveryCase
from app.modules.receivables.invoice_pdf import render_invoice_pdf
from app.modules.receivables.models import Buyer
from app.modules.receivables.object_storage import StorageUnavailable, read_document, store_document
from app.modules.receivables.router import Editor

router = APIRouter(prefix="/ap")
HANDLER = "ap_workflow"


class State(TypedDict):
    has_document: bool
    paid: bool
    allocations_match: bool
    invoice_status: str
    recovery_case_id: str | None
    payment_candidates: list[str]
    branch: str
    decision: str


graph_builder = (
    StateGraph(State)
    .add_node("validate", lambda state: {"branch": "needs_correction" if (
        state["paid"] or not state["has_document"] or not state["allocations_match"])
                                        else "awaiting_approval"})
    .add_node("correction", lambda state: {"branch": "needs_correction"})
    .add_node("proposal", lambda state: {"branch": "awaiting_approval"})
    .add_edge(START, "validate")
    .add_conditional_edges("validate", lambda state: state["branch"],
                           {"needs_correction": "correction", "awaiting_approval": "proposal"})
    .add_edge("correction", END)
)
graph = graph_builder.add_edge("proposal", END).compile()


def wait_for_decision(state: State):
    return {"decision": interrupt({"branch": state["branch"]})}


def invoke_supervisor(db, workflow, inputs=None, decision=None):
    engine = db.get_bind()
    if engine.dialect.name != "postgresql":
        return graph.invoke(inputs, config={"recursion_limit": 8}) if inputs is not None else None

    from langgraph.checkpoint.postgres import PostgresSaver

    # Share the workflow transaction and its transaction-local workspace.
    raw = db.connection().connection.driver_connection
    saver = PostgresSaver(raw)
    native = (StateGraph(State)
              .add_node("evaluate", lambda state: graph.invoke(state, config={"recursion_limit": 8}))
              .add_node("wait_for_review", wait_for_decision)
              .add_edge(START, "evaluate")
              .add_conditional_edges("evaluate", lambda state: state["branch"],
                                     {"needs_correction": END, "awaiting_approval": "wait_for_review"})
              .add_edge("wait_for_review", END).compile(checkpointer=saver))
    config = {"configurable": {"thread_id": f"{workflow.organization_id}:{workflow.id}:{workflow.version}"},
              "recursion_limit": 8}
    state = native.get_state(config)
    if inputs is not None:
        return state.values if state.values.get("branch") else native.invoke(inputs, config=config)
    if state.next and not state.values.get("decision"):
        native.invoke(Command(resume=decision), config=config)
    return None


def scoped(db, member, workflow_id):
    workflow = db.scalar(select(Workflow).where(Workflow.id == str(workflow_id),
                                                Workflow.organization_id == member.organization_id))
    if workflow is None:
        raise HTTPException(404, "Workflow not found")
    return workflow


def snapshot(db, workflow):
    invoice = db.get(Invoice, workflow.invoice_id)
    source = db.scalar(select(Document).where(
        Document.organization_id == workflow.organization_id, Document.invoice_id == invoice.id,
        Document.status == "reviewed",
    ).order_by(Document.id).limit(1))
    proposal = {"number": invoice.number, "currency": invoice.currency, "total_minor": invoice.total_minor,
                "paid_minor": invoice.paid_minor, "buyer_id": invoice.buyer_id,
                "document_id": source.id if source else None, "sha256": source.sha256 if source else None}
    return proposal, source


def advance(db, workflow, status, agent):
    workflow.status = status
    workflow.updated_at = now()
    db.add(AgentRun(workflow_id=workflow.id, agent=agent, outcome=status))


def current_approval(db, workflow):
    return db.scalar(select(Approval).where(Approval.workflow_id == workflow.id, Approval.version == workflow.version))


def workflow_inputs(db, workflow, proposal, source):
    from app.modules.collections_service import payment_references
    from app.modules.receivables.phase2 import invoice_view, today

    invoice = db.get(Invoice, workflow.invoice_id)
    status = invoice_view(invoice, today(db, workflow.organization_id))["status"]
    case_id = db.scalar(select(RecoveryCase.id).where(RecoveryCase.organization_id == workflow.organization_id,
                                                      RecoveryCase.invoice_id == invoice.id))
    allocated = db.scalar(select(func.coalesce(func.sum(Allocation.amount_minor), 0)).where(
        Allocation.organization_id == workflow.organization_id, Allocation.invoice_id == invoice.id,
        Allocation.is_active(),
    ))
    return {"has_document": source is not None, "invoice_status": status, "recovery_case_id": case_id,
            "paid": status == "paid", "allocations_match": allocated == proposal["paid_minor"],
            "payment_candidates": payment_references(db, invoice) if status != "paid" else []}


def enqueue_ap(db, workflow, user_id):
    from app.modules.automation.application import enqueue
    job = enqueue(db, workflow.organization_id, user_id, handler=HANDLER, commit=False)
    workflow.checkpoint = {**workflow.checkpoint, "job_id": job.id}


def queue_workflow(db, invoice, user_id, checkpoint):
    workflow = Workflow(organization_id=invoice.organization_id, invoice_id=invoice.id,
                        requested_by=user_id, version=1, status="queued", checkpoint=checkpoint)
    db.add(workflow)
    db.flush()
    enqueue_ap(db, workflow, user_id)
    return workflow


def prepare_saved_invoice(db, invoice, user_id):
    try:
        require_active_buyer(db, invoice.organization_id, invoice.buyer_id)
    except HTTPException as error:
        if error.status_code != 409:
            raise
        return None
    # The invoice and its preparation job commit together. Delivery requires a later approval.
    return queue_workflow(db, invoice, user_id, {"mode": "buyer_portal", "prepare_on_save": True})


def ensure_invoice_document(db, workflow, invoice):
    if snapshot(db, workflow)[1] is not None:
        return
    contents = render_invoice_pdf(db, invoice)
    checksum = sha256(contents).hexdigest()
    store_document(invoice.organization_id, checksum, contents)
    db.add(Document(organization_id=invoice.organization_id, job_id=workflow.checkpoint["job_id"],
                    invoice_id=invoice.id, sha256=checksum, contents=b"", media_type="application/pdf",
                    status="reviewed", extraction={"generated_from_invoice": True}))
    db.flush()


def record_connection(db, org, mode, instance_id):
    query = update(PortalConnection).where(PortalConnection.organization_id == org, PortalConnection.mode == mode)
    values = {"instance_id": instance_id, "checked_at": now()}
    if not db.execute(query.values(**values)).rowcount:
        try:
            with db.begin_nested():
                db.add(PortalConnection(organization_id=org, mode=mode, **values))
        except IntegrityError:
            db.execute(query.values(**values))


@router.post("/workflows/{invoice_id}", status_code=202)
def start(invoice_id: UUID, db: Db, member: Editor,
          mode: Literal["buyer_portal", "lab_rest", "lab_browser"] = "buyer_portal"):
    invoice = db.scalar(select(Invoice).where(Invoice.id == str(invoice_id),
                                              Invoice.organization_id == member.organization_id))
    if invoice is None:
        raise HTTPException(404, "Invoice not found")
    if invoice.paid_minor >= invoice.total_minor:
        raise HTTPException(409, "This invoice has no outstanding balance")
    access = db.get(BuyerAccess, invoice.buyer_id)
    if mode == "buyer_portal" and (access is None or access.user_id is None):
        raise HTTPException(409, "The buyer must activate their Buyer Portal account before you can submit an invoice.")
    query = select(Workflow).where(Workflow.organization_id == member.organization_id, Workflow.invoice_id == invoice.id)
    existing = db.scalar(query)
    if existing:
        if existing.checkpoint.get("mode") != mode:
            raise HTTPException(409, "This invoice already has a workflow for a different portal.")
        return {"id": existing.id, "status": existing.status}
    checkpoint = {"mode": mode}
    if mode in LAB_MODES:
        try:
            checkpoint["portal_instance"] = lab_connector(mode).health(member.organization_id)
        except (PortalUnavailable, PortalRejected) as error:
            raise HTTPException(503, str(error)) from error
    try:
        workflow = queue_workflow(db, invoice, member.user_id, checkpoint)
        if mode in LAB_MODES:
            record_connection(db, member.organization_id, mode, checkpoint["portal_instance"])
        ensure_invoice_document(db, workflow, invoice)
        db.commit()
    except StorageUnavailable as error:
        raise HTTPException(503, str(error)) from error
    except IntegrityError:
        db.rollback()
        existing = db.scalar(query)
        if not existing:
            raise
        if existing.checkpoint.get("mode") != mode:
            raise HTTPException(409, "This invoice already has a workflow for a different portal.") from None
        return {"id": existing.id, "status": existing.status}
    return {"id": workflow.id, "status": workflow.status}


class Decision(BaseModel):
    version: int
    decision: Literal["approve", "reject"]


@router.post("/workflows/{workflow_id}/decision", status_code=202)
def decide(workflow_id: UUID, body: Decision, db: Db, member: Editor):
    workflow = scoped(db, member, workflow_id)
    if workflow.checkpoint.get("mode") not in ("buyer_portal", *LAB_MODES):
        raise HTTPException(409, "This historical test workflow is read-only")
    locked = db.execute(update(Workflow).where(Workflow.id == workflow.id, Workflow.version == body.version,
                                                Workflow.status == "awaiting_approval")
                        .values(updated_at=Workflow.updated_at)).rowcount
    if not locked:
        raise HTTPException(409, "Approval is stale. Refresh and request a new review.")
    db.refresh(workflow)
    approval = current_approval(db, workflow)
    if (workflow.version != body.version or workflow.status != "awaiting_approval" or approval is None
            or approval.expires_at <= now() or snapshot(db, workflow)[0] != approval.proposal):
        raise HTTPException(409, "Approval is stale. Refresh and request a new review.")
    claimed = db.execute(update(Approval).where(Approval.id == approval.id, Approval.decision.is_(None),
                                                 Approval.expires_at > now())
                         .values(decision=body.decision, decided_by=member.user_id, decided_at=now())).rowcount
    if not claimed:
        raise HTTPException(409, "This proposal was already decided")
    if body.decision == "approve":
        db.add(Operation(approval_id=approval.id, status="queued"))
        advance(db, workflow, "approved", "A01")
        enqueue_ap(db, workflow, member.user_id)
    else:
        invoke_supervisor(db, workflow, decision="reject")
        advance(db, workflow, "approval_rejected", "A01")
    db.commit()
    return {"status": workflow.status}


@router.post("/workflows/{workflow_id}/retry", status_code=202)
def retry(workflow_id: UUID, db: Db, member: Editor):
    workflow = scoped(db, member, workflow_id)
    if workflow.checkpoint.get("mode") not in ("buyer_portal", *LAB_MODES):
        raise HTTPException(409, "This historical test workflow is read-only")
    approval = current_approval(db, workflow)
    eligible = workflow.status in {"needs_correction", "approval_rejected", "approval_invalid", "failed"}
    eligible |= (workflow.status == "awaiting_approval" and approval is not None and
                 (approval.expires_at <= now() or snapshot(db, workflow)[0] != approval.proposal))
    if not eligible:
        raise HTTPException(409, "This workflow cannot be retried in its current state")
    claimed = db.execute(update(Workflow).where(Workflow.id == workflow.id, Workflow.version == workflow.version,
                                                 Workflow.status == workflow.status)
                         .values(version=workflow.version + 1, status="queued")).rowcount
    if not claimed:
        raise HTTPException(409, "Workflow changed. Refresh and try again.")
    enqueue_ap(db, workflow, member.user_id)
    db.commit()
    return {"status": workflow.status}


def process_delivery(event_id):
    lab_upload = None
    with Session() as db, db.begin():
        event = db.get(Event, event_id)
        job = db.get(Job, event.job_id)
        delivery = db.get(Delivery, (event_id, HANDLER))
        if delivery.completed_at is not None:
            return False
        claimed = db.execute(update(Delivery).where(Delivery.event_id == event_id, Delivery.handler == HANDLER,
                                                     Delivery.completed_at.is_(None))
                             .values(completed_at=now())).rowcount
        if not claimed:
            return False
        workflow = db.scalar(select(Workflow).where(Workflow.organization_id == job.organization_id,
                                                     Workflow.checkpoint["job_id"].as_string() == job.id))
        if workflow is not None and workflow.checkpoint.get("mode") not in ("buyer_portal", *LAB_MODES):
            workflow = None
        if workflow is not None and workflow.status == "queued":
            if workflow.checkpoint.get("prepare_on_save"):
                invoice = db.get(Invoice, workflow.invoice_id)
                try:
                    require_active_buyer(db, workflow.organization_id, invoice.buyer_id)
                    if invoice.paid_minor < invoice.total_minor:
                        ensure_invoice_document(db, workflow, invoice)
                except (HTTPException, StorageUnavailable) as error:
                    workflow.checkpoint = {**workflow.checkpoint, "portal_error": str(
                        error.detail if isinstance(error, HTTPException) else error)}
                    advance(db, workflow, "failed", "A03")
                    job.status = "failed"
                    job.completed_at = now()
                    db.add(ProcessedEvent(event_id=event_id, handler=HANDLER))
                    return True
                workflow.checkpoint = {key: value for key, value in workflow.checkpoint.items()
                                       if key not in {"prepare_on_save", "portal_error"}}
            proposal, source = snapshot(db, workflow)
            state = invoke_supervisor(db, workflow, inputs=workflow_inputs(db, workflow, proposal, source))
            state.pop("__interrupt__", None)
            workflow.checkpoint = {**workflow.checkpoint, "state": state}
            for agent, outcome in (("A02", "document_verified" if source else "document_missing"),
                                   ("A05", state["invoice_status"]),
                                   ("A09", "allocation_checked" if state["allocations_match"] else "review_needed")):
                db.add(AgentRun(workflow_id=workflow.id, agent=agent, outcome=outcome))
            advance(db, workflow, state["branch"], "A01")
            if state["branch"] == "awaiting_approval":
                db.add(Approval(workflow_id=workflow.id, version=workflow.version, proposal=proposal,
                                expires_at=now() + 86400))
                db.add(AgentRun(workflow_id=workflow.id, agent="A03", outcome="proposed"))
        elif workflow is not None and workflow.status == "approved":
            invoke_supervisor(db, workflow, decision="approve")
            lab_upload = submit(db, workflow)
        job.status = "failed" if workflow is not None and workflow.status == "failed" else "succeeded"
        job.completed_at = now()
        db.add(ProcessedEvent(event_id=event_id, handler=HANDLER))
    if lab_upload:
        perform_lab_upload(lab_upload)
    return True


def submit(db, workflow):
    approval = current_approval(db, workflow)
    db.execute(update(Invoice).where(Invoice.id == workflow.invoice_id,
                                    Invoice.organization_id == workflow.organization_id)
               .values(total_minor=Invoice.total_minor))
    proposal, source = snapshot(db, workflow)
    if workflow.checkpoint.get("mode") == "buyer_portal":
        access = db.get(BuyerAccess, proposal["buyer_id"])
        if access is None or access.user_id is None:
            advance(db, workflow, "failed", "A03")
            return
    if (approval is None or approval.decision != "approve" or approval.expires_at <= now()
            or approval.proposal != proposal or source is None):
        advance(db, workflow, "approval_invalid", "A03")
        return
    fence = new_id()
    operation_id = db.execute(update(Operation).where(Operation.approval_id == approval.id,
                                                       Operation.status == "queued")
                              .values(status="running", fence=fence, lease_until=now() + 60)
                              .returning(Operation.id)).scalar_one_or_none()
    if operation_id is None:
        advance(db, workflow, "needs_verification", "A03")
        return
    operation = db.get(Operation, operation_id)
    try:
        contents = read_document(source.organization_id, source.sha256, source.contents)
    except StorageUnavailable:
        operation.status = "failed"
        advance(db, workflow, "failed", "A03")
        return
    mode = workflow.checkpoint.get("mode")
    if mode in LAB_MODES:
        advance(db, workflow, "submitting", "A03")
        return (workflow.id, workflow.organization_id, mode, workflow.checkpoint["portal_instance"],
                operation.id, fence, operation.lease_until, contents, source.media_type)
    test_portal.submit(db, workflow, operation, contents, source.media_type)
    db.execute(update(Operation).where(Operation.id == operation_id, Operation.fence == fence)
               .values(status="completed", lease_until=None))
    advance(db, workflow, "submitted", "A03")


def save_lab_receipt(db, workflow, operation, receipt, contents, media_type):
    db.add(Submission(workflow_id=workflow.id, operation_id=operation.id, external_reference=receipt.reference,
                      status=receipt.status, submitted_at=receipt.submitted_at, reviewed_at=receipt.reviewed_at,
                      contents=contents, media_type=media_type))
    operation.status = "completed"
    operation.lease_until = None
    workflow.checkpoint = {**workflow.checkpoint, "portal_error": None}
    advance(db, workflow, "submitted", "A03")


def perform_lab_upload(upload):
    workflow_id, org, mode, instance, operation_id, fence, deadline, contents, media_type = upload
    status = error_message = None
    try:
        receipt = lab_connector(mode, org, instance).submit(org, operation_id, deadline, contents, media_type)
    except PortalRejected as error:
        status, error_message = "failed", str(error)
    except PortalUnavailable as error:
        status, error_message = "needs_verification", str(error)
    with Session() as db, db.begin():
        locked = db.execute(update(Workflow).where(Workflow.id == workflow_id, Workflow.status == "submitting")
                            .values(updated_at=now())).rowcount
        if not locked:
            return
        operation = db.get(Operation, operation_id)
        if operation.fence != fence or operation.status != "running":
            return
        workflow = db.get(Workflow, workflow_id)
        if status:
            if status == "failed":
                operation.status, operation.lease_until = "failed", None
            workflow.checkpoint = {**workflow.checkpoint, "portal_error": error_message}
            advance(db, workflow, status, "A03")
        else:
            save_lab_receipt(db, workflow, operation, receipt, contents, media_type)


def poll_labs():
    with Session() as db, db.begin():
        expired = db.scalars(select(Workflow).join(Approval, (Approval.workflow_id == Workflow.id)
                                                    & (Approval.version == Workflow.version)).join(Operation)
                             .where(Workflow.status == "submitting", Operation.status == "running",
                                    Operation.lease_until <= now()).with_for_update(of=Workflow)).all()
        for workflow in expired:
            advance(db, workflow, "needs_verification", "A04")
        pending = db.execute(select(Workflow.id, Workflow.organization_id, Workflow.checkpoint, Submission.operation_id)
                             .join(Submission).where(Workflow.status == "submitted", Submission.status == "pending",
                                                     Submission.external_reference.is_not(None))
                             .order_by(Submission.last_polled_at.asc().nulls_first(), Submission.id).limit(5)).all()
    for workflow_id, org, checkpoint, operation_id in pending:
        receipt = None
        try:
            receipt = lab_connector(checkpoint["mode"], org, checkpoint.get("portal_instance")).lookup(org, operation_id)
            error_message = None if receipt else "The lab could not find the saved receipt."
        except (PortalRejected, PortalUnavailable) as error:
            error_message = str(error)
        with Session() as db, db.begin():
            row = db.scalar(select(Submission).where(Submission.workflow_id == workflow_id, Submission.status == "pending")
                            .with_for_update())
            if not row:
                continue
            row.last_polled_at = now()
            workflow = db.get(Workflow, workflow_id)
            if receipt and row.external_reference != receipt.reference:
                error_message = "The lab returned a different external reference."
            elif receipt:
                row.status, row.reviewed_at = receipt.status, receipt.reviewed_at
            workflow.checkpoint = {**workflow.checkpoint, "portal_error": error_message}


def track_portals():
    poll_labs()
    with Session() as db, db.begin():
        changed = db.execute(select(Workflow, Submission).join(Submission, Submission.workflow_id == Workflow.id)
                             .where(Workflow.status == "submitted", Submission.status.in_(("accepted", "rejected")))
                             .limit(50)).all()
        for workflow, receipt in changed:
            claimed = db.execute(update(Workflow).where(Workflow.id == workflow.id, Workflow.status == "submitted")
                                 .values(status=receipt.status, updated_at=now())).rowcount
            if not claimed:
                continue
            advance(db, workflow, receipt.status, "A04")
            if receipt.status == "rejected":
                db.add(Dispute(workflow_id=workflow.id, reason="The receiving portal rejected the invoice."))


@router.post("/workflows/{workflow_id}/verify")
def verify_outcome(workflow_id: UUID, db: Db, member: Editor):
    workflow = scoped(db, member, workflow_id)
    claimed = db.execute(update(Workflow).where(Workflow.id == workflow.id, Workflow.status == "needs_verification")
                         .values(updated_at=now())).rowcount
    if not claimed:
        raise HTTPException(409, "Workflow does not have an uncertain outcome")
    approval = current_approval(db, workflow)
    operation = db.scalar(select(Operation).where(Operation.approval_id == approval.id)) if approval else None
    if operation is None or (operation.status == "running" and (operation.lease_until or 0) > now()):
        raise HTTPException(409, "Wait for the operation lease before verifying the outcome")
    mode = workflow.checkpoint.get("mode")
    if mode in LAB_MODES:
        try:
            remote = lab_connector(mode, workflow.organization_id, workflow.checkpoint.get("portal_instance")).lookup(
                workflow.organization_id, operation.id,
            )
        except (PortalUnavailable, PortalRejected) as error:
            raise HTTPException(503, "Outcome remains uncertain. " + str(error)) from error
        if remote:
            source = db.scalar(select(Document).where(Document.id == approval.proposal["document_id"],
                                                      Document.organization_id == workflow.organization_id,
                                                      Document.sha256 == approval.proposal["sha256"]))
            if not source:
                raise HTTPException(409, "The submitted document snapshot is unavailable")
            try:
                contents = read_document(source.organization_id, source.sha256, source.contents)
            except StorageUnavailable as error:
                raise HTTPException(503, str(error)) from error
            save_lab_receipt(db, workflow, operation, remote, contents, source.media_type)
            db.commit()
            return {"status": workflow.status}
        receipt = None
    else:
        receipt = test_portal.receipt(db, operation.id)
    operation.status = "completed" if receipt else "failed"
    operation.lease_until = None
    advance(db, workflow, "submitted" if receipt else "failed", "A04")
    db.commit()
    return {"status": workflow.status}


class PortalDecision(BaseModel):
    status: Literal["accepted", "rejected"]


@router.post("/test-portal/{workflow_id}/review")
def review_portal(workflow_id: UUID, body: PortalDecision, db: Db, member: Editor):
    workflow = scoped(db, member, workflow_id)
    mode = workflow.checkpoint.get("mode")
    if mode not in LAB_MODES:
        raise HTTPException(403, "Only the buyer can decide this invoice")
    receipt = db.scalar(select(Submission).where(Submission.workflow_id == workflow.id))
    if not receipt:
        raise HTTPException(409, "Wait for the lab receipt before reviewing")
    try:
        result = lab_connector(mode, workflow.organization_id, workflow.checkpoint.get("portal_instance")).review(
            workflow.organization_id, receipt.operation_id, body.status,
        )
    except (PortalRejected, PortalUnavailable) as error:
        raise HTTPException(503, str(error)) from error
    return {"status": result.status}


@router.get("/connections")
def connections(db: Db, member: Workspace):
    result = [{"mode": "buyer_portal", "status": "ready"}]
    for mode in LAB_MODES:
        previous = db.get(PortalConnection, (member.organization_id, mode))
        try:
            instance = lab_connector(mode).health(member.organization_id)
            status = "connection_changed" if previous and previous.instance_id != instance else "ready"
        except LabConfigurationError as error:
            status = error.status
        except PortalRejected:
            status = "authentication_failed"
        except PortalUnavailable:
            status = "unavailable"
        result.append({"mode": mode, "status": status, "last_used_at": previous.checked_at if previous else None})
    return result


@router.get("/submissions/{workflow_id}/file")
@router.get("/test-portal/{workflow_id}/file")
def portal_file(workflow_id: UUID, db: Db, member: Workspace):
    workflow = scoped(db, member, workflow_id)
    receipt = db.scalar(select(Submission).where(Submission.workflow_id == workflow.id))
    if receipt is None:
        raise HTTPException(404, "Receipt not found")
    return Response(receipt.contents, media_type=receipt.media_type,
                    headers={"Content-Disposition": "attachment; filename=test-portal-invoice",
                             "X-Content-Type-Options": "nosniff"})


@router.get("/submissions")
def submission_register(db: Db, member: Workspace,
                        status: Literal["pending", "accepted", "rejected"] | None = None,
                        search: Annotated[str, Query(max_length=120)] = "", offset: Annotated[int, Query(ge=0)] = 0):
    query = (select(Workflow.id, Submission.id, Submission.status, Submission.submitted_at,
                    Submission.reviewed_at, Invoice.number, Invoice.currency, Invoice.total_minor,
                    Buyer.name, Dispute.id.label("dispute_id"), Workflow.checkpoint["mode"].as_string(),
                    Submission.external_reference).select_from(Submission)
             .join(Workflow, Workflow.id == Submission.workflow_id)
             .join(Invoice, (Invoice.id == Workflow.invoice_id) & (Invoice.organization_id == Workflow.organization_id))
             .join(Buyer, (Buyer.id == Invoice.buyer_id) & (Buyer.organization_id == Invoice.organization_id))
             .outerjoin(Dispute, Dispute.workflow_id == Workflow.id)
             .where(Workflow.organization_id == member.organization_id,
                    Workflow.checkpoint["mode"].as_string().in_(("buyer_portal", *LAB_MODES))))
    if search := search.strip().lower():
        query = query.where(func.lower(Buyer.name).contains(search, autoescape=True) |
                            func.lower(Invoice.number).contains(search, autoescape=True) |
                            func.lower(Submission.id).contains(search, autoescape=True) |
                            func.lower(Submission.external_reference).contains(search, autoescape=True))
    counts = dict(db.execute(query.with_only_columns(Submission.status, func.count())
                             .group_by(Submission.status)).all())
    if status:
        query = query.where(Submission.status == status)
    rows = db.execute(query.order_by(Submission.submitted_at.desc(), Submission.id).offset(offset).limit(26)).all()
    return {"counts": counts, "items": [
        {"workflow_id": workflow_id, "receipt_id": receipt_id, "status": state, "submitted_at": submitted_at,
         "reviewed_at": reviewed_at, "number": number, "currency": currency, "total_minor": amount,
         "buyer": buyer, "dispute_id": dispute_id, "mode": mode, "external_reference": external_reference}
        for workflow_id, receipt_id, state, submitted_at, reviewed_at, number, currency, amount,
        buyer, dispute_id, mode, external_reference in rows[:25]
    ], "has_more": len(rows) > 25}


@router.get("/workflows")
def list_workflows(db: Db, member: Workspace, workflow_id: UUID | None = None):
    query = select(Workflow).where(Workflow.organization_id == member.organization_id)
    if workflow_id:
        query = query.where(Workflow.id == str(workflow_id))
    rows = db.scalars(query.order_by(Workflow.updated_at.desc(), Workflow.id).limit(50)).all()
    result = []
    for workflow in rows:
        approval = current_approval(db, workflow)
        receipt = db.scalar(select(Submission).where(Submission.workflow_id == workflow.id))
        dispute = db.scalar(select(Dispute).where(Dispute.workflow_id == workflow.id))
        trace = db.scalars(select(AgentRun).where(AgentRun.workflow_id == workflow.id)
                           .order_by(AgentRun.created_at, AgentRun.id)).all()
        result.append({"id": workflow.id, "invoice_id": workflow.invoice_id, "version": workflow.version,
                       "number": db.get(Invoice, workflow.invoice_id).number, "status": workflow.status,
                       "mode": workflow.checkpoint.get("mode", "test"),
                       "portal_error": workflow.checkpoint.get("portal_error"),
                       "updated_at": workflow.updated_at,
                       "approval": {"proposal": approval.proposal, "expires_at": approval.expires_at,
                                    "decision": approval.decision} if approval else None,
                       "receipt": {"id": receipt.id, "status": receipt.status, "submitted_at": receipt.submitted_at,
                                   "reviewed_at": receipt.reviewed_at, "external_reference": receipt.external_reference}
                       if receipt else None,
                       "dispute": {"id": dispute.id, "reason": dispute.reason} if dispute else None,
                       "trace": [{"id": run.id, "agent": run.agent, "outcome": run.outcome,
                                  "created_at": run.created_at} for run in trace]})
    return result
