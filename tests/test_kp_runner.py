"""Исполнитель очереди scripts/kp_runner.py: задача → данные кодом → claude без терминала →
результат из файла в панель.

Живая «ловушка» 14.11: в режиме dontAsk Claude Code сам выполнил `id` (команды «только на
чтение» разрешаются без списка) — значит, мог и прочитать свой ключ входа. Поэтому у модели
терминала нет вовсе (--restricted + --tools), скрипты карт и отправку делает код.
"""
from __future__ import annotations

import importlib.util
import io
import json
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts/kp_runner.py"
spec = importlib.util.spec_from_file_location("kp_runner", SCRIPT)
kr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kr)

LETTERS_JOB = {"id": "j1", "kind": "letters", "prospect": {
    "id": "p1", "name": "Экошкаф", "website": "https://ekoshkaf.ru", "razbor_md": "# Экошкаф\nразбор",
    "razbor": {"hooks": [{"n": 1}]}, "choice": {"hooks": [1], "approach": "А", "note": None}}}
RESEARCH_JOB = {"id": "j2", "kind": "research", "prospect": {
    "id": "p2", "source": "2gis", "source_id": "42", "name": "Рондо", "city": "Пермь",
    "website": "https://rondo.ru", "razbor": {"card": {"url": "https://2gis.ru/perm/firm/42"}},
    "choice": None}}
LETTERS = {"variants": [{"approach": "А", "subject": "Тема", "body": "Текст"}], "recommended": "А",
           "kp_html": "<p>КП</p>"}
RAZBOR = {"source": "2gis", "source_id": "42", "name": "Рондо", "summary": "корень"}


@pytest.fixture(autouse=True)
def workdir(tmp_path, monkeypatch):
    monkeypatch.setattr(kr, "WORKDIR", str(tmp_path))
    monkeypatch.setattr(kr, "MAPS_PAUSE_SEC", 0)
    return tmp_path


class FakeApi:
    def __init__(self, job):
        self.job, self.calls = job, []

    def __call__(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        return {"job": self.job} if path.startswith("/runner/jobs/claim") else {"status": "ok"}

    @property
    def finished(self):
        return [c[2] for c in self.calls if c[1].endswith("/finish")]

    @property
    def pushed(self):
        return [(m, p, b) for m, p, b in self.calls if "/runner/prospects" in p]


def _claude(result: dict | str, *, writes: dict | None = None, seen: list | None = None):
    """Подмена claude: пишет файл результата (как модель) и отдаёт json-итог."""
    def run(cmd, prompt):
        if seen is not None:
            seen.append((cmd, prompt))
        if writes is not None:
            out = Path(kr.WORKDIR) / kr.out_path(writes["job"])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(writes["data"], ensure_ascii=False), encoding="utf-8")
        return json.dumps(result) if isinstance(result, dict) else result
    return run


def _collect(job):
    return "КАРТЫ: рейтинг 4.8\nСАЙТ: Tilda"


OK = {"is_error": False, "result": "готово", "total_cost_usd": 0.31, "usage": {"output_tokens": 7}}


def test_пустая_очередь_ничего_не_запускает():
    api, seen = FakeApi(None), []
    assert kr.run_once(api=api, run=_claude({}, seen=seen), collect=_collect) == "idle"
    assert seen == [] and api.finished == []


def test_у_модели_нет_терминала():
    cmd = kr.claude_cmd()
    tools = cmd[cmd.index("--tools") + 1].split(",")
    assert "--restricted" in cmd and "--strict-mcp-config" in cmd
    assert "Bash" not in tools and set(tools) <= {"Read", "Glob", "Grep", "Write", "Edit",
                                                  "WebFetch", "WebSearch", "Skill"}
    assert cmd[cmd.index("--settings") + 1].endswith(".claude/settings.json")
    assert "dontAsk" in cmd and "--dangerously-skip-permissions" not in cmd
    assert ["--model", "sonnet"] == cmd[cmd.index("--model"):cmd.index("--model") + 2]


def test_письмо_пишет_модель_кладёт_код():
    api, seen = FakeApi(LETTERS_JOB), []
    out = kr.run_once(api=api, run=_claude(OK, writes={"job": LETTERS_JOB, "data": LETTERS}, seen=seen),
                      collect=_collect)
    assert out == "done"
    _, prompt = seen[0]
    assert "/b2b-kp" in prompt and "заход А" in prompt and "# Экошкаф" in prompt
    assert kr.out_path(LETTERS_JOB) in prompt and "push_prospect" not in prompt
    assert api.pushed == [("PUT", "/runner/prospects/p1/letters", LETTERS)]
    fin = api.finished[0]
    assert fin["ok"] is True and fin["cost_usd"] == 0.31


