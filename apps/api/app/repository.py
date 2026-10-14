from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import JobRecord, ProjectRecord, UploadRecord
from app.schemas import JobCreate, JobResponse, JobStage, JobStatus, UploadResponse


def create_upload(
    session: Session,
    *,
    file_name: str,
    content_type: str,
    size_bytes: int,
    sha256: str,
    object_key: str,
) -> UploadResponse:
    record = UploadRecord(
        id=object_key.split("/")[1],
        file_name=file_name,
        content_type=content_type,
        size_bytes=size_bytes,
        sha256=sha256,
        object_key=object_key,
        project_name=file_name.rsplit(".", 1)[0] or file_name,
    )
    session.add(record)
    session.commit()
    session.refresh(record)
    return UploadResponse.model_validate(record, from_attributes=True)


def create_job(session: Session, request: JobCreate) -> JobResponse:
    project = None
    previous = None
    if request.project_id:
        project = session.scalar(
            select(ProjectRecord).where(ProjectRecord.id == request.project_id).with_for_update()
        )
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        previous = session.get(JobRecord, project.job_id)
        if previous is None or previous.upload_id != request.upload_id:
            raise HTTPException(status_code=409, detail="Project source does not match upload")
        if previous.status not in {JobStatus.DRAFT, JobStatus.FAILED, JobStatus.CANCELLED}:
            raise HTTPException(
                status_code=409, detail="Project job is already active or completed"
            )
        if project.document.get("engine") != "draft" or project.document.get("notes"):
            raise HTTPException(status_code=409, detail="Only an empty draft can be transcribed")
    record = JobRecord(
        id=str(uuid4()),
        upload_id=request.upload_id,
        project_id=request.project_id,
        status=JobStatus.QUEUED,
        stage=JobStage.QUEUED,
        progress=0,
        options=request.options.model_dump(),
    )
    session.add(record)
    if project is not None:
        session.flush()
        project.job_id = record.id
        session.flush()
        if previous is not None and previous.status == JobStatus.DRAFT:
            session.delete(previous)
    session.commit()
    session.refresh(record)
    return job_response(record)


def job_response(record: JobRecord) -> JobResponse:
    return JobResponse.model_validate(record, from_attributes=True)
