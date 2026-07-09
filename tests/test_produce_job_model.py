"""Тест ORM-модели ProduceJob (таблица produce_jobs)."""
import uuid
from backend.db.models import ProduceJob


def test_produce_job_columns_exist():
    cols = {c.name for c in ProduceJob.__table__.columns}
    assert cols == {
        "id", "status", "script_id", "stats",
        "started_at", "last_seen_at", "finished_at",
        "error_msg", "final_video_path",
    }


def test_produce_job_tablename():
    assert ProduceJob.__tablename__ == "produce_jobs"


def test_produce_job_defaults_construct():
    j = ProduceJob(status="running", script_id=uuid.uuid4(), stats={})
    assert j.status == "running"
    assert j.stats == {}
