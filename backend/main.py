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
from pydantic import BaseModel, Field, ConfigDict

load_dotenv()
ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("DATABASE_PATH", str(ROOT / "data" / "pod_business_ai.db")))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

app = FastAPI(title=os.getenv("APP_NAME", "POD Business AI"), version="0.2.0")
# This is a local-development default. Configure an explicit trusted origin before public deployment.
allowed_origins = [x.strip() for x in os.getenv("CORS_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000").split(",") if x.strip()]
app.add_middleware(CORSMiddleware, allow_origins=allowed_origins, allow_methods=["GET", "POST", "PATCH"], allow_headers=["Content-Type", "Authorization"])


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def audit(conn: sqlite3.Connection, actor: str, action: str, details: dict[str, Any]) -> None:
    conn.execute("INSERT INTO audit_log(actor,action,details,created_at) VALUES(?,?,?,?)",
                 (actor, action, json.dumps(details), now()))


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
        # Additive migrations keep existing local databases intact.
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(products)")}
        additions = {
            "published_at": "TEXT",
            "evaluation_started_at": "TEXT",
            "archived_at": "TEXT",
            "archive_reason": "TEXT",
            "views_available": "INTEGER NOT NULL DEFAULT 0",
            "clicks_available": "INTEGER NOT NULL DEFAULT 0",
            "sales_available": "INTEGER NOT NULL DEFAULT 0",
            "metrics_updated_at": "TEXT",
            "currency": "TEXT NOT NULL DEFAULT 'INR'",
        }
        for name, definition in additions.items():
            if name not in columns:
                conn.execute(f"ALTER TABLE products ADD COLUMN {name} {definition}")
        conn.commit()


@app.on_event("startup")
def startup() -> None:
    init_db()


class ProductIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=160)
    niche: str = Field(default="", max_length=160)
    status: str = "IDEA"
    selling_price: float | None = Field(default=None, ge=0)
    unit_cost: float | None = Field(default=None, ge=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)


class ProductMetricsIn(BaseModel):
    views: int | None = Field(default=None, ge=0)
    clicks: int | None = Field(default=None, ge=0)
    sales: int | None = Field(default=None, ge=0)


class ProductLifecycleIn(BaseModel):
    status: str
    reason: str = Field(default="", max_length=1000)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class ApprovalIn(BaseModel):
    decision: str = Field(pattern="^(APPROVE|REJECT)$")


class ApprovalCreateIn(BaseModel):
    action_type: str = Field(min_length=1, max_length=80)
    payload: dict[str, Any]
    reason: str = Field(min_length=1, max_length=1000)


@app.get("/")
def home():
    return FileResponse(ROOT / "frontend" / "index.html")


@app.get("/api/health")
def health():
    return {"status": "ok", "app": "POD Business AI", "version": app.version, "mode": "local-safe", "timestamp": now()}


@app.get("/api/agents")
def list_agents():
    from backend.agents import AGENTS
    return {"manager": "CEO / Central Business Manager", "agents": AGENTS}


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
        lifecycle = {r["status"]: r["n"] for r in conn.execute("SELECT status,COUNT(*) n FROM products GROUP BY status")}
    return {"products": products, "published_products": active, "orders": orders,
            "revenue": revenue, "estimated_profit": revenue - costs,
            "pending_approvals": pending, "recent_products": recent, "lifecycle": lifecycle}


@app.get("/api/products")
def list_products():
    with db() as conn:
        return [dict(x) for x in conn.execute("SELECT * FROM products ORDER BY id DESC")]


@app.post("/api/products")
def add_product(item: ProductIn):
    allowed = {"IDEA", "RESEARCHED", "DESIGNED", "DRAFT"}
    if item.status not in allowed:
        raise HTTPException(400, "New products can start only in IDEA, RESEARCHED, DESIGNED or DRAFT.")
    stamp = now()
    with db() as conn:
        cur = conn.execute("""INSERT INTO products(name,niche,status,selling_price,unit_cost,currency,created_at,updated_at)
          VALUES(?,?,?,?,?,?,?,?)""",
          (item.name, item.niche, item.status, item.selling_price, item.unit_cost, item.currency.upper(), stamp, stamp))
        audit(conn, "owner", "product.created", {"product_id": cur.lastrowid, "name": item.name})
        conn.commit()
        return {"id": cur.lastrowid, "message": "Product idea saved."}


