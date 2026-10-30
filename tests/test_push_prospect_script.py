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
    assert pp.push(str(f)) is True
    assert got["path"] == "/leads/prospects"
    assert base64.b64decode(got["auth"].split()[1]).decode() == "m:секрет"
    assert got["body"]["name"] == "Рондо"


def test_без_пароля_не_отправляет(tmp_path, monkeypatch):
    monkeypatch.delenv("PANEL_USER", raising=False)
    monkeypatch.delenv("PANEL_PASSWORD", raising=False)
    assert pp.push(str(tmp_path / "нет.json")) is False


def test_панель_недоступна_не_падает(tmp_path, monkeypatch):
    f = tmp_path / "razbor.json"
    f.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("PANEL_API_BASE", "http://127.0.0.1:9")
    monkeypatch.setenv("PANEL_USER", "m")
    monkeypatch.setenv("PANEL_PASSWORD", "p")
    assert pp.push(str(f)) is False
