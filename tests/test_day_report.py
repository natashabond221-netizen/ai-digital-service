"""Расклад дня (scripts/day_report.py): кому ушло, сбои, что ждёт Михаила, что повторить."""
from __future__ import annotations

import importlib.util
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.db.models import AssistantJob, Base, Prospect, ProspectEvent, ProspectStatus

spec = importlib.util.spec_from_file_location("day_report", Path(__file__).parents[1] / "scripts/day_report.py")
dr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dr)

DAY = date(2026, 11, 16)
AT = datetime(2026, 11, 16, 8, 47, tzinfo=timezone.utc)


def test_расклад_дня():
    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    disk = Prospect(source="2gis", source_id="1", name="Диск-Ок", status=ProspectStatus.SENT, email="d@y.ru",
                    razbor={}, letters={"sent": {"at": AT.isoformat(), "to": "d@y.ru", "subject": "Переобувка"}})
    avto = Prospect(source="2gis", source_id="2", name="644 Авто", status=ProspectStatus.CHOSEN, email="a@b.ru",
                    razbor={}, letters={"sent": {"at": "2026-11-15T10:00:00+00:00", "to": "a@b.ru"}})
    sv = Prospect(source="2gis", source_id="3", name="СВ-детейлинг", status=ProspectStatus.CHOSEN, razbor={})
    ready = Prospect(source="2gis", source_id="4", name="13 detailing", status=ProspectStatus.DRAFTED, razbor={})
    wait = Prospect(source="2gis", source_id="5", name="Прокол24", status=ProspectStatus.RESEARCHED, razbor={})
    db.add_all([disk, avto, sv, ready, wait])
    db.flush()
    db.add_all([ProspectEvent(prospect_id=disk.id, kind="sent", at=AT),
                ProspectEvent(prospect_id=disk.id, kind="opened", at=AT),
                AssistantJob(kind="letters", prospect_id=avto.id, status="failed", started_at=AT, finished_at=AT,
                             error="панель не приняла: 409 already_sent"),
                AssistantJob(kind="letters", prospect_id=sv.id, status="failed", started_at=AT, finished_at=AT,
                             error="timeout")])
    db.commit()
    text = dr.build(db, DAY)
    assert "✅ Ушло (1)" in text and "11:47 Диск-Ок — на d@y.ru «Переобувка» → 👁 открыл" in text
    assert "644 Авто — письмо: панель не приняла" in text and "СВ-детейлинг — письмо: timeout" in text
    assert "Отправить в мессенджер, почты нет (1): 13 detailing" in text and "Выбрать зацепки (1): Прокол24" in text
    assert "СВ-детейлинг — письмо не написано" in text and "644 Авто — письмо уже ушло" in text
    assert "Пишется письмо (1): СВ-детейлинг" in text
