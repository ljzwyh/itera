"""SQLite 连接与初始化。单文件存储，零额外中间件。"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .config import DB_PATH, UPLOAD_DIR
from .common import utcnow

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


def init_db() -> None:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    conn = connect()
    try:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        _migrate(conn)
        conn.commit()
    finally:
        conn.close()


def _migrate(conn: sqlite3.Connection) -> None:
    iteration_columns = {row["name"] for row in conn.execute("PRAGMA table_info(iterations)")}
    if "strategy_version" not in iteration_columns:
        conn.execute("ALTER TABLE iterations ADD COLUMN strategy_version INTEGER NOT NULL DEFAULT 1")
    project_columns = {row["name"] for row in conn.execute("PRAGMA table_info(projects)")}
    if "strategy_version" not in project_columns:
        conn.execute("ALTER TABLE projects ADD COLUMN strategy_version INTEGER NOT NULL DEFAULT 1")
    if "status" not in project_columns:
        conn.execute("ALTER TABLE projects ADD COLUMN status TEXT NOT NULL DEFAULT 'ACTIVE'")


@contextmanager
def session():
    """写操作用：自动提交或回滚。"""
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_db():
    """FastAPI 依赖：每个请求一个连接，成功提交。"""
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def next_seq(conn: sqlite3.Connection, table: str, project_id: int, extra: str = "") -> int:
    row = conn.execute(
        f"SELECT COALESCE(MAX(seq), 0) + 1 AS n FROM {table} WHERE project_id = ? {extra}",
        (project_id,),
    ).fetchone()
    return int(row["n"])


def clean_expired_sessions(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (utcnow(),))
