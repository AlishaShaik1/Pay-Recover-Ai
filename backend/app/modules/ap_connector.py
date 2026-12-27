from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.ap_models import Operation, Submission, Workflow


class PortalConnector(Protocol):
    def submit(self, db: Session, workflow: Workflow, operation: Operation,
               contents: bytes, media_type: str) -> None: ...

    def receipt(self, db: Session, operation_id: str) -> Submission | None: ...


class ControlledPortal:
    """The test portal shares a transaction with the workflow's operation."""

    def submit(self, db: Session, workflow: Workflow, operation: Operation,
               contents: bytes, media_type: str) -> None:
        db.add(Submission(workflow_id=workflow.id, operation_id=operation.id,
                          status="pending", contents=contents, media_type=media_type))

    def receipt(self, db: Session, operation_id: str) -> Submission | None:
        return db.scalar(select(Submission).where(Submission.operation_id == operation_id))


test_portal: PortalConnector = ControlledPortal()
