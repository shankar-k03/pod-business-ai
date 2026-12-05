"""Small, server-side Supabase PostgREST data layer.

The service-role/secret key is read only from the backend environment and is never
returned to callers. SQLite remains the local/test database; this module provides
the hosted REST transport used by the repository layer.
"""
from __future__ import annotations

import os
from typing import Any, Mapping, Sequence
from urllib.parse import quote

import httpx


TABLES = {"products", "orders", "approvals", "audit_log", "agent_runs"}


class SupabaseConfigurationError(RuntimeError):
    pass


class SupabaseRequestError(RuntimeError):
    pass


class SupabaseRestStore:
    def __init__(
        self,
        url: str | None = None,
        key: str | None = None,
        timeout: float = 15.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.url = (url if url is not None else os.getenv("SUPABASE_URL", "")).strip().rstrip("/")
        self.key = (key if key is not None else next((
            os.getenv(name, "").strip() for name in (
                "SUPABASE_SECRET_KEY", "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_KEY"
            ) if os.getenv(name, "").strip()
        ), "")).strip()
        if not self.url or not self.key:
            raise SupabaseConfigurationError(
                "Set SUPABASE_URL and SUPABASE_SECRET_KEY in the backend environment."
            )
        if not self.url.startswith("https://"):
            raise SupabaseConfigurationError("SUPABASE_URL must use HTTPS.")
        self._client = client or httpx.Client(timeout=timeout)
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _table_url(self, table: str) -> str:
        if table not in TABLES:
            raise ValueError(f"Unsupported database table: {table}")
        return f"{self.url}/rest/v1/{quote(table, safe='')}"

    def _request(
        self,
        method: str,
        table: str,
        *,
        params: Mapping[str, str] | None = None,
        payload: Mapping[str, Any] | None = None,
        returning: bool = False,
    ) -> list[dict[str, Any]]:
        headers = {
            "apikey": self.key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        # New sb_secret_* keys are API keys, not JWTs. Sending one as a
        # Bearer token makes Supabase attempt JWT validation and reject it.
        # Legacy service_role keys are JWTs and still require Authorization.
        if not self.key.startswith("sb_secret_"):
            headers["Authorization"] = f"Bearer {self.key}"
        if returning:
            headers["Prefer"] = "return=representation"
        try:
            response = self._client.request(
                method, self._table_url(table), params=params, json=payload, headers=headers
            )
        except httpx.HTTPError as exc:
            raise SupabaseRequestError(f"Supabase request failed ({type(exc).__name__}).") from exc
        if response.status_code >= 400:
            # Never include request headers or credentials in errors.
            try:
                detail = response.json().get("message") or response.json().get("hint") or "request rejected"
            except (ValueError, AttributeError):
                detail = "request rejected"
            raise SupabaseRequestError(
                f"Supabase {table} request failed with HTTP {response.status_code}: {detail}"
            )
        if not response.content:
            return []
        try:
            data = response.json()
        except ValueError as exc:
            raise SupabaseRequestError("Supabase returned an invalid JSON response.") from exc
        if isinstance(data, list):
            return [dict(row) for row in data]
        if isinstance(data, dict):
            return [data]
        return []

    def list(
        self,
        table: str,
        *,
        filters: Mapping[str, str] | None = None,
        order: str = "id.desc",
        limit: int | None = None,
        columns: str = "*",
    ) -> list[dict[str, Any]]:
        params = {"select": columns}
        if filters:
            params.update(filters)
        if order:
            params["order"] = order
        if limit is not None:
            params["limit"] = str(max(0, int(limit)))
        return self._request("GET", table, params=params)

    def get(self, table: str, row_id: int) -> dict[str, Any] | None:
        rows = self.list(table, filters={"id": f"eq.{int(row_id)}"}, limit=1)
        return rows[0] if rows else None

    def insert(self, table: str, values: Mapping[str, Any]) -> dict[str, Any]:
        rows = self._request("POST", table, payload=values, returning=True)
        if not rows:
            raise SupabaseRequestError(f"Supabase did not return the inserted {table} row.")
        return rows[0]

    def update(
        self, table: str, row_id: int, values: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        rows = self._request(
            "PATCH", table, params={"id": f"eq.{int(row_id)}"},
            payload=values, returning=True,
        )
        return rows[0] if rows else None

    def delete(self, table: str, row_id: int) -> dict[str, Any] | None:
        rows = self._request(
            "DELETE", table, params={"id": f"eq.{int(row_id)}"}, returning=True
        )
        return rows[0] if rows else None

    def count(self, table: str, *, filters: Mapping[str, str] | None = None) -> int:
        params = {"select": "id"}
        if filters:
            params.update(filters)
        # PostgREST returns only IDs here; this is correct for the current small
        # owner dashboard. A future high-volume deployment should use a count RPC.
        return len(self._request("GET", table, params=params))

    def check_connection(self) -> None:
        for table in sorted(TABLES):
            self._request("GET", table, params={"select": "id", "limit": "1"})
