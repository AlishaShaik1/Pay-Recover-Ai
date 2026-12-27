from base64 import b64encode
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import and_, func, or_, select, update
from starlette.concurrency import run_in_threadpool

from app.db import now
from app.modules.ap_models import Submission, Workflow
from app.modules.automation.application import enqueue
from app.modules.automation.models import Job
from app.modules.buyer_payments_models import BuyerPaymentRequest
from app.modules.buyer_portal import SignedIn, linked_buyer
from app.modules.collections_models import CollectionCase
from app.modules.identity.models import User
from app.modules.identity.router import Db, Workspace
from app.modules.receivables.invoice_models import Invoice, RecoveryCase
from app.modules.receivables.models import Buyer
from app.modules.receivables.phase2 import money, today
from app.modules.receivables.router import Editor
from app.modules.voice_models import VoiceSession
from app.modules.voice_service import (
    CALL_CAPACITY, CALL_LIFETIME, FOLLOWUP_HANDLER, MAX_TURNS, PENDING, QUEUE_CAPACITY, Simulation,
    answer, finish, invoice_context, lock_voice_queue, make_summary,
)
from app.modules import voice_speech as speech

router = APIRouter(prefix="/voice")
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=800)]
Offset = Annotated[int, Query(ge=0)]


class StartDemo(BaseModel):
    audio_consent: bool = False


class StartBuyer(StartDemo):
    invoice_id: UUID


class TextTurn(BaseModel):
    text: Text
    version: int = Field(ge=0)


class EndSession(BaseModel):
    share: bool = False


class Simulations(BaseModel):
    scenarios: list[Simulation] = Field(min_length=1, max_length=10)


def buyer_invoice_query(access):
    requested = select(BuyerPaymentRequest.id).where(
        BuyerPaymentRequest.organization_id == access.organization_id, BuyerPaymentRequest.invoice_id == Invoice.id,
    ).exists()
    submitted = select(Submission.id).join(Workflow, Workflow.id == Submission.workflow_id).where(
        Workflow.organization_id == access.organization_id, Workflow.invoice_id == Invoice.id,
        Workflow.checkpoint["mode"].as_string() == "buyer_portal",
    ).exists()
    return select(Invoice).where(
        Invoice.organization_id == access.organization_id, Invoice.buyer_id == access.buyer_id, or_(requested, submitted),
    )


def view(session, invoice=None, **extra):
    return {"id": session.id, "mode": session.mode, "status": session.status, "scenario": session.scenario,
            "created_at": session.created_at, "finished_at": session.finished_at, "version": session.version,
            "transcript": session.transcript, "summary": session.summary, "outcome": session.outcome,
            "audio_consent": session.audio_consent, "invoice_number": invoice.number if invoice else "DEMO-100",
            "callback_done_at": session.callback_done_at, **extra}


def browser_scope(db, session_id, user_id, member, buyer_id):
    query = select(VoiceSession).where(VoiceSession.id == str(session_id), VoiceSession.user_id == user_id)
    if buyer_id is None:
        session = db.scalar(query.where(VoiceSession.organization_id == member.organization_id,
                                        VoiceSession.mode == "demo"))
        invoice = None
    else:
        access = linked_buyer(db, buyer_id, db.get(User, user_id))
        session = db.scalar(query.where(VoiceSession.organization_id == access.organization_id,
                                        VoiceSession.mode == "buyer"))
        invoice = db.scalar(buyer_invoice_query(access).where(Invoice.id == session.invoice_id)) if session else None
        if invoice is None:
            raise HTTPException(404, "Voice session not found")
    if session is None:
        raise HTTPException(404, "Voice session not found")
    return session, invoice


def start_browser(db, user_id, org, mode, consent, invoice=None):
    lock_voice_queue(db, org)
    stamp = now()
    db.execute(update(VoiceSession).where(
        VoiceSession.user_id == user_id, VoiceSession.organization_id == org, VoiceSession.mode == mode,
        VoiceSession.status == "active",
    ).values(status="cancelled", outcome="replaced", finished_at=stamp, version=VoiceSession.version + 1))
    session = VoiceSession(user_id=user_id, organization_id=org, mode=mode, status="active",
                           audio_consent=consent, expires_at=stamp + CALL_LIFETIME, invoice_id=invoice.id if invoice else None)
    db.add(session)
    db.commit()
    return view(session, invoice)


