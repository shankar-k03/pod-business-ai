from __future__ import annotations

import json
import os
from pathlib import Path
from datetime import datetime, timezone
from typing import Any

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ConfigDict
load_dotenv()

ROOT = Path(__file__).resolve().parent.parent

from backend.database import db, init_db, DATABASE_URL
from backend.model_router import generate as generate_model, model_health

app = FastAPI(title=os.getenv("APP_NAME", "POD Business AI"), version="0.2.0")
# This is a local-development default. Configure an explicit trusted origin before public deployment.
allowed_origins = [x.strip() for x in os.getenv("CORS_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000").split(",") if x.strip()]
app.add_middleware(CORSMiddleware, allow_origins=allowed_origins, allow_methods=["GET", "POST", "PATCH"], allow_headers=["Content-Type", "Authorization"])


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def audit(conn: Any, actor: str, action: str, details: dict[str, Any]) -> None:
    conn.execute("INSERT INTO audit_log(actor,action,details,created_at) VALUES(?,?,?,?)",
                 (actor, action, json.dumps(details), now()))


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


class AgentTaskIn(BaseModel):
    task: str = Field(min_length=3, max_length=4000)
    department: str | None = Field(default=None, max_length=40)


class ProductUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    niche: str | None = Field(default=None, max_length=160)
    selling_price: float | None = Field(default=None, ge=0)
    unit_cost: float | None = Field(default=None, ge=0)


class OrderIn(BaseModel):
    external_id: str | None = Field(default=None, max_length=160)
    product_name: str = Field(min_length=1, max_length=160)
    status: str = Field(default="NEW", max_length=40)
    revenue: float = Field(default=0, ge=0)
    cost: float = Field(default=0, ge=0)


class OrderUpdateIn(BaseModel):
    status: str | None = Field(default=None, max_length=40)
    revenue: float | None = Field(default=None, ge=0)
    cost: float | None = Field(default=None, ge=0)


@app.get("/")
def home():
    return FileResponse(ROOT / "frontend" / "index.html")


