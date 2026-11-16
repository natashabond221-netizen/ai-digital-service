"""Журнал ассистента, этап 2: задача Михаила и её шаги (Input → Reasoning → Tool → Output).

Спека: docs/superpowers/specs/2026-11-13-assistant-design.md §5.
"""
from __future__ import annotations

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.db.models import AssistantStep, AssistantTask, Base


def _session():
    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_задача_и_шаги_по_порядку():
    db = _session()
    t = AssistantTask(source="voice", raw_text="найди 10 мебельных в Казани")
    db.add(t)
    db.flush()
    db.add_all([AssistantStep(task_id=t.id, n=2, node="plan", output={"steps": 1}),
                AssistantStep(task_id=t.id, n=1, node="understand", input={"text": t.raw_text},
                              reasoning="поиск по картам", output={"intent": "find_companies"})])
    db.commit()
    assert t.status == "new" and t.params == {} and t.created_at is not None
    assert [s.node for s in db.scalars(select(AssistantStep).order_by(AssistantStep.n))] == ["understand", "plan"]


def test_шаги_удаляются_вместе_с_задачей():
    fk = next(iter(AssistantStep.__table__.c.task_id.foreign_keys))
    assert fk.column.table.name == "assistant_tasks" and fk.ondelete == "CASCADE"
