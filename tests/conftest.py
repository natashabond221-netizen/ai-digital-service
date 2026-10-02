"""Shared pytest fixtures and dialect shims for the AI-SDR backend tests.

JSONB / INET on SQLite
----------------------
Models in `backend/db/models.py` use `JSONB` and `INET` directly for several
columns. SQLite has no native JSONB or INET types, so calling
`Base.metadata.create_all(engine)` on an in-memory SQLite database raises
`CompileError: ... no type compiler for ...`.

Four fixes are applied here:

1.  `@compiles(JSONB, "sqlite")` — renders JSONB as JSON in column type DDL.

2.  `@compiles(INET, "sqlite")` — renders INET as VARCHAR(45) in column type DDL.

3.  `@compiles(CreateTable, "sqlite")` — post-processes the full CREATE TABLE
    SQL string and strips PostgreSQL `::type` casts (e.g. `'{}'::jsonb` →
    `'{}'`) that appear in server_default clauses. This is needed because
    `EmailEvent.payload` has `server_default=text("'{}'::jsonb")` which is
    correct for PostgreSQL but rejected by SQLite's DDL parser.

4.  `@compiles(BinaryExpression, "sqlite")` — rewrites `.op("||")` (PostgreSQL
    JSONB merge operator) to `_json_merge(a, b)` when compiling against SQLite.
    SQLite's `||` is string concatenation, which produces invalid JSON when
    merging dict columns. The `_json_merge` SQLite function must be registered
    on the connection via `register_sqlite_json_merge(engine)` (see helper below).
    Used by the existing `POST /webhooks/unisender` endpoint which merges
    `lead.enrichment` via `Lead.enrichment.op("||")(payload_jsonb)`.

On PostgreSQL (production), all four shims are inactive — the dialect name
check `"sqlite"` ensures they only fire in tests.
"""
from __future__ import annotations

import json
import re

from sqlalchemy import event
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.ddl import CreateTable
from sqlalchemy.sql.elements import BinaryExpression
from sqlalchemy.sql.operators import custom_op


@compiles(JSONB, "sqlite")
def _compile_jsonb_as_json_for_sqlite(type_, compiler, **kw):  # noqa: ARG001
    """Render JSONB columns as JSON when compiling against SQLite."""
    return "JSON"


@compiles(INET, "sqlite")
def _compile_inet_as_varchar_for_sqlite(type_, compiler, **kw):  # noqa: ARG001
    """Render INET columns as VARCHAR(45) when compiling against SQLite."""
    return "VARCHAR(45)"


@compiles(CreateTable, "sqlite")
def _strip_pg_casts_from_create_table(element, compiler, **kw):
    """Strip PostgreSQL `::type` casts from CREATE TABLE DDL for SQLite.

    Delegates to the original compiler, then removes any `::typename` tokens
    (e.g. `::jsonb`, `::text`) that appear in server_default DEFAULT clauses.
    SQLite's parser does not understand this PostgreSQL cast syntax.
    """
    # Let the default compiler generate the full DDL string first.
    ddl = compiler.visit_create_table(element, **kw)
    # Remove all ::typename casts. Match `::` followed by identifier chars.
    return re.sub(r"::[A-Za-z_][A-Za-z0-9_]*", "", ddl)


@compiles(BinaryExpression, "sqlite")
def _rewrite_jsonb_concat_for_sqlite(element, compiler, **kw):
    """Rewrite `.op("||")` JSONB merge to `_json_merge()` on SQLite.

    PostgreSQL's `||` on JSONB columns does a shallow merge of two JSON objects.
    SQLite's `||` is string concatenation, which produces `{}{"key": "val"}`
    (invalid JSON). We rewrite the operator to a custom `_json_merge` SQL function
    that must be registered on the SQLite connection via `register_sqlite_json_merge`.

    Only intercepts `custom_op` with opstring `"||"` — built-in `||` string
    concatenation (if any) is unaffected.
    """
    if isinstance(element.operator, custom_op) and element.operator.opstring == "||":
        left = compiler.process(element.left, **kw)
        right = compiler.process(element.right, **kw)
        return f"_json_merge({left}, {right})"
    return compiler.visit_binary(element, **kw)


def _sqlite_json_merge(a: str | None, b: str | None) -> str:
    """Python implementation of PostgreSQL's `jsonb ||` shallow-merge operator."""
    try:
        da: dict = json.loads(a) if isinstance(a, str) else {}
        db: dict = json.loads(b) if isinstance(b, str) else {}
        return json.dumps({**da, **db}, ensure_ascii=False)
    except Exception:
        return b or "{}"


def register_sqlite_json_merge(engine) -> None:  # type: ignore[type-arg]
    """Register `_json_merge(a, b)` SQLite function on every new connection.

    Must be called once per SQLAlchemy engine that will execute
    `.op("||")` JSONB expressions on SQLite.  Uses SQLAlchemy's
    `engine.connect` event so the function is available on every new
    connection from the pool.

    Usage in test fixtures::

        engine = create_engine("sqlite:///:memory:", poolclass=StaticPool, ...)
        register_sqlite_json_merge(engine)
        Base.metadata.create_all(engine)
    """
    @event.listens_for(engine, "connect")
    def _on_connect(connection, _rec):  # noqa: ARG001
        connection.create_function("_json_merge", 2, _sqlite_json_merge)


def впустить(client, session_factory, tariff: str = "host"):
    """Даёт тестовому клиенту сессию оплатившего человека.

    Ручки Studio закрыты: пускают либо сессия покупателя, либо общий код.
    Тесты, проверяющие САМУ ручку (а не допуск), должны как-то войти —
    этот помощник заводит подписчика с квотой и кладёт cookie на клиент,
    чтобы она уходила со всеми запросами.

    Альтернатива — дописывать `?invite=` к каждому адресу — ломается на
    запросах с телом и на многострочных вызовах.

    Args:
        client: TestClient.
        session_factory: фабрика сессий БД этого теста.
        tariff: тариф оплатившего (по умолчанию пакет ведущего).

    Returns:
        Тот же client, уже с cookie.
    """
    from backend.core import access

    db = session_factory()
    try:
        _, token = access.grant_access(
            db, email="тест@studio.local", name="Тест", tariff=tariff,
            consents={"oferta": True, "pd": True, "cross_border": True})
    finally:
        db.close()
    # Гасим токен и кладём cookie НАПРЯМУЮ, без запроса к /auth/enter:
    # та ручка берёт сессию БД через `leads.get_db`, а фикстуры этих
    # тестов подменяют только `SessionLocal` — ручка ушла бы в другую
    # базу и вернула 403.
    db = session_factory()
    try:
        сессия = access.redeem_login_token(db, token)
    finally:
        db.close()
    client.cookies.set("studio_session", сессия)
    return client
