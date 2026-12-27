from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, EmailStr, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.modules.identity.models import Membership
from app.modules.identity.phone import Phone
from app.modules.identity.router import Db, Name, Workspace, require_editor
from app.modules.receivables.models import Buyer

router = APIRouter()
Editor = Annotated[Membership, Depends(require_editor)]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)]
Terms = Annotated[int, Field(ge=0, le=365)]


class BuyerInput(BaseModel):
    name: Name
    reference: Reference = ""
    email: EmailStr | None = None
    phone: Phone = None
    payment_terms_days: Terms = 30


class BuyerView(BuyerInput):
    id: str


class BuyerPage(BaseModel):
    items: list[BuyerView]
    total: int


class Summary(BaseModel):
    buyers: int


def buyer_query(member):
    return select(Buyer).where(Buyer.organization_id == member.organization_id)


def count_buyers(db, member):
    return db.scalar(select(func.count()).select_from(Buyer).where(
        Buyer.organization_id == member.organization_id
    ))


def get_buyer(db, member, buyer_id):
    buyer = db.scalar(buyer_query(member).where(Buyer.id == str(buyer_id)))
    if buyer is None:
        raise HTTPException(404, "Buyer not found")
    return buyer


@router.get("/buyers", response_model=BuyerPage)
def buyers(db: Db, member: Workspace, offset: Annotated[int, Query(ge=0)] = 0):
    records = db.scalars(buyer_query(member).order_by(Buyer.name, Buyer.id).offset(offset).limit(50)).all()
    return {"items": records, "total": count_buyers(db, member)}


@router.get("/buyers/{buyer_id}", response_model=BuyerView)
def buyer(buyer_id: UUID, db: Db, member: Workspace):
    return get_buyer(db, member, buyer_id)


@router.post("/buyers", response_model=BuyerView, status_code=201)
def create_buyer(body: BuyerInput, db: Db, member: Editor):
    record = Buyer(organization_id=member.organization_id, **body.model_dump())
    db.add(record)
    db.commit()
    return record


@router.patch("/buyers/{buyer_id}", response_model=BuyerView)
def update_buyer(buyer_id: UUID, body: BuyerInput, db: Db, member: Editor):
    record = get_buyer(db, member, buyer_id)
    values = body.model_dump()
    if "phone" not in body.model_fields_set:
        values.pop("phone")
    for key, value in values.items():
        setattr(record, key, value)
    db.commit()
    return record


@router.delete("/buyers/{buyer_id}", status_code=204)
def delete_buyer(buyer_id: UUID, db: Db, member: Editor):
    db.delete(get_buyer(db, member, buyer_id))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This buyer has invoices or payments") from None


@router.get("/dashboard/summary", response_model=Summary)
def summary(db: Db, member: Workspace):
    return {"buyers": count_buyers(db, member)}
