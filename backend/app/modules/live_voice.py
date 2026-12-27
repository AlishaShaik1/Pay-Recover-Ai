"""Manual carrier calls and authenticated result retrieval through Sarvam Samvaad."""

import logging
from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.db import Session, now, processing_workspace
from app.modules.automation.application import enqueue
from app.modules.collections_service import lock_invoice, reminder_block
from app.modules.collections_models import CollectionsPolicy
from app.modules.identity.models import Organization
from app.modules.identity.phone import Phone
from app.modules.identity.router import Db, Workspace
from app.modules.receivables.invoice_models import Invoice
from app.modules.receivables.models import Buyer
from app.modules.receivables.phase2 import money, today
from app.modules.sarvam_voice import IDENTIFIER, ProviderError, configuration, get_attempt, get_transcript, start_attempt
from app.modules.voice_models import VoiceSession
from app.modules.voice_service import FOLLOWUP_HANDLER, finish, lock_voice_queue, make_summary

router = APIRouter(prefix="/voice/live")
logger = logging.getLogger("uvicorn.error")
IN_FLIGHT = ("submitting", "queued", "ringing", "connected", "finalizing", "uncertain")
SARVAM = "sarvam"


class DialInput(BaseModel):
    request_id: UUID
    authorized: bool
    phone: Phone


class RecoverCall(BaseModel):
    execution_id: str = Field(pattern=f"^{IDENTIFIER}$")


def admin_only(member):
    if member.role not in {"owner", "admin"}:
        raise HTTPException(403, "Only a workspace owner or admin can manage live calls")


def invoice_buyer(db, org, invoice_id):
    pair = db.execute(select(Invoice, Buyer).join(
        Buyer, (Buyer.id == Invoice.buyer_id) & (Buyer.organization_id == Invoice.organization_id),
    ).where(Invoice.organization_id == org, Invoice.id == str(invoice_id))).one_or_none()
    if pair is None:
        raise HTTPException(404, "Invoice not found")
    return pair


def current_call(db, invoice, buyer):
    return db.scalar(select(VoiceSession).join(
        Invoice, (Invoice.id == VoiceSession.invoice_id) & (Invoice.organization_id == VoiceSession.organization_id),
    ).where(VoiceSession.organization_id == invoice.organization_id, VoiceSession.mode == "live",
            VoiceSession.status.in_(IN_FLIGHT),
            ((VoiceSession.scenario == SARVAM) | (VoiceSession.expires_at > now())),
            Invoice.buyer_id == buyer.id).limit(1))


def ineligible(db, invoice, buyer):
    if not buyer.phone:
        return "Add the buyer’s contact phone in Buyers first."
    day = today(db, invoice.organization_id)
    if not invoice.due_date or invoice.due_date >= day:
        return "This invoice is not overdue."
    if invoice.paid_minor >= invoice.total_minor:
        return "This invoice has been paid."
    # Use the same dispute, reconciliation and confirmed-promise exclusions as other reminders.
    policy = CollectionsPolicy(enabled=True, first_after=1, contact_cap=2, delivery_mode="portal")
    return reminder_block(db, invoice, policy, day)


def call_view(session):
    return {"id": session.id, "status": session.status, "outcome": session.outcome, "phone": session.dialed_phone,
            "provider_execution_id": session.provider_execution_id}


@router.get("/invoices/{invoice_id}")
def preview_call(invoice_id: UUID, db: Db, member: Workspace):
    admin_only(member)
    invoice, buyer = invoice_buyer(db, member.organization_id, invoice_id)
    active = current_call(db, invoice, buyer)
    reason = ("A call for this buyer is already active or requires verification." if active else ineligible(db, invoice, buyer))
    config = configuration()
    if not config:
        reason = "Configure the Sarvam Voice Agent and outbound phone number first."
    elif config.payrecover_workspace != member.organization_id:
        reason = "Enable Sarvam for this workspace using the PayRecover Workspace ID."
    return {"buyer": buyer.name, "phone": buyer.phone, "reason": reason, "active": call_view(active) if active else None}


