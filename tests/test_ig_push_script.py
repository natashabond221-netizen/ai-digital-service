"""scripts/ig_push.py: файлы в публичную папку, ссылки в черновик, проверка форматов."""
from __future__ import annotations

import pytest

from scripts import ig_push


def _cfg(tmp_path, **kw):
    return {"IG_PUBLIC_DIR": str(tmp_path / "pub"), "IG_PUBLIC_BASE": "https://files.example.ru/ig", **kw}


def test_локальные_файлы_копируются_и_получают_ссылки(tmp_path):
    for n in ("1.mp4", "2.jpg", "cover.jpg"):
        (tmp_path / n).write_bytes(b"x")
    p = ig_push.build_payload("carousel", "Хук", [str(tmp_path / "1.mp4"), str(tmp_path / "2.jpg"),
                                                   "https://cdn.example.ru/3.mp4"],
                              _cfg(tmp_path), cover=str(tmp_path / "cover.jpg"), collab=["ai_digital_service_1.0"])
    assert [m["type"] for m in p["media"]] == ["video", "image", "video"]
    assert p["media"][0]["url"].startswith("https://files.example.ru/ig/") and p["media"][0]["url"].endswith("/1.mp4")
    assert p["media"][2]["url"] == "https://cdn.example.ru/3.mp4"
    post_dir = tmp_path / "pub" / p["media"][0]["url"].split("/")[-2]
    assert sorted(x.name for x in post_dir.iterdir()) == ["1.mp4", "2.jpg", "cover.jpg"]
    assert p["cover_url"].endswith("/cover.jpg") and p["collaborators"] == ["ai_digital_service_1.0"]


@pytest.mark.parametrize("name", ["a.png", "a.webp", "a.gif"])
def test_неподходящий_формат(tmp_path, name):
    (tmp_path / name).write_bytes(b"x")
    with pytest.raises(ValueError, match="не примет"):
        ig_push.build_payload("image", "x", [str(tmp_path / name)], _cfg(tmp_path))


def test_без_публичного_адреса_не_отправляет(tmp_path):
    (tmp_path / "1.mp4").write_bytes(b"x")
    cfg = _cfg(tmp_path)
    del cfg["IG_PUBLIC_BASE"]
    with pytest.raises(ValueError, match="IG_PUBLIC_BASE"):
        ig_push.build_payload("reel", "x", [str(tmp_path / "1.mp4")], cfg)


def test_адрес_папки_по_умолчанию(tmp_path, monkeypatch):
    for k in ig_push.KEYS:
        monkeypatch.delenv(k, raising=False)
    assert ig_push.load_settings(tmp_path / "нет.env")["IG_PUBLIC_BASE"] == "https://files.aidigitalservice.ru"


def test_env_читает_только_свои_ключи(tmp_path, monkeypatch):
    for k in ig_push.KEYS:
        monkeypatch.delenv(k, raising=False)
    env = tmp_path / ".env"
    env.write_text("PANEL_USER=u\nPANEL_PASSWORD='p'\nINSTAGRAM_ACCESS_TOKEN=секрет\nIG_PUBLIC_BASE=https://f.ru\n")
    cfg = ig_push.load_settings(env)
    assert cfg["PANEL_USER"] == "u" and cfg["PANEL_PASSWORD"] == "p" and cfg["IG_PUBLIC_BASE"] == "https://f.ru"
    assert "INSTAGRAM_ACCESS_TOKEN" not in cfg


def test_нет_пароля_панели_не_шлёт(tmp_path):
    assert ig_push.send({"kind": "reel"}, {"PANEL_API_BASE": "https://x"}) is None
