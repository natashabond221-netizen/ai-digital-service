"""Клиент Instagram Graph API: рилс, карусель, ожидание обработки, ошибки (спека 2026-11-18)."""
from __future__ import annotations

import asyncio
from urllib.parse import parse_qs

import httpx
import pytest

from backend.services import instagram_graph as ig
from backend.services.instagram_graph import GraphError, InstagramGraph


class FakeGraph:
    """Отвечает как Graph API; status_codes — очередь ответов на опрос контейнера."""

    def __init__(self, status_codes=None, fail_on=None):
        self.calls: list[tuple[str, str, dict]] = []
        self.status_codes = list(status_codes or [])
        self.fail_on = fail_on
        self.n = 0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path.split("/v21.0/", 1)[1]
        params = dict(req.url.params) if req.method == "GET" else {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
        assert params.pop("access_token") == "tok"
        self.calls.append((req.method, path, params))
        if self.fail_on and self.fail_on in path:
            return httpx.Response(400, json={"error": {"message": "Invalid parameter", "error_user_msg": "Видео слишком длинное"}})
        if req.method == "POST" and path.endswith("/media"):
            self.n += 1
            return httpx.Response(200, json={"id": f"c{self.n}"})
        if req.method == "POST" and path.endswith("/media_publish"):
            return httpx.Response(200, json={"id": "m1"})
        if params.get("fields") == "status_code,status":
            code = self.status_codes.pop(0) if self.status_codes else "FINISHED"
            return httpx.Response(200, json={"status_code": code, "status": code})
        if params.get("fields") == "permalink":
            return httpx.Response(200, json={"permalink": "https://www.instagram.com/reel/abc/"})
        return httpx.Response(200, json={"username": "gobunovmikhail", "followers_count": 144, "media_count": 16})


@pytest.fixture()
def fake(monkeypatch):
    def install(**kw):
        f = FakeGraph(**kw)
        monkeypatch.setattr(ig, "_http", lambda t: httpx.AsyncClient(transport=httpx.MockTransport(f)))

        async def no_sleep(_s):
            return None
        monkeypatch.setattr(ig.asyncio, "sleep", no_sleep)
        return f
    return install


def run(coro):
    return asyncio.run(coro)


def test_рилс_контейнер_ожидание_публикация(fake):
    f = fake(status_codes=["IN_PROGRESS", "IN_PROGRESS", "FINISHED"])
    steps = []
    g = InstagramGraph("tok", "17841", log=steps.append)
    out = run(g.publish("reel", [{"url": "https://x/v.mp4", "type": "video"}], "Подпись #тег",
                        cover_url="https://x/c.jpg", collaborators=["ai_digital_service_1.0"]))
    assert out == {"id": "m1", "permalink": "https://www.instagram.com/reel/abc/"}
    method, path, params = f.calls[0]
    assert (method, path) == ("POST", "17841/media")
    assert params["media_type"] == "REELS" and params["video_url"] == "https://x/v.mp4"
    assert params["caption"] == "Подпись #тег" and params["share_to_feed"] == "true"
    assert params["cover_url"] == "https://x/c.jpg" and params["collaborators"] == "ai_digital_service_1.0"
    polls = [c for c in f.calls if c[2].get("fields") == "status_code,status"]
    assert len(polls) == 3
    assert ("POST", "17841/media_publish") == f.calls[-2][:2] and f.calls[-2][2]["creation_id"] == "c1"
    # ключ не попадает в журнал шагов
    assert all("access_token" not in s.get("args", {}) for s in steps)
    assert any(s["call"] == "POST 17841/media_publish" for s in steps)


def test_карусель_слайды_потом_общий_контейнер(fake):
    f = fake()
    g = InstagramGraph("tok", "17841")
    media = [{"url": "https://x/1.mp4", "type": "video"}, {"url": "https://x/2.jpg", "type": "image"},
             {"url": "https://x/3.mp4", "type": "video"}]
    run(g.publish("carousel", media, "Карусель"))
    creates = [c[2] for c in f.calls if c[0] == "POST" and c[1].endswith("/media")]
    assert creates[0] == {"is_carousel_item": "true", "media_type": "VIDEO", "video_url": "https://x/1.mp4"}
    assert creates[1] == {"is_carousel_item": "true", "image_url": "https://x/2.jpg"}
    assert creates[3]["media_type"] == "CAROUSEL" and creates[3]["children"] == "c1,c2,c3"
    assert creates[3]["caption"] == "Карусель"


def test_карусель_из_одного_слайда_не_отправляется(fake):
    f = fake()
    with pytest.raises(GraphError, match="от 2 до 10"):
        run(InstagramGraph("tok", "17841").publish("carousel", [{"url": "u", "type": "image"}], "x"))
    assert f.calls == []


def test_ошибка_обработки_видео_не_публикует(fake):
    f = fake(status_codes=["IN_PROGRESS", "ERROR"])
    with pytest.raises(GraphError, match="не принял файл"):
        run(InstagramGraph("tok", "17841").publish("reel", [{"url": "u", "type": "video"}], "x"))
    assert not any(c[1].endswith("media_publish") for c in f.calls)


def test_долгая_обработка_обрывается(fake, monkeypatch):
    fake(status_codes=["IN_PROGRESS"] * 1000)
    monkeypatch.setattr(ig, "MAX_WAIT_S", 15.0)
    with pytest.raises(GraphError, match="дольше"):
        run(InstagramGraph("tok", "17841").publish("image", [{"url": "u", "type": "image"}], "x"))


def test_отказ_graph_с_понятным_текстом(fake):
    fake(fail_on="/media")
    steps = []
    with pytest.raises(GraphError, match="Видео слишком длинное"):
        run(InstagramGraph("tok", "17841", log=steps.append).publish("reel", [{"url": "u", "type": "video"}], "x"))
    assert steps[-1]["error"] == "Видео слишком длинное"


def test_сеть_недоступна_это_graph_error(monkeypatch):
    def boom(req):
        raise httpx.ConnectError("timeout")
    monkeypatch.setattr(ig, "_http", lambda t: httpx.AsyncClient(transport=httpx.MockTransport(boom)))
    with pytest.raises(GraphError, match="недоступен"):
        run(InstagramGraph("tok", "17841").account())


def test_аккаунт(fake):
    fake()
    assert run(InstagramGraph("tok", "17841").account())["followers_count"] == 144