@app.get("/api/health")
def health():
    return {"status": "ok", "app": "POD Business AI", "version": app.version, "mode": "local-safe", "timestamp": now(), "ai": model_health()}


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
          VALUES(?,?,?,?,?,?,?,?) RETURNING id""",
          (item.name, item.niche, item.status, item.selling_price, item.unit_cost, item.currency.upper(), stamp, stamp))
        product_id = cur.fetchone()["id"]
        audit(conn, "owner", "product.created", {"product_id": product_id, "name": item.name})
        conn.commit()
        return {"id": product_id, "message": "Product idea saved."}


@app.patch("/api/products/{product_id}")
def edit_product(product_id: int, body: ProductUpdateIn):
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(400, "Provide at least one product field to update.")
    if "name" in changes and changes["name"] is not None:
        changes["name"] = changes["name"].strip()
        if not changes["name"]:
            raise HTTPException(400, "Product name cannot be empty.")
    if "niche" in changes and changes["niche"] is not None:
        changes["niche"] = changes["niche"].strip()
    stamp = now()
    assignments = [f"{key}=?" for key in changes]
    values = list(changes.values())
    assignments.append("updated_at=?")
    values.extend([stamp, product_id])
    with db() as conn:
        row = conn.execute("SELECT id FROM products WHERE id=?", (product_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Product not found")
        conn.execute(f"UPDATE products SET {','.join(assignments)} WHERE id=?", values)
        audit(conn, "owner", "product.updated", {"product_id": product_id, "fields": list(changes)})
        conn.commit()
    return {"id": product_id, "message": "Product updated."}


@app.delete("/api/products/{product_id}")
def delete_product(product_id: int):
    with db() as conn:
        row = conn.execute("SELECT id,status,name FROM products WHERE id=?", (product_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Product not found")
        if row["status"] not in {"IDEA", "RESEARCHED", "DESIGNED", "DRAFT", "ARCHIVED"}:
            raise HTTPException(409, "Only unpublished or archived products can be deleted.")
        conn.execute("DELETE FROM products WHERE id=?", (product_id,))
        audit(conn, "owner", "product.deleted", {"product_id": product_id, "name": row["name"]})
        conn.commit()
    return {"id": product_id, "message": "Product deleted."}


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
        inserted = conn.execute("INSERT INTO approvals(action_type,payload,reason,status,created_at) VALUES(?,?,?,?,?) RETURNING id",
                     ("product.archive", json.dumps({"product_id": product_id}), body.reason or "Owner review requested for product archive.", "PENDING", now()))
        approval_id = inserted.fetchone()["id"]
        audit(conn, "assistant", "product.archive_requested", {"product_id": product_id, "approval_id": approval_id})
        conn.commit()
    return {"approval_id": approval_id, "status": "PENDING", "message": "Archive request created; product remains unchanged."}


@app.get("/api/orders")
def list_orders():
    with db() as conn:
        return [dict(row) for row in conn.execute("SELECT * FROM orders ORDER BY id DESC")]


@app.post("/api/orders")
def create_order(body: OrderIn):
    stamp = now()
    with db() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO orders(external_id,product_name,status,revenue,cost,created_at) VALUES(?,?,?,?,?,?) RETURNING id",
                (body.external_id, body.product_name.strip(), body.status.upper(), body.revenue, body.cost, stamp),
            )
            order_id = cur.fetchone()["id"]
        except Exception as exc:
            if body.external_id:
                raise HTTPException(409, "An order with this external ID already exists.") from exc
            raise
        audit(conn, "owner", "order.created", {"order_id": order_id, "product_name": body.product_name})
        conn.commit()
    return {"id": order_id, "message": "Order recorded."}


@app.patch("/api/orders/{order_id}")
def update_order(order_id: int, body: OrderUpdateIn):
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(400, "Provide at least one order field to update.")
    if "status" in changes and changes["status"] is not None:
        changes["status"] = changes["status"].strip().upper()
        if not changes["status"]:
            raise HTTPException(400, "Order status cannot be empty.")
    assignments = [f"{key}=?" for key in changes]
    values = list(changes.values()) + [order_id]
    with db() as conn:
        row = conn.execute("SELECT id FROM orders WHERE id=?", (order_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Order not found")
        conn.execute(f"UPDATE orders SET {','.join(assignments)} WHERE id=?", values)
        audit(conn, "owner", "order.updated", {"order_id": order_id, "fields": list(changes)})
        conn.commit()
    return {"id": order_id, "message": "Order updated."}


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
        cur = conn.execute("INSERT INTO approvals(action_type,payload,reason,status,created_at) VALUES(?,?,?,?,?) RETURNING id",
                           (body.action_type, json.dumps(body.payload), body.reason, "PENDING", now()))
        approval_id = cur.fetchone()["id"]
        audit(conn, "assistant", "approval.created", {"approval_id": approval_id, "action_type": body.action_type})
        conn.commit()
        return {"id": approval_id, "status": "PENDING"}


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
    system = (
        "You are the strategy and operations assistant for a print-on-demand business. "
        "Use only provided business facts. Clearly label assumptions and unknowns. "
        "Never claim an action was performed unless an integration confirms it. "
        "Do not publish, change live prices, spend money, issue refunds or delete live listings."
    )
    result = await generate_model(
        [{"role": "system", "content": system}, {"role": "user", "content": message}],
        task_class="complex",
    )
    return result.content if result else None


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



async def ask_agent_model(department: str, task: str, business_context: str) -> str | None:
    from backend.agents import AGENTS
    role = next((item for item in AGENTS if item["id"] == department), None)
    role_description = role["name"] + ": " + "; ".join(role["responsibilities"]) if role else "CEO / Central Business Manager"
    system = (
        "You are a specialist inside POD Business AI. Your role is " + role_description + ". "
        "Produce practical work for a print-on-demand business. Separate verified facts, assumptions and unknowns. "
        "Never fabricate market trends, competitors, supplier costs, platform rules, views, clicks, sales or orders. "
        "If external research is needed without sources, provide a research plan and say it is unverified. "
        "Create drafts only. Never publish, change live prices, spend money, contact customers, issue refunds, "
        "order stock or delete/unpublish live listings. Return clear headings and actionable steps."
    )
    routine = {"design", "seo", "marketing", "support", "product"}
    result = await generate_model(
        [{"role": "system", "content": system},
         {"role": "user", "content": "Task:\n" + task + "\n\nBusiness context:\n" + business_context}],
        task_class="routine" if department in routine else "complex",
    )
    return result.content if result else None


@app.post("/api/agent/execute")
async def execute_agent_task(body: AgentTaskIn):
    from backend.manager import route_task, build_agent_context
    try:
        department = route_task(body.task, body.department)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    with db() as conn:
        snapshot = {
            "product_count": conn.execute("SELECT COUNT(*) FROM products").fetchone()[0],
            "product_pipeline": {r["status"]: r["n"] for r in conn.execute("SELECT status,COUNT(*) n FROM products GROUP BY status")},
            "recent_products": [dict(r) for r in conn.execute("SELECT id,name,niche,status,selling_price,unit_cost,views,clicks,sales,views_available,clicks_available,sales_available FROM products ORDER BY id DESC LIMIT 12")],
            "order_count": conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0],
            "recorded_revenue": conn.execute("SELECT COALESCE(SUM(revenue),0) FROM orders").fetchone()[0],
            "pending_approvals": conn.execute("SELECT COUNT(*) FROM approvals WHERE status='PENDING'").fetchone()[0],
        }
    context = build_agent_context(snapshot)
    output = await ask_agent_model(department, body.task, context)
    mode = "connected_model" if output else "template_mode"
    if output is None:
        output = (
            "## " + department.title() + " task brief\\n\\n"
            "**Task:** " + body.task + "\\n\\n"
            "**Available business context:** " + json.dumps(snapshot, ensure_ascii=False) + "\\n\\n"
            "**Next step:** Connect an OpenAI-compatible model using AI_BASE_URL and AI_MODEL to generate a full specialist draft. "
            "No external research or business action was performed."
        )
    with db() as conn:
        cur = conn.execute("INSERT INTO agent_runs(department,task,output,mode,status,created_at) VALUES(?,?,?,?,?,?) RETURNING id",
                           (department, body.task, output, mode, "DRAFT", now()))
        run_id = cur.fetchone()["id"]
        audit(conn, "assistant", "agent.task_created", {"run_id": run_id, "department": department, "mode": mode})
        conn.commit()
        return {"id": run_id, "department": department, "task": body.task,
                "output": output, "mode": mode, "status": "DRAFT",
                "message": "Draft created. Review it before using it in your business."}


@app.get("/api/agent/history")
def agent_history():
    with db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM agent_runs ORDER BY id DESC LIMIT 50")]
