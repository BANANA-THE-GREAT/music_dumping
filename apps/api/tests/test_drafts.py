from io import BytesIO

import pytest
from app.database import SessionLocal
from app.job_runner import _complete, _fail, run_fake_job
from app.main import app
from app.models import JobRecord, ProjectRecord
from app.schemas import ScoreProject
from fastapi.testclient import TestClient

client = TestClient(app)


def draft() -> dict:
    upload = client.post(
        "/v1/uploads", files={"file": ("draft.wav", BytesIO(b"RIFF-draft"), "audio/wav")}
    ).json()
    response = client.post("/v1/projects", json={"upload_id": upload["id"]})
    assert response.status_code == 201
    return response.json()


def start(project: dict):
    return client.post("/v1/jobs", json={
        "upload_id": project["project_group_id"], "project_id": project["project_id"],
        "options": {"auto_start": False},
    })


def test_draft_is_saved_named_and_playable_without_dispatch(monkeypatch) -> None:
    dispatched = []
    monkeypatch.setattr("app.routes.dispatch_job", dispatched.append)
    project = draft()
    project_id = project["project_id"]
    assert project["score_name"] == "draft-1"
    assert project["engine"] == "draft"
    assert project["notes"] == []
    assert dispatched == []
    assert client.get(f"/v1/projects/{project_id}").json() == project
    assert client.get(f"/v1/projects/{project_id}/audio").content == b"RIFF-draft"
    assert any(p["project_id"] == project_id for p in client.get("/v1/project-catalog").json())
    with SessionLocal() as session:
        record = session.get(ProjectRecord, project_id)
        job = session.get(JobRecord, record.job_id)
        assert job.status == "draft"
    second = client.post("/v1/projects", json={"upload_id": project["project_group_id"]}).json()
    assert second["score_name"] == "draft-2"
    assert client.delete(f"/v1/projects/{project_id}").status_code == 204
    third = client.post("/v1/projects", json={"upload_id": project["project_group_id"]}).json()
    assert third["score_name"] == "draft-3"
    response = client.post("/v1/projects/bulk-delete", json={
        "project_ids": [second["project_id"], third["project_id"]],
    })
    assert response.status_code == 200
    assert response.json()["deleted_projects"] == 2


def test_transcription_fills_same_draft_and_preserves_name() -> None:
    project = draft()
    project_id = project["project_id"]
    assert client.patch(f"/v1/projects/{project_id}/name", json={
        "expected_revision": 1, "name": "我的谱面",
    }).status_code == 200
    response = start(project)
    assert response.status_code == 202
    job = response.json()
    assert job["project_id"] == project_id
    assert start(project).status_code == 409
    assert client.delete(f"/v1/projects/{project_id}").status_code == 409
    assert client.patch(f"/v1/projects/{project_id}", json={
        "expected_revision": 2, "notes": [],
    }).status_code == 409
    run_fake_job(job["id"])
    result = client.get(f"/v1/projects/{project_id}").json()
    assert result["score_name"] == "我的谱面"
    assert result["revision"] == 3
    assert len(result["notes"]) == 11
    assert result["engine"] != "draft"
    assert client.get(f"/v1/jobs/{job['id']}").json()["status"] == "completed"
    catalog = client.get("/v1/project-catalog").json()
    assert len([p for p in catalog if p["upload_id"] == project["project_group_id"]]) == 1
    assert start(project).status_code == 409


@pytest.mark.parametrize("outcome", ["cancelled", "failed"])
def test_stopped_draft_survives_and_retry_keeps_identity(outcome, monkeypatch) -> None:
    project = draft()
    project_id = project["project_id"]
    job = start(project).json()
    if outcome == "cancelled":
        assert client.post(f"/v1/jobs/{job['id']}/cancel").status_code == 200
    else:
        _fail(job["id"], "TEST_FAILURE", "test failure")
    assert client.get(f"/v1/projects/{project_id}").json() == project
    dispatched = []
    monkeypatch.setattr("app.routes.dispatch_job", dispatched.append)
    retry = client.post(f"/v1/jobs/{job['id']}/retry")
    assert retry.status_code == 202
    retried = retry.json()
    assert retried["project_id"] == project_id
    assert dispatched == [retried["id"]]
    assert client.post(f"/v1/jobs/{job['id']}/retry").status_code == 409
    with pytest.raises(InterruptedError):
        _complete(job["id"], ScoreProject.model_validate(project))
    run_fake_job(retried["id"])
    result = client.get(f"/v1/projects/{project_id}").json()
    assert result["score_name"] == project["score_name"]
    assert len(result["notes"]) == 11


def test_invalid_draft_source_does_not_start_job() -> None:
    assert client.post("/v1/projects", json={"upload_id": "missing"}).status_code == 404
    project = draft()
    other = draft()
    response = client.post("/v1/jobs", json={
        "upload_id": other["project_group_id"], "project_id": project["project_id"],
    })
    assert response.status_code == 409
