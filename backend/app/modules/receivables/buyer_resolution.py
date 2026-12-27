from sqlalchemy import select, update

from app.modules.identity.models import Organization
from app.modules.receivables.models import Buyer


def normalize_name(name):
    return " ".join(name.split()).casefold()


def lock_buyer_directory(db, organization_id):
    # Serialize lookups and inserts for concurrent invoice jobs in this workspace.
    db.execute(update(Organization).where(Organization.id == organization_id)
               .values(name=Organization.name))


def resolve_buyer(db, organization_id, name):
    lock_buyer_directory(db, organization_id)
    name = " ".join(name.split())
    normalized = normalize_name(name)
    matches = [buyer for buyer in db.scalars(select(Buyer).where(Buyer.organization_id == organization_id))
               if normalize_name(buyer.name) == normalized]
    if len(matches) > 1:
        return None
    if matches:
        return matches[0]
    buyer = Buyer(organization_id=organization_id, name=name)
    db.add(buyer)
    db.flush()
    return buyer


def link_extracted_buyer(db, organization_id, extraction):
    fields = extraction.get("fields", {})
    name = fields.get("buyer", "")
    normalized = normalize_name(name)
    unsupported = (len(normalized) < 3 or not any(char.isalpha() for char in normalized)
            or normalized in {"company name", "name", "buyer", "customer", "n/a", "unknown", "not provided"}
            or normalized == normalize_name(fields.get("supplier", "")))
    quotes = extraction.get("evidence", {}).get("buyer", [])
    if unsupported or not any(normalized in normalize_name(quote["text"]) for quote in quotes):
        if "fields" in extraction and (fields or extraction.get("evidence")):
            return {**extraction, "issues": [
                *extraction.get("issues", []), "A buyer could not be confirmed from the document.",
            ]}
        return extraction
    buyer = resolve_buyer(db, organization_id, name)
    if buyer is None:
        return {**extraction, "issues": [
            *extraction.get("issues", []), "Multiple buyers match this name. Choose the correct buyer.",
        ]}
    return {**extraction, "suggested_buyer_id": buyer.id}
