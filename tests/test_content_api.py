"""Tests for content API and static file mounting."""
from fastapi.testclient import TestClient
from backend.main import app


def test_media_mount_registered():
    """StaticFiles mount /media зарегистрирован в приложении."""
    mounts = [r.path for r in app.routes if getattr(r, "path", "") == "/media"]
    assert "/media" in mounts
