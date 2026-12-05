from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

load_dotenv()
ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("DATABASE_PATH", str(ROOT / "data" / "pod_business_ai.db")))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

app = FastAPI(title=os.getenv("APP_NAME", "POD Business AI"), version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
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
        """)
        conn.commit()


@app.on_event("startup")
def startup() -> None:
    init_db()


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def audit(conn: sqlite3.Connection, actor: str, action: str, details: dict[str, Any]) -> None:
    conn.execute("INSERT INTO audit_log(actor,action,details,created_at) VALUES(?,?,?,?)",
                 (actor, action, json.dumps(details), now()))


class ProductIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    niche: str = ""
    status: str = "IDEA"
    selling_price: float | None = None
    unit_cost: float | None = None


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class ApprovalIn(BaseModel):
    decision: str = Field(pattern="^(APPROVE|REJECT)$")


@app.get("/")
def home():
    return FileResponse(ROOT / "frontend" / "index.html")


@app.get("/api/health")
def health():
    return {"status": "ok", "app": "POD Business AI", "mode": "local-safe", "timestamp": now()}


@app.get("/api/dashboard")
def dashboard():
    with db() as conn:
        products = conn.execute("SELECT COUNT(*) n FROM products").fetchone()["n"]
        active = conn.execute("SELECT COUNT(*) n FROM products WHERE status='PUBLISHED'").fetchone()["n"]
        orders = conn.execute("SELECT COUNT(*) n FROM orders").fetchone()["n"]
        revenue = conn.execute("SELECT COALESCE(SUM(revenue),0) n FROM orders").fetchone()["n"]
        costs = conn.execute("SELECT COALESCE(SUM(cost),0) n FROM orders").fetchone()["n"]
        pending = conn.execute("SELECT COUNT(*) n FROM approvals WHERE status='PENDING'").fetchone()["n"]
        recent = [dict(x) for x in conn.execute("SELECT * FROM products ORDER BY id DESC LIMIT 8")]
    return {"products": products, "published_products": active, "orders": orders,
            "revenue": revenue, "estimated_profit": revenue - costs,
            "pending_approvals": pending, "recent_products": recent}


@app.get("/api/products")
def list_products():
    with db() as conn:
        return [dict(x) for x in conn.execute("SELECT * FROM products ORDER BY id DESC")]


@app.post("/api/products")
def add_product(item: ProductIn):
    stamp = now()
    with db() as conn:
        cur = conn.execute("""INSERT INTO products(name,niche,status,selling_price,unit_cost,created_at,updated_at)
          VALUES(?,?,?,?,?,?,?)""",
          (item.name, item.niche, item.status, item.selling_price, item.unit_cost, stamp, stamp))
        audit(conn, "owner", "product.created", {"product_id": cur.lastrowid, "name": item.name})
        conn.commit()
        return {"id": cur.lastrowid, "message": "Product idea saved."}


@app.get("/api/approvals")
def list_approvals():
    with db() as conn:
        return [dict(x) for x in conn.execute("SELECT * FROM approvals ORDER BY id DESC")]


@app.post("/api/approvals/{approval_id}/decision")
def decide_approval(approval_id: int, body: ApprovalIn):
    with db() as conn:
        row = conn.execute("SELECT * FROM approvals WHERE id=?", (approval_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Approval not found")
        if row["status"] != "PENDING":
            raise HTTPException(409, "This approval has already been decided")
        conn.execute("UPDATE approvals SET status=?,decided_at=? WHERE id=?",
                     (body.decision, now(), approval_id))
        audit(conn, "owner", "approval." + body.decision.lower(), {"approval_id": approval_id})
        conn.commit()
    return {"status": body.decision}


async def ask_configured_model(message: str) -> str | None:
    base = os.getenv("AI_BASE_URL", "").strip().rstrip("/")
    model = os.getenv("AI_MODEL", "").strip()
    if not base or not model:
        return None
    headers = {"Content-Type": "application/json"}
    key = os.getenv("AI_API_KEY", "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    system = ("You are the strategy and operations assistant for a print-on-demand business. "
              "Use only provided business facts. Clearly label assumptions and unknowns. "
              "Never claim an action was performed unless an integration confirms it. "
              "Do not publish, change live prices, spend money, issue refunds or delete live listings.")
    try:
        async with httpx.AsyncClient(timeout=float(os.getenv("AI_TIMEOUT_SECONDS", "45"))) as client:
            response = await client.post(base + "/chat/completions", headers=headers,
                json={"model": model, "messages":[{"role":"system","content":system},
                                                   {"role":"user","content":message}]})
            response.raise_for_status()
            return response.json()["choices"][0]["message"]["content"]
    except Exception as exc:
        return f"AI model connection failed ({type(exc).__name__}). Check AI_BASE_URL / AI_MODEL. Safe advisor mode remains available."


@app.post("/api/chat")
async def chat(body: ChatIn):
    question = body.message.strip()
    with db() as conn:
        summary = {
            "products": conn.execute("SELECT COUNT(*) FROM products").fetchone()[0],
            "orders": conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0],
            "revenue": conn.execute("SELECT COALESCE(SUM(revenue),0) FROM orders").fetchone()[0],
            "pending_approvals": conn.execute("SELECT COUNT(*) FROM approvals WHERE status='PENDING'").fetchone()[0],
        }
        audit(conn, "assistant", "chat.message", {"message": question[:500]})
        conn.commit()
    model_answer = await ask_configured_model(
        "User question: " + question + "\nCurrent database summary (not external market research): " + json.dumps(summary))
    if model_answer:
        answer = model_answer
    else:
        answer = ("POD Business AI is running in safe advisor mode.\n\n"
                  f"Current records: {summary['products']} products, {summary['orders']} orders, "
                  f"revenue ₹{summary['revenue']:.2f}, and {summary['pending_approvals']} pending approvals.\n\n"
                  "Add products and verified order data to the dashboard. To enable conversational AI without a paid API, "
                  "connect a local OpenAI-compatible model in your .env file (AI_BASE_URL and AI_MODEL). "
                  "I will not invent sales, trends or competitor metrics.")
    return {"answer": answer, "mode": "connected_model" if model_answer else "safe_advisor",
            "business_context": summary}


@app.get("/api/audit")
def get_audit():
    with db() as conn:
        return [dict(x) for x in conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT 100")]
