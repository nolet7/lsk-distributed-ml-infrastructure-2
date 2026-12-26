"""Shared SQL state for identity, HITL, cost, and audit records.

SQLite is the default for local development and CI. PostgreSQL is used when
`GCP_DATABASE_URL` points at an operator-managed database. This module never
provisions a database.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse


class StateStoreError(RuntimeError):
    """Raised when the configured SQL backend cannot be reached."""


def _sqlite_path(url: str) -> str:
    parsed = urlparse(url)
    if parsed.path in {"", "/"}:
        return ":memory:"
    path = unquote(parsed.path)
    if url.startswith("sqlite:////"):
        return path
    if path.startswith("/") and not url.startswith("sqlite:////"):
        # sqlite:///relative or sqlite:////absolute
        if url.startswith("sqlite:///"):
            return path[1:] if not Path(path).is_absolute() else path
    return path.lstrip("/") or ":memory:"


class StateStore:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self._lock = threading.Lock()
        self._sqlite: sqlite3.Connection | None = None
        self.dialect = "postgres" if database_url.startswith("postgres") else "sqlite"
        if self.dialect == "sqlite":
            path = _sqlite_path(database_url)
            if path != ":memory:":
                Path(path).parent.mkdir(parents=True, exist_ok=True)
            self._sqlite = sqlite3.connect(path, check_same_thread=False)
            self._sqlite.row_factory = sqlite3.Row
        self._init_schema()

    def ping(self) -> None:
        with self._connect() as conn:
            self._execute(conn, "SELECT 1")

    def reset(self) -> None:
        with self._connect() as conn:
            for table in ("issued_keys", "hitl_approvals", "ledger_entries", "audit_records"):
                self._execute(conn, f"DELETE FROM {table}")
            self._commit(conn)

    def upsert_issued_key(
        self,
        *,
        key_id: str,
        subject: str,
        groups: tuple[str, ...],
        business_unit: str,
        source: str,
    ) -> None:
        payload = json.dumps(list(groups))
        with self._connect() as conn:
            if self.dialect == "sqlite":
                self._execute(
                    conn,
                    """
                    INSERT INTO issued_keys (key_id, subject, groups_json, business_unit, source)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(key_id) DO UPDATE SET
                      subject=excluded.subject,
                      groups_json=excluded.groups_json,
                      business_unit=excluded.business_unit,
                      source=excluded.source
                    """,
                    (key_id, subject, payload, business_unit, source),
                )
            else:
                self._execute(
                    conn,
                    """
                    INSERT INTO issued_keys (key_id, subject, groups_json, business_unit, source)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (key_id) DO UPDATE SET
                      subject=EXCLUDED.subject,
                      groups_json=EXCLUDED.groups_json,
                      business_unit=EXCLUDED.business_unit,
                      source=EXCLUDED.source
                    """,
                    (key_id, subject, payload, business_unit, source),
                )
            self._commit(conn)

    def get_issued_key(self, key_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = self._fetchone(
                conn,
                self._sql("SELECT * FROM issued_keys WHERE key_id = ?"),
                (key_id,),
            )
        if row is None:
            return None
        return {
            "key_id": row["key_id"],
            "subject": row["subject"],
            "groups": tuple(json.loads(row["groups_json"])),
            "business_unit": row["business_unit"],
            "source": row["source"],
        }

    def upsert_approval(self, item: dict[str, Any]) -> None:
        args = json.dumps(item["arguments"])
        values = (
            item["approval_id"],
            item["subject"],
            item["tool"],
            args,
            item.get("key_id") or "",
            item["status"],
            item["created_at"],
            item.get("decided_by"),
            item.get("decided_by_key"),
        )
        with self._connect() as conn:
            if self.dialect == "sqlite":
                self._execute(
                    conn,
                    """
                    INSERT INTO hitl_approvals (
                      approval_id, subject, tool, arguments_json, key_id, status,
                      created_at, decided_by, decided_by_key
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(approval_id) DO UPDATE SET
                      status=excluded.status,
                      decided_by=excluded.decided_by,
                      decided_by_key=excluded.decided_by_key
                    """,
                    values,
                )
            else:
                self._execute(
                    conn,
                    """
                    INSERT INTO hitl_approvals (
                      approval_id, subject, tool, arguments_json, key_id, status,
                      created_at, decided_by, decided_by_key
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (approval_id) DO UPDATE SET
                      status=EXCLUDED.status,
                      decided_by=EXCLUDED.decided_by,
                      decided_by_key=EXCLUDED.decided_by_key
                    """,
                    values,
                )
            self._commit(conn)

    def get_approval(self, approval_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = self._fetchone(
                conn,
                self._sql("SELECT * FROM hitl_approvals WHERE approval_id = ?"),
                (approval_id,),
            )
        return None if row is None else self._approval_from_row(row)

    def list_approvals(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = self._fetchall(conn, "SELECT * FROM hitl_approvals ORDER BY created_at")
        return [self._approval_from_row(row) for row in rows]

    def insert_ledger_entry(self, entry: dict[str, Any]) -> None:
        values = (
            entry["timestamp"],
            entry["business_unit"],
            entry["subject"],
            entry["model"],
            entry["prompt_tokens"],
            entry["completion_tokens"],
            entry["cost_usd"],
            entry["request_id"],
            entry["key_id"],
        )
        with self._connect() as conn:
            self._execute(
                conn,
                self._sql(
                    """
                    INSERT INTO ledger_entries (
                      timestamp, business_unit, subject, model, prompt_tokens,
                      completion_tokens, cost_usd, request_id, key_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """
                ),
                values,
            )
            self._commit(conn)

    def ledger_totals_for_key(self, key_id: str) -> dict[str, float | int]:
        with self._connect() as conn:
            row = self._fetchone(
                conn,
                self._sql(
                    """
                    SELECT
                      COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                      COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                      COALESCE(SUM(cost_usd), 0) AS cost_usd,
                      COUNT(*) AS requests
                    FROM ledger_entries WHERE key_id = ?
                    """
                ),
                (key_id,),
            )
        return {
            "prompt_tokens": int(row["prompt_tokens"]),
            "completion_tokens": int(row["completion_tokens"]),
            "cost_usd": float(row["cost_usd"]),
            "requests": int(row["requests"]),
        }

    def ledger_snapshot(self) -> dict[str, dict[str, float | int]]:
        with self._connect() as conn:
            rows = self._fetchall(
                conn,
                """
                SELECT
                  business_unit,
                  COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                  COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                  COALESCE(SUM(cost_usd), 0) AS cost_usd,
                  COUNT(*) AS requests
                FROM ledger_entries
                GROUP BY business_unit
                """,
            )
        return {
            row["business_unit"]: {
                "prompt_tokens": int(row["prompt_tokens"]),
                "completion_tokens": int(row["completion_tokens"]),
                "cost_usd": round(float(row["cost_usd"]), 8),
                "requests": int(row["requests"]),
            }
            for row in rows
        }

    def insert_audit(self, record: dict[str, Any]) -> None:
        values = (
            record["timestamp"],
            record["request_id"],
            record["subject"],
            json.dumps(list(record["groups"])),
            record["tool"],
            json.dumps(record["redacted_args"]),
            record["status"],
            record["latency_ms"],
            record.get("error"),
        )
        with self._connect() as conn:
            self._execute(
                conn,
                self._sql(
                    """
                    INSERT INTO audit_records (
                      timestamp, request_id, subject, groups_json, tool,
                      redacted_args_json, status, latency_ms, error
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """
                ),
                values,
            )
            self._commit(conn)

    def list_audit(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = self._fetchall(conn, "SELECT * FROM audit_records ORDER BY id")
        records = []
        for row in rows:
            records.append(
                {
                    "timestamp": row["timestamp"],
                    "request_id": row["request_id"],
                    "subject": row["subject"],
                    "groups": tuple(json.loads(row["groups_json"])),
                    "tool": row["tool"],
                    "redacted_args": json.loads(row["redacted_args_json"]),
                    "status": row["status"],
                    "latency_ms": row["latency_ms"],
                    "error": row["error"],
                }
            )
        return records

    def _approval_from_row(self, row: Any) -> dict[str, Any]:
        return {
            "approval_id": row["approval_id"],
            "subject": row["subject"],
            "tool": row["tool"],
            "arguments": json.loads(row["arguments_json"]),
            "key_id": row["key_id"],
            "status": row["status"],
            "created_at": row["created_at"],
            "decided_by": row["decided_by"],
            "decided_by_key": row["decided_by_key"],
        }

    def _init_schema(self) -> None:
        statements = [
            """
            CREATE TABLE IF NOT EXISTS issued_keys (
              key_id TEXT PRIMARY KEY,
              subject TEXT NOT NULL,
              groups_json TEXT NOT NULL,
              business_unit TEXT NOT NULL,
              source TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS hitl_approvals (
              approval_id TEXT PRIMARY KEY,
              subject TEXT NOT NULL,
              tool TEXT NOT NULL,
              arguments_json TEXT NOT NULL,
              key_id TEXT NOT NULL,
              status TEXT NOT NULL,
              created_at TEXT NOT NULL,
              decided_by TEXT,
              decided_by_key TEXT
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS ledger_entries (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              timestamp TEXT NOT NULL,
              business_unit TEXT NOT NULL,
              subject TEXT NOT NULL,
              model TEXT NOT NULL,
              prompt_tokens INTEGER NOT NULL,
              completion_tokens INTEGER NOT NULL,
              cost_usd REAL NOT NULL,
              request_id TEXT NOT NULL,
              key_id TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS audit_records (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              timestamp TEXT NOT NULL,
              request_id TEXT NOT NULL,
              subject TEXT NOT NULL,
              groups_json TEXT NOT NULL,
              tool TEXT NOT NULL,
              redacted_args_json TEXT NOT NULL,
              status TEXT NOT NULL,
              latency_ms REAL NOT NULL,
              error TEXT
            )
            """,
        ]
        if self.dialect == "postgres":
            statements = [
                stmt.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
                for stmt in statements
            ]
        with self._connect() as conn:
            for statement in statements:
                self._execute(conn, statement)
            self._commit(conn)

    def _sql(self, statement: str) -> str:
        if self.dialect == "postgres":
            return statement.replace("?", "%s")
        return statement

    @contextmanager
    def _connect(self) -> Iterator[Any]:
        if self.dialect == "sqlite":
            assert self._sqlite is not None
            with self._lock:
                yield self._sqlite
            return
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:  # pragma: no cover
            raise StateStoreError("psycopg is required for PostgreSQL state") from exc
        try:
            conn = psycopg.connect(self.database_url, row_factory=dict_row)
        except Exception as exc:
            raise StateStoreError(f"PostgreSQL state store unreachable: {exc}") from exc
        try:
            yield conn
        finally:
            conn.close()

    def _execute(self, conn: Any, statement: str, params: tuple[Any, ...] = ()) -> Any:
        cursor = conn.cursor()
        cursor.execute(statement, params)
        return cursor

    def _fetchone(self, conn: Any, statement: str, params: tuple[Any, ...] = ()) -> Any:
        cursor = self._execute(conn, statement, params)
        return cursor.fetchone()

    def _fetchall(self, conn: Any, statement: str, params: tuple[Any, ...] = ()) -> list[Any]:
        cursor = self._execute(conn, statement, params)
        return list(cursor.fetchall())

    def _commit(self, conn: Any) -> None:
        conn.commit()


def default_database_url(root: Path) -> str:
    path = (root / "data" / "control_plane.sqlite").resolve()
    return f"sqlite:///{path}"
