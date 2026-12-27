from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from app.modules.automation.application import enqueue
from app.modules.automation.models import Job
from app.modules.identity.router import Db, Workspace

router = APIRouter()


class JobView(BaseModel):
    id: str
    status: str
    created_at: int
    completed_at: int | None


@router.post("/jobs/foundation-check", response_model=JobView, status_code=202)
def create_check(db: Db, member: Workspace):
    if member.role not in {"owner", "admin"}:
        raise HTTPException(403, "Only workspace administrators can run a check")
    return enqueue(db, member.organization_id, member.user_id)


@router.get("/jobs/{job_id}", response_model=JobView)
def job_status(job_id: UUID, db: Db, member: Workspace):
    job = db.scalar(select(Job).where(Job.id == str(job_id), Job.organization_id == member.organization_id))
    if job is None:
        raise HTTPException(404, "Job not found")
    return job
