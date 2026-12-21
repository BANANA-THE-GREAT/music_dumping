import time
from io import BytesIO

import pytest
from app.job_runner import recover_interrupted_thread_jobs
from app.main import app
from fastapi.testclient import TestClient

client = TestClient(app)


def create_test_upload() -> dict[str, object]:
    response = client.post(
        "/v1/uploads", files={"file": ("voice.wav", BytesIO(b"RIFF-test-audio"), "audio/wav")}
    )
    assert response.status_code == 201
    return response.json()


def test_upload_and_submit_job() -> None:
    upload = create_test_upload()
    response = client.post("/v1/jobs", json={"upload_id": upload["id"]})
    assert response.status_code == 202
    job = response.json()
    assert job["status"] in {"queued", "running"}
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        current = client.get(f"/v1/jobs/{job['id']}").json()
        if current["status"] == "completed":
            break
        time.sleep(0.03)
    assert current["status"] == "completed"
    project = client.get(f"/v1/projects/{current['project_id']}")
    assert project.status_code == 200
    assert len(project.json()["notes"]) == 11


def test_job_can_be_cancelled() -> None:
    upload = create_test_upload()
    job = client.post(
        "/v1/jobs", json={"upload_id": upload["id"], "options": {"auto_start": False}}
    ).json()
    response = client.post(f"/v1/jobs/{job['id']}/cancel")
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"

    retry = client.post(f"/v1/jobs/{job['id']}/retry")
    assert retry.status_code == 202
    assert retry.json()["upload_id"] == upload["id"]
    assert retry.json()["status"] == "queued"


def test_running_job_cannot_be_retried() -> None:
    upload = create_test_upload()
    job = client.post(
        "/v1/jobs", json={"upload_id": upload["id"], "options": {"auto_start": False}}
    ).json()
    assert client.post(f"/v1/jobs/{job['id']}/retry").status_code == 409
    assert client.post(f"/v1/jobs/{job['id']}/cancel").status_code == 200


def test_experimental_transcriber_is_an_explicit_job_option() -> None:
    upload = create_test_upload()
    response = client.post(
        "/v1/jobs",
        json={
            "upload_id": upload["id"],
            "options": {
                "separator": "demucs",
                "transcriber": "game_f0",
                "auto_start": False,
            },
        },
    )
    assert response.status_code == 202

    invalid = client.post(
        "/v1/jobs",
        json={"upload_id": upload["id"], "options": {"transcriber": "unknown"}},
    )
    assert invalid.status_code == 422


def test_unconfigured_experimental_transcriber_never_falls_back_to_fake(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import get_settings

    monkeypatch.setenv("VSS_GAME_MODEL_PATH", "/missing/game/model.pt")
    get_settings.cache_clear()
    upload = create_test_upload()
    job = client.post(
        "/v1/jobs",
        json={
            "upload_id": upload["id"],
            "options": {"separator": "demucs", "transcriber": "game_f0"},
        },
    ).json()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        job = client.get(f"/v1/jobs/{job['id']}").json()
        if job["status"] == "failed":
            break
        time.sleep(0.03)
    assert job["status"] == "failed"
    assert job["error_code"] == "EXPERIMENTAL_ENGINE_NOT_CONFIGURED"
    assert job["project_id"] is None
    get_settings.cache_clear()


def test_interrupted_local_job_becomes_retryable() -> None:
    upload = create_test_upload()
    job = client.post(
        "/v1/jobs", json={"upload_id": upload["id"], "options": {"auto_start": False}}
    ).json()
    assert recover_interrupted_thread_jobs() >= 1
    recovered = client.get(f"/v1/jobs/{job['id']}").json()
    assert recovered["status"] == "failed"
    assert recovered["error_code"] == "WORKER_RESTARTED"
    assert recovered["retryable"] is True


def test_rejects_unsupported_upload() -> None:
    response = client.post(
        "/v1/uploads", files={"file": ("notes.txt", BytesIO(b"not audio"), "text/plain")}
    )
    assert response.status_code == 415


def test_accepts_m4a_mime_variant_and_extension_fallback() -> None:
    m4a_resp = client.post(
        "/v1/uploads", files={"file": ("song.m4a", BytesIO(b"ftypM4A"), "audio/x-m4a")}
    )
    assert m4a_resp.status_code == 201
    assert m4a_resp.json()["content_type"] == "audio/x-m4a"

    octet_resp = client.post(
        "/v1/uploads",
        files={"file": ("track.m4a", BytesIO(b"ftypM4A"), "application/octet-stream")},
    )
    assert octet_resp.status_code == 201
    assert octet_resp.json()["content_type"] == "audio/mp4"

    bad_octet = client.post(
        "/v1/uploads",
        files={"file": ("malware.exe", BytesIO(b"MZ"), "application/octet-stream")},
    )
    assert bad_octet.status_code == 415


def test_rejects_job_for_unknown_upload() -> None:
    assert client.post("/v1/jobs", json={"upload_id": "missing"}).status_code == 404


def test_job_events_end_with_completed_state() -> None:
    upload = create_test_upload()
    job = client.post("/v1/jobs", json={"upload_id": upload["id"]}).json()
    with client.stream("GET", f"/v1/jobs/{job['id']}/events") as response:
        body = "".join(response.iter_text())
    assert response.status_code == 200
    assert "event: progress" in body
    assert '"status":"completed"' in body


def test_cancelled_job_cannot_be_overwritten_by_late_worker() -> None:
    from app.database import SessionLocal
    from app.job_runner import _complete, _fail, _progress
    from app.models import ProjectRecord
    from app.schemas import ScoreProject
    from vss_worker.fake import build_fake_project

    upload = create_test_upload()
    job = client.post(
        "/v1/jobs", json={"upload_id": upload["id"], "options": {"auto_start": False}}
    ).json()
    assert client.post(f"/v1/jobs/{job['id']}/cancel").status_code == 200
    document = ScoreProject.model_validate(
        build_fake_project(
            upload_id=upload["id"],
            file_name="test.wav",
            object_key="uploads/test.wav",
            progress=lambda *_: None,
        )
    )
    with pytest.raises(InterruptedError):
        _complete(job["id"], document)
    with pytest.raises(InterruptedError):
        _progress(job["id"], "rendering", 0.99)
    _fail(job["id"], "LATE_ERROR", "ignored")
    assert client.get(f"/v1/jobs/{job['id']}").json()["status"] == "cancelled"
    with SessionLocal() as session:
        assert session.get(ProjectRecord, document.project_id) is None