@router.get("/config")
def config(member: Workspace):
    return {"speech_available": speech.speech_enabled(False), "call_capacity": CALL_CAPACITY}


@router.get("/buyer/{buyer_id}/invoices")
def buyer_invoices(buyer_id: UUID, db: Db, user: SignedIn, offset: Offset = 0):
    access = linked_buyer(db, buyer_id, user)
    invoices = db.scalars(buyer_invoice_query(access).order_by(Invoice.issue_date.desc(), Invoice.id)
                          .offset(offset).limit(51)).all()
    return {"speech_available": speech.speech_enabled(True), "has_more": len(invoices) > 50,
            "items": [{"id": row.id, "number": row.number, "currency": row.currency,
                       "outstanding": money(row.total_minor - row.paid_minor), "due_date": row.due_date}
                      for row in invoices[:50]]}


@router.post("/demo", status_code=201)
def start_demo(body: StartDemo, db: Db, member: Workspace):
    return start_browser(db, member.user_id, member.organization_id, "demo", body.audio_consent)


@router.post("/buyer/{buyer_id}", status_code=201)
def start_buyer(buyer_id: UUID, body: StartBuyer, db: Db, user: SignedIn):
    access = linked_buyer(db, buyer_id, user)
    invoice = db.scalar(buyer_invoice_query(access).where(Invoice.id == str(body.invoice_id)))
    if invoice is None:
        raise HTTPException(404, "Select an invoice shared with this buyer")
    return start_browser(db, user.id, access.organization_id, "buyer", body.audio_consent, invoice)


@router.get("/demo/{session_id}")
def demo_session(session_id: UUID, db: Db, member: Workspace):
    return view(*browser_scope(db, session_id, member.user_id, member, None))


@router.get("/buyer/{buyer_id}/{session_id}")
def buyer_session(buyer_id: UUID, session_id: UUID, db: Db, user: SignedIn):
    return view(*browser_scope(db, session_id, user.id, None, buyer_id))


def check_turn(session, version):
    if session.status != "active" or session.expires_at <= now():
        raise HTTPException(409, "This session has ended. Start a new one to continue.")
    if session.version != version:
        raise HTTPException(409, "This session changed. Reload it before continuing.")
    if len(session.transcript) >= 2 * MAX_TURNS:
        raise HTTPException(409, "This session reached its turn limit. End it to review the summary.")


def record_turn(db, session, invoice, text, version):
    check_turn(session, version)
    reply = answer(text, invoice)
    stamp = now()
    history = [*session.transcript, {"speaker": "caller", "text": text, "at": stamp},
               {"speaker": "assistant", "text": reply, "at": stamp}]
    changed = db.execute(update(VoiceSession).where(
        VoiceSession.id == session.id, VoiceSession.status == "active",
        VoiceSession.version == version, VoiceSession.expires_at > stamp,
    ).values(transcript=history, version=version + 1)).rowcount
    if not changed:
        raise HTTPException(409, "This session changed. Reload it before continuing.")
    db.commit()
    return view(session, invoice), reply


@router.post("/demo/{session_id}/turn")
def demo_turn(session_id: UUID, body: TextTurn, db: Db, member: Workspace):
    session, invoice = browser_scope(db, session_id, member.user_id, member, None)
    return record_turn(db, session, invoice, body.text, body.version)[0]


@router.post("/buyer/{buyer_id}/{session_id}/turn")
def buyer_turn(buyer_id: UUID, session_id: UUID, body: TextTurn, db: Db, user: SignedIn):
    session, invoice = browser_scope(db, session_id, user.id, None, buyer_id)
    return record_turn(db, session, invoice, body.text, body.version)[0]


