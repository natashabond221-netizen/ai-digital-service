"""
SQLAlchemy engine + session factory.

В MVP используем sync-режим (psycopg2-binary), потому что внутри
Hunter-runner-а все обращения к БД короткие и не блокируют ничего
критичного. Async-режим (asyncpg) подключим, когда появится FastAPI
маршрут с тяжёлыми запросами.
"""
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.core.settings import settings


class Base(DeclarativeBase):
    """Декларативный базовый класс для всех ORM-моделей."""


engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    echo=False,
    future=True,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, class_=Session)


def get_session() -> Session:
    """Открыть сессию. Использовать через `with get_session() as s:`."""
    return SessionLocal()
