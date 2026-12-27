import re
from typing import Annotated

from pydantic import BaseModel, BeforeValidator


def normalize_phone(value):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("Enter a valid phone number with its country code")
    number = re.sub(r"[ ().-]", "", value.strip())
    if not number:
        return None
    if re.fullmatch(r"[0-9]{10}", number):
        number = "+91" + number
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", number):
        raise ValueError("Use an international number such as +919876543210")
    return number


Phone = Annotated[str | None, BeforeValidator(normalize_phone)]


class PhoneUpdate(BaseModel):
    phone: Phone
