from typing import Protocol

from sqlalchemy.orm import Session

from app.modules.collections_models import SandboxDelivery


class EmailAdapter(Protocol):
    def deliver(self, db: Session, envelope: SandboxDelivery) -> None: ...


class SandboxEmailAdapter:
    """Deliver to the internal test mailbox in the same transaction as the approved task."""

    def deliver(self, db: Session, envelope: SandboxDelivery) -> None:
        db.add(envelope)


sandbox_mailbox: EmailAdapter = SandboxEmailAdapter()
