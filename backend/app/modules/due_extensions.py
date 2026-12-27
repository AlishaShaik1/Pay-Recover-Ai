"""Apply invoice due-date changes authorized by a supplier message."""
from datetime import date, timedelta
import re

from fastapi import HTTPException
from sqlalchemy import select

from app.modules.buyer_mail import BuyerMail, BuyerUpdate
from app.modules.collections_intelligence import DATE_TEXT, EXTENSION_REQUEST, TENS, UNITS, parse_payment_date
from app.modules.receivables.phase2 import today

SHORT_EXTENSION_DAYS = 5
ALREADY_USED = "This invoice already received a due-date extension. Another short extension is unavailable."

APPROVAL = re.compile(
    r"\b(?:(?:(?:new|revised|now the) (?:invoice )?|the (?:new |revised )?(?:invoice )?)due date\s*(?:is|:)|"
    r"(?:invoice )?due date\s+(?:has been |is |was )?(?:extended|increased|moved|changed)\s+(?:to|from)|"
    r"(?:we|i) (?:have |will )?(?:extend(?:ed)?|mov(?:e|ed)) (?:the )?(?:invoice )?due date\s+(?:to|from))(?=\s|$)",
    re.I,
)
DATE = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[-/]\d{1,2}[-/]\d{4})\b")


def approved_date(body, current_due):
    """Read an explicit dated decision, including a current-date to new-date range."""
    candidates = set()
    for sentence in re.split(r"(?<=[.!?])\s+|[;\n]", body):
        if sentence.rstrip().endswith("?") or re.search(
            r"\b(?:not|cannot|can't|if|may|might|could|would|proposed|request|or|please confirm)\b", sentence, re.I
        ):
            continue
        marker = APPROVAL.search(sentence)
        if not marker:
            continue
        dates = DATE.findall(sentence[marker.start():])
        try:
            parsed = [date.fromisoformat(value) if value[4:5] == "-" else date(*map(int, re.split(r"[-/]", value)[::-1]))
                      for value in dates]
        except ValueError:
            continue
        if len(parsed) == 1:
            candidates.add(parsed[0])
        elif len(parsed) == 2 and parsed[0] == current_due:
            candidates.add(parsed[1])
    if len(candidates) > 1:
        raise HTTPException(422, "The reply lists conflicting due dates. Keep only the intended new due date.")
    return next(iter(candidates), None)


def prior_extension_exists(db, invoice):
    return db.scalar(select(BuyerMail.id).where(
        BuyerMail.organization_id == invoice.organization_id, BuyerMail.invoice_id == invoice.id,
        BuyerMail.recipient == invoice.buyer_id, BuyerMail.kind.in_(("short_extension", "due_extension")),
        BuyerMail.status == "sent",
    ).limit(1)) is not None


def normalize_day_count(body):
    def replace(match):
        word = match[1].lower()
        return str(TENS.get(word, UNITS.get(word))) if word in TENS or word in UNITS else word

    return re.sub(r"\b([a-z]+)(?=\s+(?:(?:extra|more|additional)\s+)?days?\b)", replace, body, flags=re.I)


def extension_preview(db, message, invoice):
    current_due = invoice.due_date
    used = prior_extension_exists(db, invoice)
    target = None
    local_day = today(db, invoice.organization_id)
    if current_due and not used:
        update = db.get(BuyerUpdate, message.external_id)
        if update and update.organization_id == invoice.organization_id and update.buyer_id == invoice.buyer_id:
            target = update.requested_date
        if not target:
            text = normalize_day_count(message.body)
            offsets = re.findall(r"\b(\d{1,3})\s+(?:extra |more |additional )?days?\b", text, re.I)
            dates = DATE_TEXT.findall(text)
            explicit_dates = [value for value in dates if not re.match(r"in |within ", value, re.I)]
            if len(offsets) == 1 and not explicit_dates and EXTENSION_REQUEST.search(text) and not re.search(r"\b(?:or|if|between)\b", text, re.I):
                target = current_due + timedelta(days=int(offsets[0]))
            elif len(explicit_dates) == 1 and not offsets:
                try:
                    target = approved_date("New due date is " + explicit_dates[0], current_due) or parse_payment_date(
                        explicit_dates[0], local_day)
                except ValueError:
                    pass
        if target and not (target >= local_day and 0 < (target - current_due).days <= SHORT_EXTENSION_DAYS):
            target = None
    return {"current_due": current_due, "suggested_due": target, "used": used}


def apply_due_extension(db, invoice, target):
    """The caller holds the invoice write lock and commits together with the sent reply."""
    if target == invoice.due_date:
        return None
    if not invoice.due_date or target <= invoice.due_date or target < today(db, invoice.organization_id):
        raise HTTPException(422, "Choose a future due date later than the invoice's current due date.")
    if invoice.paid_minor >= invoice.total_minor:
        raise HTTPException(409, "This invoice is already paid.")
    short = (target - invoice.due_date).days <= SHORT_EXTENSION_DAYS
    if short and prior_extension_exists(db, invoice):
        raise HTTPException(409, ALREADY_USED)
    invoice.due_date = target
    return "short_extension" if short else "due_extension"
