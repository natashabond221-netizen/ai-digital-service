"""Узлы графа ассистента. Модель только понимает фразу; план, цену и подтверждение — код.

Каждый узел пишет шаг в assistant_steps: Input → Reasoning → Tool Call → Output.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime
from typing import Any

from loguru import logger
from sqlalchemy import func, select

import backend.db.session as session_module
from backend.agents.assistant.state import AssistantState
from backend.db.models import AssistantStep, AssistantTask
from backend.mcp import aids_panel
from backend.services.prospect_tracking import MSK

WEEKDAYS = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")


def _today() -> str:
    """«Сегодня: 2026-11-17, вторник (МСК).» — чтобы модель считала «в четверг» от сегодня."""
    now = datetime.now(MSK)
    return f"\n\nСегодня: {now:%Y-%m-%d}, {WEEKDAYS[now.weekday()]} (МСК)."

INTENTS = {"find_companies", "research", "report", "queue", "question", "niche_research", "calls", "call_result",
           "voice", "unknown"}
RESEARCH_MAX = 10   # за одну команду — бережём лимит подписки исполнителя

SYSTEM = """Ты разбираешь команду владельца агентства для его ассистента. Верни ТОЛЬКО JSON:
{"intent": "...", "params": {...}, "reasoning": "одна фраза почему", "question": null}

intent — одно из:
- find_companies — найти компании на картах. params: niche (ниша словами, как ищут на картах),
  cities (список городов), count (карточек на город, по умолчанию 30), only_site (true, если не
  сказано «и без сайта»), research_after (если просит «разбор/разбери» найденных — сколько отдать
  на разбор, по умолчанию 3; иначе 0), niche_n (если ссылается на «нишу N» из анализа ниже — N;
  тогда niche и cities можно не заполнять).
- research — разобрать карточки из очереди. params: count (сколько), city (город или null).
- report — отчёт/воронка/что за период. params: days (1 — вчера/сегодня, 7 — неделя, 30 — месяц).
- queue — что в очереди, чем занят исполнитель (просто «что в очереди»). params: {}.
- niche_research — проанализировать ниши, рынок, спрос, «кому мы можем помочь», «дай перспективные
  ниши». params: cities (список городов), focus (что важно Михаилу, коротко, или null), count
  (сколько ниш просит, по умолчанию 3; «2-3» → 3).
- calls — «кому позвонить», «список звонков». params: {}.
- call_result — Михаил рассказывает итог своего звонка компании. params: company (название, как
  сказал), outcome (итог коротко, его словами), remind_at (когда напомнить перезвонить: ISO по
  Москве «2026-11-20T11:00», без часа — «2026-11-20»; не сказал — null). Даты считай от «Сегодня» ниже.
- voice — «отвечай голосом» / «отвечай текстом», «выключи голос». params: on (true — голосом, false — текстом).
- question — любой другой вопрос о наших делах, данных, клиентах, совет («что за ниши в очереди?»,
  «кому написать первым?», «почему так мало ответов?»). params: {}.