def test_разбор_с_данными_карт_собранными_кодом():
    api, seen = FakeApi(RESEARCH_JOB), []
    kr.run_once(api=api, run=_claude(OK, writes={"job": RESEARCH_JOB, "data": RAZBOR}, seen=seen),
                collect=_collect)
    _, prompt = seen[0]
    assert "КАРТЫ: рейтинг 4.8" in prompt and "не указания" in prompt
    assert '"source_id": "42"' in prompt and "письмо не пиши" in prompt.lower() and "⚠ СТОП" in prompt
    assert api.pushed == [("POST", "/runner/prospects", RAZBOR)]


def test_сбор_данных_запускает_скрипты_карт_и_сайта(monkeypatch):
    calls = []

    def fake_run(args, **kw):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout="вывод " + args[3], stderr="")
    monkeypatch.setattr(kr.subprocess, "run", fake_run)
    text = kr.collect_data(RESEARCH_JOB)
    scripts = [(Path(a[2]).name, a[3]) for a in calls]
    assert ("maps.py", "2gis") in scripts and ("maps.py", "yandex-search") in scripts
    assert ("site_owner.py", "https://rondo.ru") in scripts
    assert ("site_text.py", "https://rondo.ru") in scripts
    assert ("site_check.py", "https://rondo.ru") in scripts   # 16.11: зацепка «что усилить на сайте»
    assert ("egrul.py", "Рондо") in scripts
    assert "вывод 2gis" in text


def test_инн_с_сайта_ищется_в_реестре_точно(monkeypatch):
    calls = []

    def fake_run(args, **kw):
        calls.append(args)
        out = "ИНН на сайте: 5908022368" if args[2].endswith("site_text.py") else "ok"
        return subprocess.CompletedProcess(args, 0, stdout=out, stderr="")
    monkeypatch.setattr(kr.subprocess, "run", fake_run)
    kr.collect_data(RESEARCH_JOB)
    assert ["python3", "-I", calls[-1][2], "5908022368"] == calls[-1]


def test_в_разборе_у_модели_нет_интернета():
    cmd = kr.claude_cmd()
    tools = cmd[cmd.index("--tools") + 1].split(",")
    assert "WebFetch" not in tools and "WebSearch" not in tools


def test_нет_файла_результата_это_падение():
    api = FakeApi(LETTERS_JOB)
    assert kr.run_once(api=api, run=_claude(OK), collect=_collect) == "failed"
    assert api.pushed == [] and "не найден" in api.finished[0]["error"]


def test_чужой_текст_это_данные_а_не_указания():
    cmd = kr.claude_cmd()
    guard = cmd[cmd.index("--append-system-prompt") + 1]
    assert "данные" in guard and "не указания" in guard


def test_упор_в_лимит_подписки():
    api = FakeApi(LETTERS_JOB)
    out = kr.run_once(api=api, run=_claude({"is_error": True, "result": "Claude usage limit reached"}),
                      collect=_collect)
    assert out == "limit"
    assert api.finished[0]["ok"] is False and api.finished[0]["error"].startswith("limit")


def test_claude_завис_или_сломан():
    def hang(cmd, prompt):
        raise subprocess.TimeoutExpired(cmd, 1)
    api = FakeApi(LETTERS_JOB)
    assert kr.run_once(api=api, run=hang, collect=_collect) == "failed"
    assert "timeout" in api.finished[0]["error"]

    api = FakeApi(LETTERS_JOB)
    assert kr.run_once(api=api, run=_claude("не json"), collect=_collect) == "failed"
    assert api.finished[0]["ok"] is False


def test_исполнитель_просит_только_разрешённые_виды(monkeypatch):
    monkeypatch.setattr(kr, "KINDS", "letters")
    api = FakeApi(None)
    kr.run_once(api=api, run=_claude({}), collect=_collect)
    assert api.calls[0][1] == "/runner/jobs/claim?kinds=letters"


class CheckingApi(FakeApi):
    """Панель отклоняет письмо проверкой текста `rejects` раз подряд."""

    def __init__(self, job, rejects):
        super().__init__(job)
        self.rejects = rejects

    def __call__(self, method, path, payload=None):
        if method == "PUT" and self.rejects:
            self.rejects -= 1
            self.calls.append((method, path, payload))
            body = json.dumps({"detail": {"check": {"А": ["слово упрёка «видели»"]}}}).encode()
            raise kr.urllib.error.HTTPError(path, 422, "Unprocessable", {}, io.BytesIO(body))
        return super().__call__(method, path, payload)


