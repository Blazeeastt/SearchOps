"""Connections to the catalogue database, one role per kind of work."""

from __future__ import annotations

import atexit
from contextlib import contextmanager
from functools import lru_cache

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from searchops.settings import settings


@lru_cache
def _pool(role: str) -> ConnectionPool:
    urls = {"admin": settings().database_url, "reader": settings().reader_url, "proposer": settings().proposer_url}
    pool = ConnectionPool(urls[role], min_size=1, max_size=4, kwargs={"row_factory": dict_row}, open=True)
    atexit.register(pool.close)
    return pool


@contextmanager
def connect(role: str = "reader"):
    """Agents' tools use `reader` or `proposer`. Only the control plane uses `admin`."""
    with _pool(role).connection() as connection:
        yield connection


def rows(sql: str, *params, role: str = "reader") -> list[dict]:
    with connect(role) as db:
        return db.execute(sql, params).fetchall()


def row(sql: str, *params, role: str = "reader") -> dict | None:
    with connect(role) as db:
        return db.execute(sql, params).fetchone()
