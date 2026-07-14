"""Тесты API-роутера /screenwriter."""
from fastapi.testclient import TestClient

from backend.agents.content.factory.script_schemas import Beat, Script
from backend.main import app


def _script():
    return Script(mode="sales_reels", topic="t", logline="l", tone="w", message="m",
                  pain="p", beats=[Beat(index=i, purpose="p", action="a") for i in range(3)])


def test_post_scripts_returns_three(monkeypatch):
    async def _fake_run(**kw):
        return {"variant_group": "vg-1", "script_ids": ["id0", "id1", "id2"],
                "scripts": [_script(), _script(), _script()]}

    monkeypatch.setattr("backend.api.screenwriter.screenwriter_run", _fake_run)
    monkeypatch.setattr("backend.api.screenwriter._persist_provider_flags",
                        lambda *a, **k: None)
    c = TestClient(app)
    r = c.post("/screenwriter/scripts",
               json={"mode": "sales_reels", "topic": "t", "aspect_ratio": "9:16"})
    assert r.status_code == 200
    body = r.json()
    assert body["variant_group"] == "vg-1"
    assert len(body["scripts"]) == 3
    assert body["scripts"][0]["script_id"] == "id0"  # id для выбора в UI


def test_post_scripts_rejects_unknown_mode():
    c = TestClient(app)
    r = c.post("/screenwriter/scripts",
               json={"mode": "tiktok_dance", "topic": "t", "aspect_ratio": "9:16"})
    assert r.status_code == 400
    assert "режим" in r.json()["detail"] or "mode" in r.json()["detail"].lower()


def test_choose_calls_repo(monkeypatch):
    seen = {}

    def _fake_choose(*, variant_group, script_id, session_factory=None):
        seen["vg"] = variant_group
        seen["sid"] = script_id

    monkeypatch.setattr("backend.api.screenwriter.choose_script", _fake_choose)
    c = TestClient(app)
    r = c.post("/screenwriter/scripts/vg-9/choose", json={"script_id": "sid-7"})
    assert r.status_code == 200
    assert seen == {"vg": "vg-9", "sid": "sid-7"}


def test_regenerate_returns_new_group(monkeypatch):
    async def _fake_run(**kw):
        return {"variant_group": "vg-new", "scripts": [_script(), _script(), _script()]}

    monkeypatch.setattr("backend.api.screenwriter.screenwriter_run", _fake_run)
    c = TestClient(app)
    r = c.post("/screenwriter/scripts/vg-old/regenerate",
               json={"mode": "sales_reels", "topic": "t", "aspect_ratio": "9:16"})
    assert r.status_code == 200
    assert r.json()["variant_group"] == "vg-new"


def test_patch_calls_repo(monkeypatch):
    seen = {}

    def _fake_patch(*, script_id, edits, session_factory=None):
        seen["sid"] = script_id
        seen["edits"] = edits

    monkeypatch.setattr("backend.api.screenwriter.patch_script", _fake_patch)
    c = TestClient(app)
    r = c.patch("/screenwriter/scripts/sid-5", json={"edits": {"logline": "новый"}})
    assert r.status_code == 200
    assert seen["sid"] == "sid-5"
    assert seen["edits"] == {"logline": "новый"}
