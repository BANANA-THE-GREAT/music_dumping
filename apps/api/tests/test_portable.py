from pathlib import Path

import pytest
from app.config import get_settings
from app.main import create_app
from fastapi.testclient import TestClient


def test_portable_static_web_and_api_prefix_without_modifying_openapi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    web_dir = tmp_path / "web"
    web_dir.mkdir()
    (web_dir / "index.html").write_text(
        "<!doctype html><title>拾音便携版</title>", encoding="utf-8"
    )

    monkeypatch.setenv("VSS_STATIC_WEB_DIR", str(web_dir))
    get_settings.cache_clear()
    try:
        portable_app = create_app()
        client = TestClient(portable_app)

        index_resp = client.get("/")
        assert index_resp.status_code == 200
        assert "拾音便携版" in index_resp.text

        health_resp = client.get("/api/health/live")
        assert health_resp.status_code == 200
        assert health_resp.json()["service"] == "api"

        projects_resp = client.get("/api/v1/projects")
        assert projects_resp.status_code == 200
        assert isinstance(projects_resp.json(), list)

        # Mounted /api routes must not pollute OpenAPI schema.
        schema = portable_app.openapi()
        assert all(not path.startswith("/api/") for path in schema["paths"])
    finally:
        monkeypatch.delenv("VSS_STATIC_WEB_DIR", raising=False)
        get_settings.cache_clear()