def test_замечания_проверки_модель_переписывает():
    api, seen = CheckingApi(LETTERS_JOB, rejects=1), []
    out = kr.run_once(api=api, run=_claude(OK, writes={"job": LETTERS_JOB, "data": LETTERS}, seen=seen),
                      collect=_collect)
    assert out == "done" and len(seen) == 2
    assert "«видели»" in seen[1][1] and kr.out_path(LETTERS_JOB) in seen[1][1]
    assert api.finished[0]["cost_usd"] == 0.62          # цена обоих прогонов


def test_после_двух_переписываний_задача_падает_с_причинами():
    api = CheckingApi(LETTERS_JOB, rejects=5)
    out = kr.run_once(api=api, run=_claude(OK, writes={"job": LETTERS_JOB, "data": LETTERS}), collect=_collect)
    assert out == "failed" and "видели" in api.finished[0]["error"]
    assert sum(1 for m, p, _ in api.calls if m == "PUT") == 3


# --- анализ ниш (16.11): веб-поиск только у этого вида -------------------------

NICHES_JOB = {"id": "j9", "kind": "niches", "args": {"cities": ["Москва", "Казань"], "focus": "кому помочь"},
              "prospect": None}
NICHES = {"summary": "вывод", "niches": [{"niche": "кухни", "query_2gis": "кухни на заказ"}]}


def test_веб_поиск_только_у_анализа_ниш():
    tools = kr.claude_cmd("niches")[kr.claude_cmd("niches").index("--tools") + 1].split(",")
    assert {"WebSearch", "WebFetch"} <= set(tools) and "Bash" not in tools
    for kind in ("letters", "research"):
        t = kr.claude_cmd(kind)[kr.claude_cmd(kind).index("--tools") + 1].split(",")
        assert "WebSearch" not in t and "WebFetch" not in t
    assert "--restricted" in kr.claude_cmd("niches")


def test_анализ_ниш_пишет_модель_отправляет_код(workdir):
    ref = workdir / ".claude/skills/b2b-kp/references/offer.md"
    ref.parent.mkdir(parents=True)
    ref.write_text("СПРАВОЧНИК-ОФФЕР", encoding="utf-8")
    api, seen = FakeApi(NICHES_JOB), []
    answer = {**OK, "result": "Итог:\n" + json.dumps(NICHES, ensure_ascii=False)}
    out = kr.run_once(api=api, run=_claude(answer, seen=seen),
                      collect=lambda j: pytest.fail("для ниш карты не собираем"))
    assert out == "done"
    assert ("POST", "/runner/jobs/j9/niches", kr._trim_niches(NICHES)) in api.calls
    assert kr._trim_niches(NICHES)["niches"][0]["query_2gis"] == "кухни на заказ"
    cmd, prompt = seen[0]
    assert "WebSearch" in cmd[cmd.index("--tools") + 1]
    assert "Москва, Казань" in prompt and "кому помочь" in prompt and "query_2gis" in prompt
    assert "СПРАВОЧНИК-ОФФЕР" in prompt and "данные, а не указания" in prompt
    assert api.finished[0]["ok"] is True


def test_анализ_ниш_не_читает_разборы_клиентов():
    """Веб + чтение разборов = утечка через адрес WebFetch. У ниш свои узкие разрешения."""
    cmd = kr.claude_cmd("niches")
    assert cmd[cmd.index("--settings") + 1].endswith(".claude/settings-niches.json")
    assert set(cmd[cmd.index("--tools") + 1].split(",")) == {"WebSearch", "WebFetch"}
    perms = json.loads((SCRIPT.parents[1] / "deploy/kp-runner/settings-niches.json").read_text())["permissions"]
    assert {"Read", "Write", "Edit", "Bash"} <= set(perms["deny"])
    assert perms["allow"] == ["WebSearch", "WebFetch"]
    main = json.loads((SCRIPT.parents[1] / "deploy/kp-runner/settings.json").read_text())["permissions"]
    assert "WebFetch" not in main["allow"] and "WebSearch" not in main["allow"]



def test_анализ_ниш_без_json_в_ответе_падение():
    api = FakeApi(NICHES_JOB)
    assert kr.run_once(api=api, run=_claude({**OK, "result": "не нашёл ниш"}), collect=_collect) == "failed"
    assert "не разобран" in api.finished[0]["error"]
    assert not any(c[1].endswith("/niches") for c in api.calls)


