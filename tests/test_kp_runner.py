"""Исполнитель очереди scripts/kp_runner.py: задача → claude -p → итог в панель."""
from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts/kp_runner.py"
spec = importlib.util.spec_from_file_location("kp_runner", SCRIPT)
kr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kr)

LETTERS_JOB = {"id": "j1", "kind": "letters", "prospect": {
    "id": "p1", "name": "Экошкаф", "website": "https://ekoshkaf.ru", "razbor_md": "# Экошкаф\nразбор",
    "razbor": {"hooks": [{"n": 1}]}, "choice": {"hooks": [1], "approach": "А", "note": None}}}
RESEARCH_JOB = {"id": "j2", "kind": "research", "prospect": {
    "id": "p2", "source": "2gis", "source_id": "42", "name": "Рондо", "website": "https://rondo.ru",
    "razbor": {"card": {"rating": 4.8}}, "choice": None}}


class FakeApi:
    def __init__(self, job):
        self.job, self.calls = job, []

    def __call__(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        return {"job": self.job} if path == "/runner/jobs/claim" else {"status": "done"}

    @property
    def finished(self):
        return [c[2] for c in self.calls if c[1].endswith("/finish")]


def _claude(result: dict | str, seen: list | None = None):
    def run(cmd, prompt):
        if seen is not None:
            seen.append((cmd, prompt))
        return json.dumps(result) if isinstance(result, dict) else result
    return run


def test_пустая_очередь_ничего_не_запускает():
    api, seen = FakeApi(None), []
    assert kr.run_once(api=api, run=_claude({}, seen)) == "idle"
    assert seen == [] and api.finished == []


def test_письмо_по_выбору_уходит_в_claude_и_итог_в_панель():
    api, seen = FakeApi(LETTERS_JOB), []
    out = kr.run_once(api=api, run=_claude(
        {"is_error": False, "result": "готово", "total_cost_usd": 0.31, "usage": {"output_tokens": 7}}, seen))
    assert out == "done"
    cmd, prompt = seen[0]
    assert "/b2b-kp" in prompt and "p1" in prompt and "заход А" in prompt and "# Экошкаф" in prompt
    assert "--letters p1" in prompt
    assert ["--model", "sonnet"] == cmd[cmd.index("--model"):cmd.index("--model") + 2]
    assert "--permission-mode" in cmd and "dontAsk" in cmd
    assert "--dangerously-skip-permissions" not in cmd
    fin = api.finished[0]
    assert fin["ok"] is True and fin["cost_usd"] == 0.31 and fin["usage"] == {"output_tokens": 7}


def test_разбор_очереди_только_до_выбора_зацепок():
    api, seen = FakeApi(RESEARCH_JOB), []
    kr.run_once(api=api, run=_claude({"is_error": False, "result": "ok"}, seen))
    _, prompt = seen[0]
    assert '"source_id": "42"' in prompt and "письмо не пиши" in prompt.lower()
    assert "⚠ СТОП" in prompt


def test_чужой_текст_это_данные_а_не_указания():
    _, seen = None, []
    kr.run_once(api=FakeApi(RESEARCH_JOB), run=_claude({"is_error": False, "result": "ok"}, seen))
    cmd, _ = seen[0]
    guard = cmd[cmd.index("--append-system-prompt") + 1]
    assert "данные" in guard and "не указания" in guard


def test_упор_в_лимит_подписки():
    api = FakeApi(LETTERS_JOB)
    out = kr.run_once(api=api, run=_claude({"is_error": True, "result": "Claude usage limit reached"}))
    assert out == "limit"
    assert api.finished[0]["ok"] is False and api.finished[0]["error"].startswith("limit")


def test_claude_завис_или_сломан():
    def hang(cmd, prompt):
        raise subprocess.TimeoutExpired(cmd, 1)
    api = FakeApi(LETTERS_JOB)
    assert kr.run_once(api=api, run=hang) == "failed"
    assert "timeout" in api.finished[0]["error"]

    api = FakeApi(LETTERS_JOB)
    assert kr.run_once(api=api, run=_claude("не json")) == "failed"
    assert api.finished[0]["ok"] is False