@app.patch("/api/products/{product_id}/metrics")
def update_product_metrics(product_id: int, body: ProductMetricsIn):
    supplied = body.model_dump(exclude_unset=True)
    if not supplied:
        raise HTTPException(400, "Provide at least one metric. Omit unavailable metrics; do not enter zero unless verified.")
    fields = []
    values: list[Any] = []
    stamp = now()
    for metric, value in supplied.items():
        fields.extend([f"{metric}=?", f"{metric}_available=?"])
        values.extend([value, 1 if value is not None else 0])
    fields.extend(["metrics_updated_at=?", "updated_at=?"])
    values.extend([stamp, stamp, product_id])
    with db() as conn:
        row = conn.execute("SELECT id FROM products WHERE id=?", (product_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Product not found")
        conn.execute(f"UPDATE products SET {','.join(fields)} WHERE id=?", values)
        audit(conn, "owner", "product.metrics_updated", {"product_id": product_id, "metrics": supplied, "source": "owner_entered"})
        conn.commit()
    return {"message": "Metrics saved. Unprovided metrics were left unchanged.", "updated": supplied}


@app.post("/api/products/{product_id}/lifecycle")
def change_product_lifecycle(product_id: int, body: ProductLifecycleIn):
    transitions = {
        "IDEA": {"RESEARCHED"},
        "RESEARCHED": {"DESIGNED", "IDEA"},
        "DESIGNED": {"DRAFT", "RESEARCHED"},
        "DRAFT": {"PENDING_APPROVAL"},
        "PENDING_APPROVAL": {"APPROVED", "DRAFT"},
        "APPROVED": {"PUBLISHED", "DRAFT"},
        "PUBLISHED": {"EVALUATING"},
        "EVALUATING": {"WINNER", "RETEST"},
        "WINNER": {"EVALUATING"},
        "RETEST": {"EVALUATING", "ARCHIVED"},
        "ARCHIVED": set(),
    }
    target = body.status.upper()
    with db() as conn:
        row = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Product not found")
        current = row["status"]
        if target not in transitions.get(current, set()):
            raise HTTPException(409, f"Invalid lifecycle transition: {current} → {target}")
        if target == "PUBLISHED":
            raise HTTPException(403, "Publishing must be performed through a verified marketplace integration and explicit owner approval.")
        if target == "ARCHIVED":
            raise HTTPException(403, "Archiving a product requires an approval request; use the approval queue.")
        stamp = now()
        published_at = stamp if target == "EVALUATING" and current == "PUBLISHED" else row["published_at"]
        evaluation_started = stamp if target == "EVALUATING" else row["evaluation_started_at"]
        conn.execute("UPDATE products SET status=?,published_at=?,evaluation_started_at=?,updated_at=? WHERE id=?",
                     (target, published_at, evaluation_started, stamp, product_id))
        audit(conn, "owner", "product.lifecycle_changed", {"product_id": product_id, "from": current, "to": target, "reason": body.reason})
        conn.commit()
    return {"product_id": product_id, "from": current, "status": target}


@app.post("/api/products/{product_id}/request-archive")
def request_product_archive(product_id: int, body: ProductLifecycleIn):
    with db() as conn:
        row = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Product not found")
        if row["status"] not in {"EVALUATING", "RETEST", "WINNER"}:
            raise HTTPException(409, "Only evaluated products can be considered for archiving.")
        conn.execute("INSERT INTO approvals(action_type,payload,reason,status,created_at) VALUES(?,?,?,?,?)",
                     ("product.archive", json.dumps({"product_id": product_id}), body.reason or "Owner review requested for product archive.", "PENDING", now()))
        approval_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        audit(conn, "assistant", "product.archive_requested", {"product_id": product_id, "approval_id": approval_id})
        conn.commit()
    return {"approval_id": approval_id, "status": "PENDING", "message": "Archive request created; product remains unchanged."}


@app.get("/api/finance/profit-estimate")
def profit_estimate(selling_price: float, product_cost: float, shipping_cost: float = 0,
                    marketplace_fee_percent: float = 0, payment_fee_percent: float = 0,
                    other_costs: float = 0):
    numbers = [selling_price, product_cost, shipping_cost, marketplace_fee_percent, payment_fee_percent, other_costs]
    if any(x < 0 for x in numbers) or marketplace_fee_percent > 100 or payment_fee_percent > 100:
        raise HTTPException(400, "Costs and prices must be non-negative; fee percentages must be 0–100.")
    fees = selling_price * (marketplace_fee_percent + payment_fee_percent) / 100
    profit = selling_price - product_cost - shipping_cost - other_costs - fees
    margin = (profit / selling_price * 100) if selling_price else None
    return {"currency": "INR", "selling_price": selling_price, "estimated_fees": round(fees, 2),
            "estimated_profit": round(profit, 2), "profit_margin_percent": round(margin, 2) if margin is not None else None,
            "note": "Estimate only. Replace assumptions with verified supplier, shipping, marketplace and payment fees."}


@app.get("/api/approvals")
def list_approvals():
    with db() as conn:
        return [dict(x) for x in conn.execute("SELECT * FROM approvals ORDER BY id DESC")]


@app.post("/api/approvals")
def create_approval(body: ApprovalCreateIn):
    with db() as conn:
        cur = conn.execute("INSERT INTO approvals(action_type,payload,reason,status,created_at) VALUES(?,?,?,?,?)",
                           (body.action_type, json.dumps(body.payload), body.reason, "PENDING", now()))
        audit(conn, "assistant", "approval.created", {"approval_id": cur.lastrowid, "action_type": body.action_type})
        conn.commit()
        return {"id": cur.lastrowid, "status": "PENDING"}


@app.post("/api/approvals/{approval_id}/decision")
def decide_approval(approval_id: int, body: ApprovalIn):
    with db() as conn:
        row = conn.execute("SELECT * FROM approvals WHERE id=?", (approval_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Approval not found")
        if row["status"] != "PENDING":
            raise HTTPException(409, "This approval has already been decided")
        # Approval records a decision only; it does not silently execute external actions.
        conn.execute("UPDATE approvals SET status=?,decided_at=? WHERE id=?",
                     (body.decision, now(), approval_id))
        audit(conn, "owner", "approval." + body.decision.lower(), {"approval_id": approval_id, "action_type": row["action_type"]})
        conn.commit()
    return {"status": body.decision, "executed": False, "message": "Decision recorded. No external action was executed."}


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
            "product_statuses": {r["status"]: r["n"] for r in conn.execute("SELECT status,COUNT(*) n FROM products GROUP BY status")},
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
                  f"revenue ₹{summary['revenue']:.2f}, and {summary['pending_approvals']} pending approvals.\n"
                  f"Product pipeline: {json.dumps(summary['product_statuses'])}.\n\n"
                  "Add verified product and order data. No market, sales or competitor facts are invented.")
    return {"answer": answer, "mode": "connected_model" if model_answer else "safe_advisor",
            "business_context": summary}


@app.get("/api/audit")
def get_audit():
    with db() as conn:
        return [dict(x) for x in conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT 100")]
