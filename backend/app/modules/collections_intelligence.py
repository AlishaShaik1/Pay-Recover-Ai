"""A06 classifies mailbox fixtures without giving message text authority to act."""

from datetime import date, timedelta
from decimal import Decimal
import re


INTENTS = {
    "invoice_copy": r"\b(?:invoice copy|copy of (?:the |our )?invoice|(?:send|resend|attach)\b[^.!?\n]{0,65}\b(?:invoice|pdf))\b",
    "promise": r"(?:\b(?:will|can|plan to|expect to|promise to|(?:i|we)['’]ll)\s+(?:pay|transfer|settle|release payment)\b|\b(?:payment|pay) (?:on|by|next|today|tomorrow|in|within)\b|\bpayment date\s*:)",
    "dispute": r"\b(?:disput(?:e|ed|ing)|incorrect (?:amount|invoice)|wrong (?:amount|quantity)|goods (?:missing|damaged)|duplicate invoice)\b",
    "already_paid": r"\b(?:already paid|payment (?:was |has been )?(?:sent|made|transferred)|we (?:have )?(?:paid|transferred))\b",
}

DRAFTS = {
    "invoice_copy": "Please find the requested invoice copy attached.",
    "promise": "Thank you for the payment update. We will review the proposed date and amount.",
    "dispute": "We will review the invoice issue you raised.",
    "already_paid": "We will check the payment against our bank records. Please share the transaction reference if available.",
    "callback": "We received your callback request and will review the contact details you provided.",
}
CALLBACK = r"\b(?:callback|call (?:me|us) back|(?:speak|talk) to (?:a |an )?(?:human|person|agent)|human callback)\b"


def classify(subject, body, *, include_callback=False):
    text = subject + "\n" + body
    results = [key for key, pattern in INTENTS.items() if re.search(pattern, text, re.IGNORECASE)]
    if include_callback and re.search(CALLBACK, text, re.IGNORECASE):
        results.append("callback")
    return results or ["unknown"]


MONTHS = {
    name: index for index, names in enumerate((
        "jan january", "feb february", "mar march", "apr april", "may", "jun june",
        "jul july", "aug august", "sep sept september", "oct october", "nov november", "dec december",
    ), 1) for name in names.split()
}
MONTH = "(?:" + "|".join(MONTHS) + ")"
DATE_TEXT = re.compile(
    rf"\b(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}[/-]\d{{1,2}}[/-]\d{{4}}|"
    rf"\d{{1,2}}(?:st|nd|rd|th)?\s+{MONTH}(?:[ ,]+\d{{4}})?|"
    rf"{MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:[ ,]+\d{{4}})?|today|tomorrow|(?:in|within)\s+\d{{1,3}}\s+days?)\b", re.I,
)
PAYMENT_CLAUSE = re.compile(r"\b(?:pay|payment|transfer|settle)\b", re.I)
NUMBER = r"(?:\d{1,3}(?:,\d{2})*,\d{3}|\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?"
CURRENCY = r"INR|USD|EUR|GBP|CAD|AUD|AED|SGD|rupees?|rs\.?|₹|\$|€|£"
AMOUNT = re.compile(
    rf"(?<!\w)(?:(?P<prefix>{CURRENCY})\s*(?P<first>{NUMBER})|"
    rf"(?P<last>{NUMBER})\s*(?P<suffix>{CURRENCY}))(?![\w/]|[.,]\d)", re.I,
)
BARE_AMOUNT = re.compile(rf"\b(?:pay|transfer|settle)\s+(?P<amount>{NUMBER})(?![\d/,.-])(?=\s+(?:on|by|today|tomorrow|in|within)\b|\s*$)", re.I)
UNITS = {name: index for index, name in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
)}
TENS = {name: 10 * index for index, name in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split(), start=2
)}
SPOKEN_NUMBER = "|".join([*TENS, *UNITS])
SCALED_AMOUNT = re.compile(
    rf"(?<![\w.,])(?:(?P<digits>{NUMBER})\s*(?:k|thousand)|"
    rf"(?P<words>(?:{SPOKEN_NUMBER})(?:[ -](?:{'|'.join(list(UNITS)[1:10])}))?)\s+thousand)\b", re.I,
)
SPOKEN_DAY = re.compile(rf"\b(in|within)\s+({SPOKEN_NUMBER})\s+(days?)\b", re.I)


