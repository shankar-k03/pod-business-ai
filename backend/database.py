"""Local SQLite bootstrap. Hosted persistence is handled by backend.storage via Supabase REST."""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("DATABASE_PATH", str(ROOT / "data" / "pod_business_ai.db")))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with db() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS products (
          id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, niche TEXT DEFAULT '',
          status TEXT NOT NULL DEFAULT 'IDEA', selling_price REAL, unit_cost REAL,
          views INTEGER, clicks INTEGER, sales INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS orders (
          id INTEGER PRIMARY KEY AUTOINCREMENT, external_id TEXT UNIQUE, product_name TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'NEW', revenue REAL NOT NULL DEFAULT 0,
          cost REAL NOT NULL DEFAULT 0, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS approvals (
          id INTEGER PRIMARY KEY AUTOINCREMENT, action_type TEXT NOT NULL, payload TEXT NOT NULL,
          reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'PENDING',
          created_at TEXT NOT NULL, decided_at TEXT
        );
        CREATE TABLE IF NOT EXISTS audit_log (
          id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL, action TEXT NOT NULL,
          details TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS agent_runs (
          id INTEGER PRIMARY KEY AUTOINCREMENT, department TEXT NOT NULL, task TEXT NOT NULL,
          output TEXT NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'DRAFT',
          created_at TEXT NOT NULL
        );
        """)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(products)")}
        additions = {
            "published_at": "TEXT", "evaluation_started_at": "TEXT", "archived_at": "TEXT",
            "archive_reason": "TEXT", "views_available": "INTEGER NOT NULL DEFAULT 0",
            "clicks_available": "INTEGER NOT NULL DEFAULT 0", "sales_available": "INTEGER NOT NULL DEFAULT 0",
            "metrics_updated_at": "TEXT", "currency": "TEXT NOT NULL DEFAULT 'INR'",
        }
        for name, definition in additions.items():
            if name not in columns:
                conn.execute(f"ALTER TABLE products ADD COLUMN {name} {definition}")
        conn.commit()
