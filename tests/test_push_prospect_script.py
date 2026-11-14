"""Скрипт скилла /b2b-kp, который кладёт разбор в Inbox."""
from __future__ import annotations

import base64
import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / ".claude/skills/b2b-kp/scripts/push_prospect.py"
spec = importlib.util.spec_from_file_location("push_prospect", SCRIPT)
pp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pp)


def test_разбор_уходит_в_панель_с_паролем(tmp_path, monkeypatch):
    got = {}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            got["path"] = self.path
            got["auth"] = self.headers["Authorization"]
            got["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            body = json.dumps({"id": "1", "name": got["body"]["name"], "status": "researched"}).encode()
            self.send_response(200); self.end_headers(); self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    f = tmp_path / "razbor.json"
    f.write_text(json.dumps({"source": "2gis", "source_id": "1", "name": "Рондо"}), encoding="utf-8")
    monkeypatch.setenv("PANEL_API_BASE", f"http://127.0.0.1:{srv.server_port}")
    monkeypatch.setenv("PANEL_USER", "m")
    monkeypatch.setenv("PANEL_PASSWORD", "секрет")
    assert pp.push(str(f), env_file=tmp_path / "нет.env") is True
    assert got["path"] == "/leads/prospects"
    assert base64.b64decode(got["auth"].split()[1]).decode() == "m:секрет"
    assert got["body"]["name"] == "Рондо"


def test_без_пароля_не_отправляет(tmp_path, monkeypatch):
    monkeypatch.delenv("PANEL_USER", raising=False)
    monkeypatch.delenv("PANEL_PASSWORD", raising=False)
    assert pp.push(str(tmp_path / "нет.json"), env_file=tmp_path / "нет.env") is False


def test_панель_недоступна_не_падает(tmp_path, monkeypatch):
    f = tmp_path / "razbor.json"
    f.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("PANEL_API_BASE", "http://127.0.0.1:9")
    monkeypatch.setenv("PANEL_USER", "m")
    monkeypatch.setenv("PANEL_PASSWORD", "p")
    assert pp.push(str(f), env_file=tmp_path / "нет.env") is False


def test_пароль_берётся_из_env_файла_и_только_panel(tmp_path, monkeypatch):
    for k in pp.PANEL_KEYS:
        monkeypatch.delenv(k, raising=False)
    env = tmp_path / ".env"
    env.write_text('KIE_API_KEY=чужой\nPANEL_USER=mihail\nPANEL_PASSWORD="с=равно"\n', encoding="utf-8")
    cfg = pp.panel_settings(env)
    assert cfg == {"PANEL_USER": "mihail", "PANEL_PASSWORD": "с=равно",
                   "PANEL_API_BASE": "https://api.aidigitalservice.ru"}


def test_письмо_уходит_в_карточку_разбора(tmp_path, monkeypatch):
    got = {}

    class H(BaseHTTPRequestHandler):
        def do_PUT(self):  # noqa: N802
            got["path"] = self.path
            got["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            body = json.dumps({"id": "p1", "name": "ЗМ", "status": "drafted"}).encode()
            self.send_response(200); self.end_headers(); self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    f = tmp_path / "letters.json"
    f.write_text(json.dumps({"variants": [{"approach": "А", "subject": "s", "body": "b"}]}), encoding="utf-8")
    monkeypatch.setenv("PANEL_API_BASE", f"http://127.0.0.1:{srv.server_port}")
    monkeypatch.setenv("PANEL_USER", "m")
    monkeypatch.setenv("PANEL_PASSWORD", "p")
    assert pp.push(str(f), env_file=tmp_path / "нет.env", prospect_id="p1") is True
    assert got["path"] == "/leads/prospects/p1/letters"
    assert got["body"]["variants"][0]["approach"] == "А"


def _server(got):
    class H(BaseHTTPRequestHandler):
        def _handle(self):
            got.append({"method": self.command, "path": self.path,
                        "auth": self.headers["Authorization"],
                        "body": json.loads(self.rfile.read(int(self.headers["Content-Length"])))})
            body = json.dumps({"id": "1", "name": "Рондо", "status": "researched"}).encode()
            self.send_response(200); self.end_headers(); self.wfile.write(body)

        do_POST = do_PUT = _handle  # noqa: N815

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_исполнитель_пишет_своим_ключом_через_runner_без_пароля(tmp_path, monkeypatch):
    """Исполнитель (kp-runner) знает только свой ключ: путь /runner, Bearer, пароль не нужен."""
    got: list[dict] = []
    srv = _server(got)
    f = tmp_path / "razbor.json"
    f.write_text(json.dumps({"source": "2gis", "source_id": "1", "name": "Рондо"}), encoding="utf-8")
    monkeypatch.setenv("PANEL_API_BASE", f"http://127.0.0.1:{srv.server_port}")
    monkeypatch.delenv("PANEL_USER", raising=False)
    monkeypatch.delenv("PANEL_PASSWORD", raising=False)
    monkeypatch.setenv("KP_RUNNER_TOKEN", "runner-key")
    assert pp.push(str(f), env_file=tmp_path / "нет.env") is True
    assert pp.push(str(f), env_file=tmp_path / "нет.env", prospect_id="abc") is True
    srv.shutdown()
    assert [(g["method"], g["path"]) for g in got] == [
        ("POST", "/runner/prospects"), ("PUT", "/runner/prospects/abc/letters")]
    assert all(g["auth"] == "Bearer runner-key" for g in got)