async def audio_turn(request, db, session_id, user_id, member, buyer_id, version):
    session, _ = browser_scope(db, session_id, user_id, member, buyer_id)
    check_turn(session, version)
    if not session.audio_consent or not speech.speech_enabled(buyer_id is not None):
        raise HTTPException(409, "Speech requires permission and a configured speech provider. You can type instead.")
    mime = request.headers.get("content-type", "").partition(";")[0].lower()
    if mime not in speech.FORMATS:
        raise HTTPException(415, "Unsupported recording format")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > speech.MAX_AUDIO_BYTES:
            raise HTTPException(413, "Recording is too long. Try a shorter recording.")
        data.extend(chunk)
    if not speech.FORMATS[mime][1](data):
        raise HTTPException(422, "Invalid recording")
    db.rollback()
    try:
        text = await run_in_threadpool(speech.transcribe, bytes(data), mime)
    except speech.SpeechUnavailable as error:
        raise HTTPException(503, str(error)) from None
    if len(text) > 800:
        raise HTTPException(422, "The transcript is too long. Try a shorter recording.")
    session, invoice = browser_scope(db, session_id, user_id, member, buyer_id)
    result, reply = record_turn(db, session, invoice, text, version)
    try:
        result["audio_wav"] = b64encode(await run_in_threadpool(speech.speak, reply)).decode("ascii")
    except speech.SpeechUnavailable as error:
        result["speech_error"] = str(error)
    return result


@router.post("/demo/{session_id}/audio")
async def demo_audio(session_id: UUID, version: int, request: Request, db: Db, member: Workspace):
    return await audio_turn(request, db, session_id, member.user_id, member, None, version)


@router.post("/buyer/{buyer_id}/{session_id}/audio")
async def buyer_audio(buyer_id: UUID, session_id: UUID, version: int, request: Request, db: Db, user: SignedIn):
    return await audio_turn(request, db, session_id, user.id, None, buyer_id, version)


def end_browser(db, session, invoice, share):
    # Take the row lock before summarizing or creating the outbox event.
    session = db.execute(update(VoiceSession).where(VoiceSession.id == session.id)
                         .values(version=VoiceSession.version).returning(VoiceSession)
                         .execution_options(populate_existing=True)).scalar_one()
    if session.status != "active":
        return view(session, invoice)
    stamp = now()
    if session.expires_at <= stamp:
        finish(session, "failed", "session_timeout", stamp)
    else:
        _, currency, balance, _ = invoice_context(invoice)
        summary = make_summary(session, currency, balance, today(db, session.organization_id), "private")
        if share and invoice and summary["intents"]:
            summary["review_state"] = "needs_review"
            job = enqueue(db, session.organization_id, session.user_id, handler=FOLLOWUP_HANDLER, commit=False)
            session.followup_job_id = job.id
        session.summary = summary
        finish(session, "completed", "followup_requested" if session.followup_job_id else "session_ended", stamp)
    db.commit()
    return view(session, invoice)


@router.post("/demo/{session_id}/end")
def end_demo(session_id: UUID, db: Db, member: Workspace):
    session, invoice = browser_scope(db, session_id, member.user_id, member, None)
    return end_browser(db, session, invoice, False)


@router.post("/buyer/{buyer_id}/{session_id}/end")
def end_buyer(buyer_id: UUID, session_id: UUID, body: EndSession, db: Db, user: SignedIn):
    session, invoice = browser_scope(db, session_id, user.id, None, buyer_id)
    return end_browser(db, session, invoice, body.share)


