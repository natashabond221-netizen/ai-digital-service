"""Shared pytest fixtures and dialect shims for the AI-SDR backend tests.

JSONB / INET on SQLite
----------------------
Models in `backend/db/models.py` use `JSONB` and `INET` directly for several
columns. SQLite has no native JSONB or INET types, so calling
`Base.metadata.create_all(engine)` on an in-memory SQLite database raises
`CompileError: ... no type compiler for ...`.

Three fixes are applied here:

1.  `@compiles(JSONB, "sqlite")` — renders JSONB as JSON in column type DDL.

2.  `@compiles(INET, "sqlite")` — renders INET as VARCHAR(45) in column type DDL.

3.  `@compiles(CreateTable, "sqlite")` — post-processes the full CREATE TABLE
    SQL string and strips PostgreSQL `::type` casts (e.g. `'{}'::jsonb` →
    `'{}'`) that appear in server_default clauses. This is needed because
    `EmailEvent.payload` has `server_default=text("'{}'::jsonb")` which is
    correct for PostgreSQL but rejected by SQLite's DDL parser.

On PostgreSQL (production), all three shims are inactive — the dialect name
check `"sqlite"` ensures they only fire in tests.
"""
from __future__ import annotations

import re

from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.ddl import CreateTable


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