@router.post("/invoices/{invoice_id}", status_code=202)
def dial(invoice_id: UUID, body: DialInput, db: Db, member: Workspace):
    admin_only(member)
    if not body.authorized:
        raise HTTPException(422, "Confirm that you’re authorized to call and save a transcript.")
    config = configuration()
    if not config:
        raise HTTPException(503, "Live calling is awaiting Sarvam Voice Agents configuration.")
    org = member.organization_id
    if config.payrecover_workspace != org:
        raise HTTPException(403, "Live calling is disabled for this workspace.")
    lock_voice_queue(db, org)
    invoice, buyer = invoice_buyer(db, org, invoice_id)
    previous = db.get(VoiceSession, str(body.request_id))
    if previous:
        if (previous.organization_id == org and previous.invoice_id == invoice.id and previous.mode == "live"
                and previous.dialed_phone == body.phone):
            return call_view(previous)
        raise HTTPException(409, "This call request ID has already been used.")
    invoice = lock_invoice(db, org, invoice.id)
    db.refresh(buyer)
    if buyer.phone != body.phone:
        raise HTTPException(409, "The buyer’s contact number changed. Reopen the call panel to review it.")
    if reason := ineligible(db, invoice, buyer):
        raise HTTPException(409, reason)
    if current_call(db, invoice, buyer):
        raise HTTPException(409, "There is already an active or unverified call for this buyer.")
    stamp = now()
    session = VoiceSession(id=str(body.request_id), organization_id=org, user_id=member.user_id, invoice_id=invoice.id,
                           mode="live", status="submitting", audio_consent=False, expires_at=stamp + 1800,
                           next_at=stamp + 30, dialed_phone=buyer.phone, provider_agent_id=config.agent, scenario=SARVAM)
    db.add(session)
    variables = {"payrecover_call_id": session.id, "supplier_name": db.get(Organization, org).name,
                 "buyer_name": buyer.name, "invoice_number": invoice.number,
                 "invoice_due_date": invoice.due_date.isoformat(), "invoice_currency": invoice.currency,
                 "outstanding_amount": money(invoice.total_minor - invoice.paid_minor)}
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This call request ID has already been used.") from None
    try:
        session.provider_execution_id = start_attempt(config, buyer.phone, variables)
        session.status, session.next_at = "queued", now()
    except ProviderError as error:
        if error.rejected:
            finish(session, "failed", str(error), now())
        else:
            session.status, session.outcome = "uncertain", "provider_acceptance_unverified"
    db.commit()
    logger.log(logging.INFO if session.status == "queued" else logging.WARNING,
               "Sarvam submission call_id=%s execution_id=%s status=%s outcome=%s",
               session.id, session.provider_execution_id, session.status, session.outcome)
    return call_view(session)


@router.post("/calls/{call_id}/recover")
def recover_call(call_id: UUID, body: RecoverCall, db: Db, member: Workspace):
    admin_only(member)
    config = configuration()
    if not config:
        raise HTTPException(503, "Configure Sarvam before retrieving the call.")
    if config.payrecover_workspace != member.organization_id:
        raise HTTPException(403, "Live calling is disabled for this workspace.")
    session = db.scalar(select(VoiceSession).where(
        VoiceSession.id == str(call_id), VoiceSession.organization_id == member.organization_id,
        VoiceSession.mode == "live", VoiceSession.scenario == SARVAM, VoiceSession.status == "uncertain",
        VoiceSession.provider_execution_id.is_(None),
    ))
    if not session:
        raise HTTPException(404, "Unverified call not found.")
    execution_id = body.execution_id
    try:
        attempt = get_attempt(config, session.provider_agent_id, execution_id, session.dialed_phone,
                              session.created_at, now(), correlation=session.id)
    except ProviderError as error:
        raise HTTPException(502, str(error)) from None
    if not attempt:
        raise HTTPException(409, "Sarvam’s attempt could not be matched to this call.")
    try:
        changed = db.execute(update(VoiceSession).where(VoiceSession.id == session.id, VoiceSession.status == "uncertain",
                                                VoiceSession.provider_execution_id.is_(None))
                             .values(provider_execution_id=execution_id, status="queued", outcome=None,
                                     next_at=now(), expires_at=now() + 1800, version=VoiceSession.version + 1)).rowcount
        if not changed:
            raise HTTPException(409, "The call is already being tracked.")
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This provider execution already belongs to a call.") from None
    return call_view(session)


