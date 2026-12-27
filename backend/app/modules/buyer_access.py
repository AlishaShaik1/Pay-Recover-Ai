from fastapi import HTTPException
from sqlalchemy import ForeignKey, ForeignKeyConstraint, String, select
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.modules.identity.models import Membership


class BuyerAccess(Base):
    __tablename__ = "buyer_portal_access"
    __table_args__ = (ForeignKeyConstraint(["organization_id", "buyer_id"], ["buyers.organization_id", "buyers.id"],
                                          ondelete="CASCADE"),)
    buyer_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    organization_id: Mapped[str] = mapped_column(String(36))
    email: Mapped[str] = mapped_column(String(254))
    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    expires_at: Mapped[int]
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), index=True)


def require_active_buyer(db, organization_id, buyer_id):
    access = db.scalar(select(BuyerAccess.buyer_id).where(
        BuyerAccess.organization_id == organization_id, BuyerAccess.buyer_id == buyer_id,
        BuyerAccess.user_id.is_not(None),
        ~select(Membership.user_id).where(Membership.organization_id == organization_id,
                                         Membership.user_id == BuyerAccess.user_id).exists(),
    ))
    if access is None:
        raise HTTPException(409, "The buyer must activate their Buyer Portal invitation first.")
