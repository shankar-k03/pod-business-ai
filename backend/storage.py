"""Backend repository that selects Supabase REST in hosted mode and SQLite locally."""
from __future__ import annotations

import os
from typing import Any, Mapping

from backend.database import db
from backend.supabase_store import SupabaseRestStore

TABLES = {"products", "orders", "approvals", "audit_log", "agent_runs"}
IDENTIFIER_FIELDS = {
    "products": {"name", "niche", "status", "selling_price", "unit_cost", "currency", "updated_at",
                 "views", "clicks", "sales", "views_available", "clicks_available", "sales_available",
                 "metrics_updated_at", "published_at", "evaluation_started_at", "archived_at", "archive_reason"},
    "orders": {"status", "revenue", "cost"},
    "approvals": {"status", "decided_at"},
}


def supabase_configured() -> bool:
    key = next((os.getenv(name, "").strip() for name in (
        "SUPABASE_SECRET_KEY", "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_KEY"
    ) if os.getenv(name, "").strip()), "")
    return bool(os.getenv("SUPABASE_URL", "").strip() and key)


class Repository:
    """Small domain-oriented persistence API; no SQL is sent through PostgREST."""

    def __init__(self, remote: SupabaseRestStore | None = None):
        self.remote = remote

    @classmethod
    def from_environment(cls) -> "Repository":
        return cls(SupabaseRestStore() if supabase_configured() else None)

    @property
    def mode(self) -> str:
        return "supabase" if self.remote else "sqlite"

    def close(self) -> None:
        if self.remote:
            self.remote.close()

    def check_connection(self) -> None:
        if self.remote:
            self.remote.check_connection()
        else:
            with db() as conn:
                conn.execute("SELECT 1")

    def list(self, table: str, *, limit: int | None = None,
             columns: str = "*", filters: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
        self._table(table)
        if self.remote:
            return self.remote.list(table, filters=filters, limit=limit, columns=columns)
        where, values = self._where(filters)
        suffix = f" WHERE {where}" if where else ""
        order = " ORDER BY id DESC"
        cap = f" LIMIT {int(limit)}" if limit is not None else ""
        with db() as conn:
            return [dict(row) for row in conn.execute(
                f"SELECT {columns} FROM {table}{suffix}{order}{cap}", values
            ).fetchall()]

    def get(self, table: str, row_id: int) -> dict[str, Any] | None:
        self._table(table)
        if self.remote:
            return self.remote.get(table, row_id)
        with db() as conn:
            row = conn.execute(f"SELECT * FROM {table} WHERE id=?", (row_id,)).fetchone()
            return dict(row) if row else None

    def insert(self, table: str, values: Mapping[str, Any]) -> dict[str, Any]:
        self._table(table)
        if self.remote:
            return self.remote.insert(table, values)
        keys = list(values)
        placeholders = ",".join("?" for _ in keys)
        with db() as conn:
            cursor = conn.execute(
                f"INSERT INTO {table} ({','.join(keys)}) VALUES ({placeholders}) RETURNING *",
                [values[key] for key in keys],
            )
            row = dict(cursor.fetchone())
            conn.commit()
            return row

    def update(self, table: str, row_id: int, values: Mapping[str, Any]) -> dict[str, Any] | None:
        self._table(table)
        self._fields(table, values)
        if self.remote:
            return self.remote.update(table, row_id, values)
        keys = list(values)
        assignments = ",".join(f"{key}=?" for key in keys)
        with db() as conn:
            cursor = conn.execute(
                f"UPDATE {table} SET {assignments} WHERE id=? RETURNING *",
                [values[key] for key in keys] + [row_id],
            )
            row = cursor.fetchone()
            conn.commit()
            return dict(row) if row else None

    def delete(self, table: str, row_id: int) -> dict[str, Any] | None:
        self._table(table)
        if self.remote:
            return self.remote.delete(table, row_id)
        with db() as conn:
            cursor = conn.execute(f"DELETE FROM {table} WHERE id=? RETURNING *", (row_id,))
            row = cursor.fetchone()
            conn.commit()
            return dict(row) if row else None

    def count(self, table: str, filters: Mapping[str, str] | None = None) -> int:
        self._table(table)
        if self.remote:
            return self.remote.count(table, filters=filters)
        where, values = self._where(filters)
        with db() as conn:
            row = conn.execute(f"SELECT COUNT(*) FROM {table}" +
                               (f" WHERE {where}" if where else ""), values).fetchone()
            return int(row[0])

    def total(self, table: str, field: str) -> float:
        self._table(table)
        if field not in {"revenue", "cost"}:
            raise ValueError("Unsupported total field")
        if self.remote:
            rows = self.remote.list(table, columns=field)
            return sum(float(row.get(field) or 0) for row in rows)
        with db() as conn:
            return float(conn.execute(f"SELECT COALESCE(SUM({field}),0) FROM {table}").fetchone()[0])

    def grouped_count(self, table: str, field: str) -> dict[str, int]:
        self._table(table)
        if field != "status":
            raise ValueError("Unsupported grouping field")
        rows = self.list(table, columns=field)
        result: dict[str, int] = {}
        for row in rows:
            key = str(row.get(field) or "")
            result[key] = result.get(key, 0) + 1
        return result

    def audit(self, actor: str, action: str, details: Mapping[str, Any], created_at: str) -> None:
        import json
        self.insert("audit_log", {
            "actor": actor, "action": action, "details": json.dumps(dict(details)),
            "created_at": created_at,
        })

    @staticmethod
    def _table(table: str) -> None:
        if table not in TABLES:
            raise ValueError(f"Unsupported table: {table}")

    @staticmethod
    def _fields(table: str, values: Mapping[str, Any]) -> None:
        allowed = IDENTIFIER_FIELDS.get(table, set())
        if not values or not set(values).issubset(allowed):
            raise ValueError(f"Unsupported fields for {table}")

    @staticmethod
    def _where(filters: Mapping[str, str] | None) -> tuple[str, list[Any]]:
        if not filters:
            return "", []
        clauses, values = [], []
        for key, expression in filters.items():
            if key not in {"status", "external_id", "department", "action"}:
                raise ValueError(f"Unsupported filter: {key}")
            operator, _, raw = expression.partition(".")
            if operator != "eq":
                raise ValueError("Only equality filters are supported")
            clauses.append(f"{key}=?")
            values.append(raw)
        return " AND ".join(clauses), values
