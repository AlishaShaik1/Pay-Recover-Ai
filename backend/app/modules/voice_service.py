"""A08 uses selected invoice context and bounded intents. Transcripts are untrusted."""

from datetime import date
import re
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select, update

from app.db import Session, now
from app.modules.buyer_access import BuyerAccess
from app.modules.collections_intelligence import classify, promise_details
from app.modules.identity.models import Membership, Organization
from app.modules.receivables.invoice_models import Invoice
from app.modules.receivables.models import Buyer
from app.modules.voice_models import VoiceSession

FOLLOWUP_HANDLER = "voice_followup"
CALL_CAPACITY = 3
QUEUE_CAPACITY = 24
CALL_LIFETIME = 20 * 60
MAX_TURNS = 12
Simulation = Literal["promise", "dispute", "callback", "no_answer", "failed"]
SimulatedIntent = Literal["invoice_copy", "promise", "dispute", "already_paid", "callback"]
SCENARIOS = {
    "promise": ("I will pay INR 500 by tomorrow.", "completed"),
    "dispute": ("I dispute the invoice. The amount is incorrect.", "completed"),
    "callback": ("Please call me back so I can speak to a person.", "completed"),
    "no_answer": ("", "failed"),
    "failed": ("", "failed"),
}
RUNNING = ("ringing", "connected")
PENDING = ("queued", *RUNNING)


class VoiceSummary(BaseModel):
    intents: list[SimulatedIntent]
    evidence: list[str]
    review_state: Literal["private", "needs_review", "simulation"]
    promised_date: date | None = None
    amount_minor: int | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)


def caller_text(session):
    return [turn["text"] for turn in session.transcript if turn["speaker"] == "caller"]


def make_summary(session, currency, balance, day, review_state):
    turns = caller_text(session)
    evidence = [text for text in turns if classify("", text, include_callback=True) != ["unknown"]]
    intents = list(dict.fromkeys(intent for text in evidence for intent in classify("", text, include_callback=True)))
    promised_date, amount = promise_details("\n".join(evidence), currency, balance, day) if "promise" in intents else (None, None)
    return VoiceSummary(intents=intents, evidence=evidence, review_state=review_state,
                        promised_date=promised_date, amount_minor=amount, currency=currency).model_dump(mode="json")


def invoice_context(invoice):
    if invoice:
        return invoice.number, invoice.currency, invoice.total_minor - invoice.paid_minor, invoice.due_date
    return "DEMO-100", "INR", 100000, date(2027, 1, 15)


def answer(text, invoice):
    # Only the server-authorized selection can be read. Nothing in the transcript can change it.
    number, currency, remaining, due = invoice_context(invoice)
    intents = classify("", text, include_callback=True)
    if intents != ["unknown"]:
        replies = {
            "invoice_copy": "You can share the request for an invoice copy when you end this session.",
            "promise": "I can send the proposed amount and date to your supplier for review.",
            "dispute": "I can share the issue with your supplier for review.",
            "already_paid": "I can share your update so your supplier can check the bank record.",
            "callback": "I can pass on your callback request when you share this session.",
        }
        return " ".join(replies[intent] for intent in intents)
    wants_balance = re.search(r"\b(balance|outstanding|how much|amount due|paid in full)\b", text, re.I)
    wants_date = re.search(r"\b(due date|when (?:is|do|must)|due on|payment deadline)\b", text, re.I)
    facts = []
    if wants_balance:
        facts.append(f"The outstanding balance is {currency} {remaining // 100}.{remaining % 100:02d}.")
    if wants_date:
        facts.append(f"The due date is {due:%d %B %Y}." if due else "A due date has not been recorded.")
    if facts:
        return f"For selected invoice {number}, " + " ".join(facts).replace("The", "the", 1)
    return "I can help with the selected invoice’s balance or due date, or take a callback request."


def finish(session, status, outcome, stamp):
    session.status = status
    session.outcome = outcome
    session.finished_at = stamp
    session.next_at = None
    session.version += 1


def lock_voice_queue(db, org):
    # All queue admissions and promotions use the same tenant lock.
    db.execute(update(Organization).where(Organization.id == org).values(name=Organization.name))