@router.get("/sessions")
def sessions(db: Db, member: Workspace, offset: Offset = 0,
             filter: Literal["dialer", "history", "live", "buyer"] = "history"):
    org = member.organization_id
    query = (select(VoiceSession, Invoice, Buyer.name, Buyer.phone, Job.status)
                      .outerjoin(Invoice, and_(Invoice.id == VoiceSession.invoice_id, Invoice.organization_id == org))
                      .outerjoin(Buyer, and_(Buyer.id == Invoice.buyer_id, Buyer.organization_id == org))
                      .outerjoin(Job, and_(Job.id == VoiceSession.followup_job_id, Job.organization_id == org))
                      .where(VoiceSession.organization_id == org, or_(
                          VoiceSession.mode == "simulation",
                          and_(VoiceSession.mode == "demo", VoiceSession.user_id == member.user_id),
                          VoiceSession.followup_job_id.is_not(None),
                      )))
    if filter == "live":
        if member.role not in {"owner", "admin"}:
            raise HTTPException(403, "Only a workspace owner or admin can view live calls")
        query = (select(VoiceSession, Invoice, Buyer.name, Buyer.phone, Job.status)
                 .join(Invoice, and_(Invoice.id == VoiceSession.invoice_id, Invoice.organization_id == org))
                 .join(Buyer, and_(Buyer.id == Invoice.buyer_id, Buyer.organization_id == org))
                 .outerjoin(Job, and_(Job.id == VoiceSession.followup_job_id, Job.organization_id == org))
                 .where(VoiceSession.organization_id == org, VoiceSession.mode == "live"))
    else:
        query = query.where(VoiceSession.mode != "live")
    if filter == "buyer":
        query = query.where(VoiceSession.mode == "buyer", VoiceSession.followup_job_id.is_not(None))
    if filter == "dialer":
        query = query.where(VoiceSession.mode == "simulation")
    rows = db.execute(query.order_by(VoiceSession.created_at.desc(), VoiceSession.id).offset(offset).limit(26)).all()
    items = []
    for session, invoice, buyer, phone, job_status in rows[:25]:
        intents = (session.summary or {}).get("intents", [])
        case_id = recovery_id = None
        if invoice:
            case_id = db.scalar(select(CollectionCase.id).where(
                CollectionCase.organization_id == org, CollectionCase.invoice_id == invoice.id,
                or_(CollectionCase.communication_id == session.communication_id,
                    and_(CollectionCase.status == "open",
                         CollectionCase.kind.in_([kind for intent, kind in (("dispute", "dispute"),
                                                 ("already_paid", "reconciliation")) if intent in intents]))),
            ).limit(1)) if session.communication_id else None
            recovery_id = db.scalar(select(RecoveryCase.id).where(
                RecoveryCase.organization_id == org, RecoveryCase.invoice_id == invoice.id,
            ))
        items.append(view(session, invoice, buyer=buyer, phone=phone if "callback" in intents else None,
                          case_id=case_id, recovery_case_id=recovery_id, job_status=job_status,
                          dialed_phone=session.dialed_phone, provider_execution_id=session.provider_execution_id,
                          transcript=[turn for turn in session.transcript if turn["speaker"] == "caller"
                                      and turn["text"] in (session.summary or {}).get("evidence", [])]
                          if session.mode == "buyer" else session.transcript))
    return {"items": items, "has_more": len(rows) > 25}


@router.post("/simulations", status_code=202)
def simulate(body: Simulations, db: Db, member: Editor):
    org = member.organization_id
    lock_voice_queue(db, org)
    total = db.scalar(select(func.count()).select_from(VoiceSession).where(
        VoiceSession.organization_id == org, VoiceSession.mode == "simulation", VoiceSession.status.in_(PENDING),
    ))
    if total + len(body.scenarios) > QUEUE_CAPACITY:
        raise HTTPException(409, "The simulation queue is full. Wait or cancel a queued call.")
    stamp = now()
    rows = [VoiceSession(organization_id=org, user_id=member.user_id, mode="simulation", status="queued",
                         scenario=scenario, expires_at=stamp + 300, audio_consent=False) for scenario in body.scenarios]
    db.add_all(rows)
    db.commit()
    return {"items": [view(row) for row in rows]}


@router.post("/simulations/{session_id}/cancel")
def cancel_simulation(session_id: UUID, db: Db, member: Editor):
    org = member.organization_id
    lock_voice_queue(db, org)
    session = db.scalar(select(VoiceSession).where(
        VoiceSession.id == str(session_id), VoiceSession.organization_id == org, VoiceSession.mode == "simulation",
    ))
    if not session:
        raise HTTPException(404, "Simulation not found")
    if session.status in PENDING:
        finish(session, "cancelled", "cancelled_by_user", now())
        db.commit()
    return view(session)


@router.post("/sessions/{session_id}/callback-done")
def callback_done(session_id: UUID, db: Db, member: Editor):
    session = db.scalar(select(VoiceSession).where(
        VoiceSession.id == str(session_id), VoiceSession.organization_id == member.organization_id,
        VoiceSession.mode == "buyer", VoiceSession.followup_job_id.is_not(None),
    ))
    if not session or "callback" not in (session.summary or {}).get("intents", []):
        raise HTTPException(404, "Callback request not found")
    db.execute(update(VoiceSession).where(VoiceSession.id == session.id, VoiceSession.callback_done_at.is_(None))
               .values(callback_done_at=now()))
    db.commit()
    return {"callback_done_at": session.callback_done_at}