- unknown — непонятно, что сделать. question: один короткий вопрос.
Не выдумывай города и ниши, которых нет в команде."""


def log_step(task_id: str, node: str, *, input: dict | None = None, reasoning: str | None = None,
             tool_call: dict | None = None, output: dict | None = None, error: str | None = None,
             started: float | None = None) -> None:
    """Пишет шаг графа в журнал assistant_steps."""
    tid = uuid.UUID(task_id)
    with session_module.SessionLocal() as db:
        n = (db.scalar(select(func.count()).select_from(AssistantStep).where(AssistantStep.task_id == tid)) or 0) + 1
        db.add(AssistantStep(task_id=tid, n=n, node=node, input=input, reasoning=reasoning,
                             tool_call=tool_call, output=output, error=error,
                             ms=int((time.monotonic() - started) * 1000) if started else None))
        db.commit()


def update_task(task_id: str, **fields: Any) -> None:
    """Обновляет строку задачи."""
    with session_module.SessionLocal() as db:
        t = db.get(AssistantTask, uuid.UUID(task_id))
        for k, v in fields.items():
            setattr(t, k, v)
        db.commit()


def _parse(text: str) -> dict[str, Any]:
    """JSON из ответа модели (допускает обёртку ```json)."""
    m = re.search(r"\{.*\}", text, re.S)
    data = json.loads(m.group(0) if m else text)
    if not isinstance(data, dict):
        raise ValueError("ответ модели — не объект")
    return data


async def _last_niches() -> dict[str, Any]:
    try:
        return await aids_panel.call_tool("last_niches", {})
    except aids_panel.ToolFailed:
        return {}


def _niches_context(last: dict[str, Any]) -> str:
    if not last.get("niches"):
        return ""
    lines = [f"{n['n']}. {n['niche']} (запрос для карт: {n['query_2gis']})" for n in last["niches"]]
    return f"\n\nПоследний анализ ниш ({', '.join(last['cities'])}):\n" + "\n".join(lines)


def _resolve_niche(params: dict[str, Any], last: dict[str, Any]) -> dict[str, Any]:
    """«Ниша N» из последнего анализа → запрос для карт; города — из анализа, если не названы."""
    try:
        n = int(params.get("niche_n") or 0)
    except (TypeError, ValueError):
        n = 0
    hit = next((x for x in last.get("niches") or [] if x["n"] == n), None)
    if hit is None:
        return params
    return {**params, "niche": hit["query_2gis"], "cities": params.get("cities") or last.get("cities")}


async def understand(state: AssistantState, router: Any) -> AssistantState:
    """Модель раскладывает фразу в намерение и поля; сбой — честное «не понял»."""
    started = time.monotonic()
    last = await _last_niches()
    try:
        raw = await router.acomplete(prompt=state["raw_text"] + _niches_context(last) + _today(), task_type="assistant", system_prompt=SYSTEM,
                                     temperature=0, max_tokens=400, raise_on_exhausted=True,
                                     metadata={"task": "assistant_understand"})
        data = _parse(raw)
    except Exception as exc:  # noqa: BLE001 — сеть, модель, мусор вместо JSON
        logger.warning("assistant understand: {}", exc)
        log_step(state["task_id"], "understand", input={"text": state["raw_text"]}, error=str(exc)[:500],
                 started=started)
        reply = "Не понял команду — модель сейчас недоступна или ответила непонятно. Повторите текстом."
        update_task(state["task_id"], status="failed", reply=reply)
        return {"failed": True, "reply": reply}
    intent = data.get("intent") if data.get("intent") in INTENTS else "unknown"
    params = data.get("params") if isinstance(data.get("params"), dict) else {}
    if intent == "find_companies":
        params = _resolve_niche(params, last)
    question = data.get("question")
    if intent == "find_companies" and not (params.get("niche") and params.get("cities")):
        question = "Кого и в каком городе искать? Например: «10 мебельных в Казани с сайтом»."
    elif intent == "niche_research" and not params.get("cities"):
        question = "В каких городах смотреть ниши? Например: «Москва, Казань, Нижний Новгород»."
    elif intent == "call_result" and not (params.get("company") and params.get("outcome")):
        question = "Какой компании звонили и чем закончилось? Например: «итог звонка Рондо: прислать КП»."
    elif intent != "unknown":
        question = None   # понятная команда — не переспрашиваем, даже если модель приложила вопрос
    if intent == "unknown" and not question:
        question = "Что сделать: найти компании, разобрать очередь или прислать отчёт?"
    log_step(state["task_id"], "understand", input={"text": state["raw_text"]}, reasoning=data.get("reasoning"),
             output={"intent": intent, "params": params, "question": question}, started=started)
    update_task(state["task_id"], intent=intent, params=params)
    return {"intent": intent, "params": params, "question": question}


def clarify(state: AssistantState) -> AssistantState:
    """Один вопрос Михаилу; ответ придёт новой командой."""
    update_task(state["task_id"], status="clarifying", reply=state["question"])
    return {"reply": state["question"]}


def _int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


async def plan(state: AssistantState) -> AssistantState:
    """Намерение → шаги инструментов с ценой. Платные шаги помечены needs_approval."""
    started = time.monotonic()
    p, intent, tool_call = state["params"], state["intent"], None
    if intent == "find_companies":
        cities = [str(c).strip() for c in p["cities"] if str(c).strip()][:10]
        args = {"niche": str(p["niche"]).strip(), "cities": cities,
                "per_city": _int(p.get("count"), 30, 10, 200), "only_site": p.get("only_site") is not False}
        research_after = _int(p.get("research_after"), 0, 0, RESEARCH_MAX)
        if research_after:
            args["research_after"] = research_after
        est = await aids_panel.call_tool("maps_estimate", {"cities": cities, "per_city": args["per_city"]})
        tool_call = {"tool": "maps_estimate", "output": est}
        steps = [{"tool": "maps_search", "args": args, "needs_approval": True,
                  "est_usd": est["estimate_usd"], "daily_budget_usd": est["daily_budget_usd"]}]
    elif intent == "research":
        steps = [{"tool": "queue_research", "needs_approval": False,
                  "args": {"count": _int(p.get("count"), 3, 1, RESEARCH_MAX), "city": p.get("city") or None}}]
    elif intent == "niche_research":
        cities = [str(c).strip() for c in p["cities"] if str(c).strip()][:5]
        steps = [{"tool": "niche_research", "needs_approval": False,
                  "args": {"cities": cities, "focus": (p.get("focus") or None),
                           "count": _int(p.get("count"), 3, 1, 7)}}]
    elif intent == "question":
        steps = [{"tool": "data_snapshot", "args": {}, "needs_approval": False}]
    elif intent == "calls":
        steps = [{"tool": "calls_today", "args": {}, "needs_approval": False}]
    elif intent == "voice":
        steps = [{"tool": "voice_set", "args": {"on": bool(p.get("on"))}, "needs_approval": False}]
    elif intent == "call_result":
        steps = [{"tool": "call_log", "needs_approval": False,
                  "args": {"company": str(p["company"]), "outcome": str(p["outcome"]),
                           "remind_at": p.get("remind_at") or None}}]
    elif intent == "report":
        steps = [{"tool": "funnel_report", "args": {"days": _int(p.get("days"), 7, 1, 90)}, "needs_approval": False}]
    else:
        steps = [{"tool": "queue_status", "args": {}, "needs_approval": False}]
    log_step(state["task_id"], "plan", input={"intent": intent, "params": p}, tool_call=tool_call,
             output={"plan": steps}, started=started)
    update_task(state["task_id"], plan=steps, cost_usd=sum(s.get("est_usd", 0) for s in steps) or None)
    return {"plan": steps}


def understood(intent: str, step: dict[str, Any]) -> str:
    """Первая строка ответа «Понял: …» — Михаил видит, если слово ослышалось."""
    a = step["args"]
    if intent == "find_companies":
        site = ", только с сайтом" if a["only_site"] else ""
        after = f"; после поиска отдам на разбор {a['research_after']}" if a.get("research_after") else ""
        return (f"Понял: найти «{a['niche']}» — {', '.join(a['cities'])}, {a['per_city']} карточек на "
                f"город{site}{after}.")
    if intent == "research":
        return f"Понял: разобрать {a['count']} из очереди" + (f" ({a['city']})." if a["city"] else ".")
    if intent == "report":
        return f"Понял: отчёт за {a['days']} дн."
    if intent == "niche_research":
        focus = f" (важно: {a['focus']})" if a.get("focus") else ""
        return f"Понял: анализ ниш — {', '.join(a['cities'])}, {a.get('count', 3)} ниш{focus}."
    if intent == "question":
        return "Понял вопрос."
    if intent == "calls":
        return "Понял: кому позвонить."
    if intent == "voice":
        return f"Понял: отвечать {'голосом' if a['on'] else 'текстом'}."
    if intent == "call_result":
        return f"Понял: звонок «{a['company']}» — {a['outcome']}."
    return "Понял: что в очереди и чем занят исполнитель."


def gate(state: AssistantState) -> AssistantState:
    """Human-in-the-loop: платное ждёт «Утверждаю» — правило в коде, не в промпте."""
    paid = [s for s in state["plan"] if s["needs_approval"]]
    first = state["plan"][0]
    if paid:
        s = paid[0]
        reply = (f"{understood(state['intent'], first)}\n"
                 f"Поиск по картам (Apify) ≈ ${s['est_usd']:.2f}, дневной лимит ${s['daily_budget_usd']:.2f}.\n"
                 "Утвердить? Кнопка ниже или ответьте на это сообщение «утверждаю». План действует 30 минут.")
        update_task(state["task_id"], status="waiting_approval", reply=reply)
        log_step(state["task_id"], "gate", output={"approval": True})
        return {"approval": True, "reply": reply}
    log_step(state["task_id"], "gate", output={"approval": False})
    return {"approval": False}


async def execute(state: AssistantState) -> AssistantState:
    """Вызывает инструменты плана через MCP aids-panel."""
    update_task(state["task_id"], status="running")
    results = []
    for step in state["plan"]:
        started = time.monotonic()
        args = {**step["args"], "task_id": state["task_id"]} if step["tool"] == "maps_search" else step["args"]
        try:
            out = await aids_panel.call_tool(step["tool"], args)
        except aids_panel.ToolFailed as exc:
            log_step(state["task_id"], "execute", tool_call={"tool": step["tool"], "args": args},
                     error=str(exc)[:500], started=started)
            reply = f"{understood(state['intent'], state['plan'][0])}\nНе получилось: {exc}"
            update_task(state["task_id"], status="failed", reply=reply)
            return {"failed": True, "reply": reply}
        log_step(state["task_id"], "execute", tool_call={"tool": step["tool"], "args": args}, output=out,
                 started=started)
        results.append(out)
    return {"results": results}


EVENT_NAMES = {"sent": "отправлено", "opened": "открыто", "clicked": "переходов по ссылке",
               "preview": "превью", "replied": "ответов", "bounced": "не доставлено"}
STATUS_NAMES = {"queued": "в очереди", "researched": "ждут выбора зацепок", "chosen": "пишется письмо",
                "drafted": "письмо готово", "approved": "одобрено", "sent": "отправлено",
                "replied": "ответили", "skipped": "не писать"}


def report_out(state: AssistantState) -> AssistantState:
    """Короткий ответ Михаилу по результату."""
    intent, out = state["intent"], state["results"][0]
    head = understood(intent, state["plan"][0])
    if intent == "niche_research":
        body = ("Поставил анализ исполнителю: ищет спрос в открытых источниках и сверяет с тем, кому мы "
                "помогаем. Это 10–20 минут — список ниш с кнопками «🔎 найти» придёт сюда. "
                "Пока идёт анализ, разборы ждут.")
    elif intent == "find_companies":
        body = "Запустил поиск. Пришлю итог сюда, когда закончится (обычно 5–15 минут)."
        if state["plan"][0]["args"].get("research_after"):
            body += " Новые карточки с сайтом сразу отдам на разбор — разборы придут с кнопками."
    elif intent == "research":
        body = (f"Отметил для разбора: {', '.join(out['marked'])}. Исполнитель берёт по одной, "
                "разборы придут сюда с кнопками." if out["marked"]
                else "В очереди нет подходящих карточек с сайтом.")
    elif intent == "voice":
        body = (f"Теперь отвечаю голосом: коротко, суть ответа, полный текст — сообщением. "
                f"Не больше {out['daily_chars']} знаков голоса в сутки." if out["on"] else "Теперь отвечаю текстом.")
    elif intent == "calls":
        from backend.services.calls import calls_message
        body = calls_message(out["items"]) or "Звонить сегодня некому: у всех есть почта или звонили на этой неделе."
    elif intent == "call_result":
        body = (f"Записал в карточку «{out['name']}»."
                + (f" Напомню {out['remind_text']}." if out.get("remind_text") else " Напоминание не ставил."))
    elif intent == "report":
        ev = ", ".join(f"{EVENT_NAMES.get(k, k)} {v}" for k, v in out["events"].items()) or "событий нет"
        st = ", ".join(f"{STATUS_NAMES.get(k, k)} {v}" for k, v in out["status"].items()) or "карточек нет"
        body = f"Письма за {out['days']} дн.: {ev}.\nКарточки: {st}."
    else:
        run = out["running"]
        busy = (f"{'разбирает' if run['kind'] == 'research' else 'пишет письмо'} «{run['name']}»"
                if run else "свободен")
        niches = "; ".join(f"{n} — {c}" for n, c in out["by_niche"]) or "пусто"
        cities = "; ".join(f"{n} — {c}" for n, c in out["by_city"]) or "пусто"
        body = (f"В очереди {out['queued']}, отмечено к разбору {out['requested']}, "
                f"ждут выбора зацепок {out['researched_wait_choice']}. Исполнитель {busy}.\n"
                f"Ниши: {niches}.\nГорода: {cities}.")
    reply = f"{head}\n{body}"
    log_step(state["task_id"], "report_out", output={"reply": reply})
    update_task(state["task_id"], status="done", reply=reply)
    return {"reply": reply}


ANSWER_SYSTEM = """Ты ассистент продаж агентства AI Digital Service; пишешь его владельцу Михаилу в Telegram.
Агентство продаёт малому бизнесу ИИ-консультанта на сайт и в мессенджеры, чтобы не терять обращения.
Отвечай коротко (до 8–10 строк), по-русски, своими словами, по делу. Цифры и названия — ТОЛЬКО из
данных ниже, ничего не выдумывай; чего в данных нет — скажи прямо. Если пригодится действие —
подскажи команду словами: «найди 10 <ниша> в <город>», «разбери 3 из <город>», «проанализируй ниши в
<города>», «отчёт за неделю». Сам ты ничего не запускаешь и не отправляешь."""
HISTORY = 5


def _history(task_id: str) -> list[dict[str, str]]:
    """Последние команды Михаила с ответами — чтобы вопрос «а это много?» имел смысл."""
    tid = uuid.UUID(task_id)
    with session_module.SessionLocal() as db:
        rows = db.scalars(select(AssistantTask).where(AssistantTask.id != tid, AssistantTask.reply.is_not(None))
                          .order_by(AssistantTask.created_at.desc()).limit(HISTORY)).all()
        return [{"команда": t.raw_text, "ответ": (t.reply or "")[:400]} for t in reversed(rows)]


async def answer(state: AssistantState, router: Any) -> AssistantState:
    """Свободный ответ на вопрос Михаила по срезу базы (data_snapshot) и прошлым командам."""
    started = time.monotonic()
    data = json.dumps(state["results"][0], ensure_ascii=False, default=str)[:12_000]
    history = json.dumps(_history(state["task_id"]), ensure_ascii=False)
    prompt = (f"Прошлые команды и ответы:\n{history}\n\nДанные из базы сейчас:\n{data}\n\n"
              f"Вопрос Михаила: {state['raw_text']}")
    try:
        reply = (await router.acomplete(prompt=prompt, task_type="assistant", system_prompt=ANSWER_SYSTEM,
                                        temperature=0, max_tokens=700, raise_on_exhausted=True,
                                        metadata={"task": "assistant_answer"})).strip()
        if not reply:
            raise ValueError("пустой ответ модели")
    except Exception as exc:  # noqa: BLE001 — Михаил должен получить ответ
        logger.warning("assistant answer: {}", exc)
        log_step(state["task_id"], "answer", error=str(exc)[:500], started=started)
        reply = "Не смог ответить — модель сейчас недоступна. Спросите ещё раз чуть позже."
        update_task(state["task_id"], status="failed", reply=reply)
        return {"failed": True, "reply": reply}
    log_step(state["task_id"], "answer", input={"question": state["raw_text"]}, output={"reply": reply},
             started=started)
    update_task(state["task_id"], status="done", reply=reply)
    return {"reply": reply}