def expand_thousands(match):
    if digits := match["digits"]:
        return format(Decimal(digits.replace(",", "")) * 1000, "f")
    words = re.split(r"[ -]", match["words"].lower())
    return str(1000 * sum(TENS.get(word, UNITS.get(word, 0)) for word in words))


def parse_payment_date(value, today):
    value = value.lower()
    if value in {"today", "tomorrow"}:
        return today + timedelta(days=value == "tomorrow")
    if relative := re.fullmatch(r"(?:in|within)\s+(\d{1,3})\s+days?", value):
        return today + timedelta(days=int(relative[1])) if int(relative[1]) <= 365 else None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return date.fromisoformat(value)
    if re.fullmatch(r"\d{1,2}[/-]\d{1,2}[/-]\d{4}", value):
        first, second, year = map(int, re.split(r"[/-]", value))
        if first != second and first <= 12 and second <= 12:
            return None
        day, month = (first, second) if first > 12 else (second, first)
        return date(year, month, day)
    pieces = re.findall(r"\d+|[a-z]+", value)
    month = next(MONTHS[piece] for piece in pieces if piece in MONTHS)
    numbers = [int(piece) for piece in pieces if piece.isdecimal()]
    candidate = date(numbers[1] if len(numbers) > 1 else today.year, month, numbers[0])
    if len(numbers) == 1 and candidate < today:
        candidate = candidate.replace(year=today.year + 1)
    return candidate


def promise_details(body, currency, balance, today):
    # Keep dates and amounts near a payment statement, away from invoice dates and IDs.
    clauses = re.split(r"(?<!\brs)\.(?=\s+|$)|[!?;\n]", body, flags=re.I)
    payment_clauses = [clause for clause in clauses if PAYMENT_CLAUSE.search(clause)]
    date_matches = set()
    amounts = set()
    amount_labels = [clause for clause in clauses if re.match(r"\s*(?:promised |payment )?amount\s*:", clause, re.I)]
    for clause in payment_clauses + (amount_labels if payment_clauses else []):
        original_clause = clause
        clause = SCALED_AMOUNT.sub(expand_thousands, clause)
        clause = SPOKEN_DAY.sub(
            lambda match: f"{match[1]} {TENS.get(match[2].lower(), UNITS.get(match[2].lower(), 0))} {match[3]}", clause,
        )
        if re.search(r"\b(?:not|won['’]t|cannot|can['’]t|unable|maybe|might|if)\b", original_clause, re.I):
            continue
        payment = PAYMENT_CLAUSE.search(clause)
        for match in DATE_TEXT.finditer(clause):
            prefix = clause[:match.start()]
            if not payment or match.start() < payment.end():
                continue
            if re.search(r"\b(?:issued|dated|due date|invoice date)\b", prefix[payment.end():], re.I):
                continue
            if (re.search(r"\b(?:on|by|before|date\s*:)\s*$", prefix, re.I)
                    or match[0].lower().startswith(("in ", "within "))
                    or (match[0].lower() in {"today", "tomorrow"} and not re.search(r"\b(?:invoice|issued)\s*$", prefix, re.I))):
                try:
                    date_matches.add(parse_payment_date(match[0], today))
                except ValueError:
                    date_matches.add(None)
        for match in AMOUNT.finditer(clause):
            if re.search(r"[−-]\s*$", clause[:match.start()]) or re.match(r"\s*(?:[-–]|to\s+\d)", clause[match.end():]):
                amounts.add(("", Decimal(0)))
                continue
            code = (match["prefix"] or match["suffix"]).upper().rstrip(".")
            code = {"₹": "INR", "RS": "INR", "RUPEE": "INR", "RUPEES": "INR", "€": "EUR", "£": "GBP"}.get(code, code)
            if code == "$" and currency in {"USD", "CAD", "AUD", "SGD"}:
                code = currency
            amounts.add((code, Decimal((match["first"] or match["last"]).replace(",", ""))))
        for match in BARE_AMOUNT.finditer(clause):
            amounts.add((currency, Decimal(match["amount"].replace(",", ""))))
    # Also support explicit labels copied into a reply as separate lines.
    for match in re.finditer(r"(?im)^\s*(?:promised |payment )?amount\s*:\s*(" + NUMBER + r")\s*$", body):
        if payment_clauses:
            amounts.add((currency, Decimal(match[1].replace(",", ""))))
    promised_date = next(iter(date_matches)) if len(date_matches) == 1 else None
    amount_minor = None
    if len(amounts) == 1:
        code, value = amounts.pop()
        if code == currency and 0 < value * 100 <= balance:
            amount_minor = int(value * 100)
    return promised_date if promised_date and promised_date >= today else None, amount_minor