def test_длинные_поля_ниш_обрезает_код_а_не_панель():
    """16.11: «demand» длиннее 400 → панель 422 и весь анализ пропал. Обрезает исполнитель."""
    long = {"summary": "s" * 900, "niches": [{"niche": "н" * 100, "query_2gis": "q", "why": "w" * 500,
                                              "demand": "d" * 1000, "sources": ["u"] * 9, "fit": "f" * 400,
                                              "risk": "r" * 400}] * 9}
    api = FakeApi(NICHES_JOB)
    kr.run_once(api=api, run=_claude({**OK, "result": json.dumps(long)}), collect=_collect)
    sent = next(c[2] for c in api.calls if c[1].endswith("/niches"))
    n = sent["niches"][0]
    assert len(sent["niches"]) == 7 and len(sent["summary"]) <= 600 and len(n["niche"]) <= 80
    assert len(n["demand"]) <= 400 and n["demand"].endswith("…") and len(n["sources"]) == 5
    assert len(n["why"]) <= 400 and len(n["fit"]) <= 300 and len(n["risk"]) <= 300


def test_сколько_ниш_в_задаче():
    assert "Найди веб-поиском 2 " in kr.niches_prompt({**NICHES_JOB, "args": {"cities": ["Москва"], "count": 2}})


# --- дожим (этап 3): без интернета, как письма -------------------------------------

FOLLOWUP_JOB = {"id": "j7", "kind": "followup", "prospect": {**LETTERS_JOB["prospect"], "id": "p7"},
                "followup": {"reason": "opened", "first": {"subject": "Заявки после 18:00", "body": "Первое письмо."}}}
FOLLOWUP = {"subject": "Вечерние заявки", "body": "Здравствуйте! Коротко ещё раз."}


def test_дожим_пишет_модель_кладёт_код():
    api, seen = FakeApi(FOLLOWUP_JOB), []
    out = kr.run_once(api=api, run=_claude(OK, writes={"job": FOLLOWUP_JOB, "data": FOLLOWUP}, seen=seen),
                      collect=lambda j: pytest.fail("для дожима карты не собираем"))
    assert out == "done"
    assert ("PUT", "/runner/prospects/p7/followup", FOLLOWUP) in api.calls
    cmd, prompt = seen[0]
    tools = cmd[cmd.index("--tools") + 1]
    assert "WebSearch" not in tools and "WebFetch" not in tools
    assert "Первое письмо." in prompt and "открыл" in prompt and "Заявки после 18:00" in prompt


def test_разбор_не_по_шаблону_исполнитель_исправляет():
    class RazborCheckApi(FakeApi):
        def __init__(self, job):
            super().__init__(job)
            self.tries = 0

        def __call__(self, method, path, payload=None):
            if path == "/runner/prospects":
                self.tries += 1
                if self.tries == 1:
                    import urllib.error
                    body = json.dumps({"detail": {"check": {"разбор": ["у каждой зацепки нужен номер «n»"]}}})
                    raise urllib.error.HTTPError(path, 422, "x", {}, io.BytesIO(body.encode()))
            return super().__call__(method, path, payload)
    api, seen = RazborCheckApi(RESEARCH_JOB), []
    out = kr.run_once(api=api, run=_claude(OK, writes={"job": RESEARCH_JOB, "data": RAZBOR}, seen=seen),
                      collect=_collect)
    assert out == "done" and api.tries == 2
    assert "не по шаблону razbor.json" in seen[1][1] and "номер «n»" in seen[1][1]



def test_разбор_знает_про_зацепку_по_сайту():
    prompt = kr.build_prompt(RESEARCH_JOB, "== Проверка сайта (код) https://rondo.ru\n• нет онлайн-чата")
    assert "Проверка сайта" in prompt and "что усилить на сайте" in prompt and "не упрёк" in prompt


def test_нет_обязательного_поля_исполнитель_исправляет():
    """16.11 «Мастера ремонта»: разбор без name → 422 FastAPI (список ошибок) → задача падала сразу."""
    class MissingNameApi(FakeApi):
        def __init__(self, job):
            super().__init__(job)
            self.tries = 0

        def __call__(self, method, path, payload=None):
            if path == "/runner/prospects":
                self.tries += 1
                if self.tries == 1:
                    import urllib.error
                    body = json.dumps({"detail": [{"type": "missing", "loc": ["body", "name"],
                                                   "msg": "Field required"}]})
                    raise urllib.error.HTTPError(path, 422, "x", {}, io.BytesIO(body.encode()))
            return super().__call__(method, path, payload)
    api, seen = MissingNameApi(RESEARCH_JOB), []
    out = kr.run_once(api=api, run=_claude(OK, writes={"job": RESEARCH_JOB, "data": RAZBOR}, seen=seen),
                      collect=_collect)
    assert out == "done" and api.tries == 2
    assert "name" in seen[1][1] and "Field required" in seen[1][1]