def advance_live_calls():
    config = configuration()
    if not config:
        return
    with processing_workspace(config.payrecover_workspace):
        stamp = now()
        scope = (VoiceSession.organization_id == config.payrecover_workspace,
                 VoiceSession.mode == "live", VoiceSession.scenario == SARVAM)
        with Session.begin() as db:
            db.execute(update(VoiceSession).where(*scope, VoiceSession.status == "submitting",
                       VoiceSession.next_at <= stamp).values(status="uncertain", outcome="provider_acceptance_unverified"))
            ids = list(db.scalars(select(VoiceSession.id).where(
                *scope, VoiceSession.provider_execution_id.is_not(None),
                VoiceSession.status.in_(IN_FLIGHT), VoiceSession.next_at <= stamp,
            ).order_by(VoiceSession.next_at).limit(4)))
        for call_id in ids:
            poll_call(call_id, stamp, config)


def poll_call(call_id, stamp, config):
    with Session.begin() as db:
        claimed = db.execute(update(VoiceSession).where(
            VoiceSession.id == call_id, VoiceSession.next_at <= stamp, VoiceSession.status.in_(IN_FLIGHT),
        ).values(next_at=stamp + 45, version=VoiceSession.version + 1)
          .returning(VoiceSession.provider_execution_id, VoiceSession.version, VoiceSession.provider_agent_id,
                     VoiceSession.dialed_phone, VoiceSession.created_at)).one_or_none()
    if not claimed:
        return
    attempt_id, version, agent, phone, created_at = claimed
    result, transcript = None, []
    try:
        result = get_attempt(config, agent, attempt_id, phone, created_at, stamp)
        if result and result.get("connectivity_status") == "connected" and result.get("end_datetime"):
            transcript = get_transcript(config, agent, result.get("interaction_id"), stamp)
    except ProviderError:
        pass
    with Session.begin() as db:
        session = db.scalar(select(VoiceSession).where(VoiceSession.id == call_id, VoiceSession.version == version))
        if not session:
            return
        previous = (session.status, session.outcome)
        status = result.get("connectivity_status") if result else None
        if status in ("busy", "no_answer", "failed"):
            finish(session, "failed", status, stamp)
        elif status == "connected" and result.get("end_datetime") and (transcript or result.get("num_messages") == 0):
            complete_call(db, session, transcript, result, stamp)
        elif session.expires_at <= stamp:
            session.status, session.outcome, session.next_at = "uncertain", "provider_result_pending", stamp + 120
        else:
            if status == "connected":
                session.status = "finalizing" if result.get("end_datetime") else "connected"
            session.next_at = stamp + 30
        current = (session.status, session.outcome)
    if current != previous:
        logger.log(logging.WARNING if current[0] in {"failed", "uncertain"} else logging.INFO,
                   "Sarvam call call_id=%s attempt_id=%s status=%s outcome=%s", call_id, attempt_id, *current)


def complete_call(db, session, transcript, result, stamp):
    session.transcript = transcript
    voicemail = any("voicemail" in str(result.get(key, "")).lower() for key in ("failure_reason", "end_reason", "ended_by"))
    finish(session, "completed", "voicemail" if voicemail else "call_completed", stamp)
    invoice = db.get(Invoice, session.invoice_id)
    if invoice and transcript and not voicemail:
        org = db.get(Organization, session.organization_id)
        call_day = datetime.fromtimestamp(session.created_at, ZoneInfo(org.timezone)).date()
        session.summary = make_summary(session, invoice.currency, invoice.total_minor - invoice.paid_minor,
                                       call_day, "needs_review")
        if session.summary["intents"]:
            job = enqueue(db, session.organization_id, session.user_id, handler=FOLLOWUP_HANDLER, commit=False)
            session.followup_job_id = job.id