def response_draft(intents, attach):
    lines = [text for key, text in DRAFTS.items() if key in intents and (key != "invoice_copy" or attach)]
    if "invoice_copy" in intents and not attach:
        lines.append("We will check the invoice file and get back to you.")
    return "Hello,\n\n" + "\n\n".join(lines or ["Thank you for your message. We will review it and follow up."]) + "\n\nThank you."


# Automatic replies use a narrow grammar. Extra clauses, conditions and requests
# to change payment terms go to review rather than being partially answered.
BALANCE_QUESTION = re.compile(
    r"(?:(?:hi|hello)[, ]+)?(?:(?:can|could|would) you (?:please )?(?:confirm|tell me|share|provide) |"
    r"what(?: is|'s) |please (?:confirm|share|provide) )?"
    r"(?:the |my |our )?(?:breakdown of (?:the )?)?"
    r"(?:outstanding balance|remaining balance|balance due|balance|outstanding amount|remaining amount)"
    r"(?: (?:on|for|of) (?:this|the) invoice)?[?.!]*", re.I,
)
SHORT_COMMITMENT = re.compile(
    r"(?:(?:hi|hello)[, ]+)?(?:(?:i|we) (?:will|can|promise to)|(?:i|we)['’]ll) (?:pay|settle|transfer)"
    r"(?: (?:(?:[A-Z]{3}|rs\.?|₹|\$|€|£) ?)?[\d,.]+(?:\s*(?:k|thousand))?"
    r"(?: (?:rupees|INR|USD|EUR|GBP))?| (?:the )?(?:full|remaining|outstanding) balance)?"
    r" (?:today|tomorrow|(?:in|within) (?:\d{1,3}|[a-z]+) days?|(?:on|by) \d{4}-\d{2}-\d{2})[.!]?",
    re.I,
)
EXTENSION_REQUEST = re.compile(
    r"\b(?:exten(?:d|sion)|more time|(?:extra|more|additional) (?:time|days)|need (?:a few|some more|another|more|\d+) days?"
    r"|(?:change|move|push back|postpone) (?:the |our |my )?(?:due |payment )?date)\b", re.I,
)


def routine_message(body, invoice_number):
    text = " ".join(body.split())
    text = re.sub(rf"\binvoice\s*#?\s*{re.escape(invoice_number)}(?=[?.!]*$)", "this invoice", text, flags=re.I)
    if len(text) > 240:
        return None
    if BALANCE_QUESTION.fullmatch(text) or re.fullmatch(
        r"(?:(?:hi|hello)[, ]+)?how much (?:do (?:i|we) (?:still )?owe|is (?:still )?(?:due|outstanding))"
        r"(?: (?:on|for|of) (?:this|the) invoice)?[?.!]*", text, re.I,
    ):
        return "balance"
    if SHORT_COMMITMENT.fullmatch(text):
        return "promise"
    return None


ACKNOWLEDGEMENT = re.compile(
    r"(?:(?:hi|hello)[,! ]+)?(?:(?:thank you|thanks)(?: (?:very much|so much|a lot|for (?:the |your )?"
    r"(?:update|reply|message|help|confirmation|information|understanding|letting us know)))?"
    r"(?:[.! ,–—-]+(?:we (?:have |['’]ve )?noted (?:this|it)(?: on our side)?|noted(?: with thanks)?|"
    r"much appreciated|we appreciate it))?|noted(?: with thanks)?|received(?:[, ]+thank you)?)[.! ]*", re.I,
)


def is_acknowledgement(body):
    return bool(ACKNOWLEDGEMENT.fullmatch(" ".join(body.split())))