def advance_voice_sessions():
    """Advance independently timed calls in bounded transactions, including after restart."""
    stamp = now()
    with Session.begin() as db:
        expired = select(VoiceSession.id).where(
            VoiceSession.status == "active", VoiceSession.expires_at <= stamp,
        ).limit(100)
        db.execute(update(VoiceSession).where(VoiceSession.id.in_(expired), VoiceSession.status == "active")
                   .values(status="failed", outcome="session_timeout", finished_at=stamp, version=VoiceSession.version + 1))
        orgs = list(db.scalars(select(VoiceSession.organization_id).where(
            VoiceSession.mode == "simulation", VoiceSession.status.in_(PENDING),
        ).distinct()))
    for org in orgs:
        with Session.begin() as db:
            lock_voice_queue(db, org)
            pending = list(db.scalars(select(VoiceSession).where(
                VoiceSession.organization_id == org, VoiceSession.mode == "simulation", VoiceSession.status.in_(PENDING),
            ).order_by(VoiceSession.created_at, VoiceSession.id)))
            for session in pending:
                if stamp >= session.expires_at:
                    finish(session, "failed", "session_timeout", stamp)
                elif session.status in RUNNING and stamp >= session.next_at:
                    advance_simulation(session, stamp)
            running = sum(session.status in RUNNING for session in pending)
            waiting = [session for session in pending if session.status == "queued"]
            for session in waiting[:max(0, CALL_CAPACITY - running)]:
                session.status = "ringing"
                session.next_at = stamp + 4
                session.expires_at = stamp + 60
                session.version += 1


def advance_simulation(session, stamp):
    text, result = SCENARIOS[session.scenario]
    if session.scenario == "failed":
        finish(session, result, "simulated_connection_failure", stamp)
    elif session.status == "ringing" and session.scenario != "no_answer":
        session.status = "connected"
        session.next_at = stamp + 6
        session.version += 1
    elif session.status == "ringing":
        finish(session, result, "no_answer", stamp)
    else:
        session.transcript = [{"speaker": "caller", "text": text, "at": stamp},
                              {"speaker": "assistant", "text": answer(text, None), "at": stamp}]
        session.summary = make_summary(session, "INR", 100000, date.fromtimestamp(stamp), "simulation")
        finish(session, result, session.scenario, stamp)


def route_followup(db, event):
    from app.modules.collections_service import ingest_portal_message

    session = db.scalar(select(VoiceSession).where(
        VoiceSession.followup_job_id == event.job_id, VoiceSession.organization_id == event.organization_id,
        VoiceSession.mode.in_(("buyer", "live")), VoiceSession.status == "completed",
    ))
    if not session or session.communication_id:
        return bool(session and session.communication_id)
    invoice = db.get(Invoice, session.invoice_id)
    if not invoice or invoice.organization_id != event.organization_id:
        return False
    if session.mode == "live":
        buyer = db.get(Buyer, invoice.buyer_id)
        if not buyer or buyer.organization_id != event.organization_id or buyer.phone != session.dialed_phone:
            return False
        message = ingest_portal_message(
            db, external_id=session.id, buyer_id=buyer.id, organization_id=event.organization_id,
            thread_id=session.id, subject="Buyer phone call", body="\n".join(session.summary["evidence"])[:12000],
            invoice_id=invoice.id, received_at=session.created_at, source="phone", requested_by=session.user_id,
        )
        session.communication_id = message.id
        return True
    access = db.get(BuyerAccess, invoice.buyer_id) if invoice else None
    if (not access or access.organization_id != event.organization_id or access.user_id != session.user_id
            or db.get(Membership, (session.user_id, event.organization_id)) is not None):
        return False
    communication = ingest_portal_message(
        db, external_id=session.id, buyer_id=access.buyer_id, organization_id=event.organization_id,
        thread_id=session.id, subject="Voice session follow-up", body="\n".join(session.summary["evidence"]),
        invoice_id=invoice.id, received_at=session.finished_at, source="voice",
    )
    session.communication_id = communication.id
    return True
