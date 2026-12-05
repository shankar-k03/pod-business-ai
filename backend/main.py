from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent

from backend.database import init_db
from backend.model_router import generate as generate_model, model_health
from backend.storage import Repository
from backend.supabase_store import SupabaseRestStore

store = Repository.from_environment()
app = FastAPI(title=os.getenv("APP_NAME", "POD Business AI"), version="0.4.0")
allowed_origins = [x.strip() for x in os.getenv(
    "CORS_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000"
).split(",") if x.strip()]
app.add_middleware(
    CORSMiddleware, allow_origins=allowed_origins,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization"], allow_credentials=True,
)

import hashlib
import hmac
import secrets
import time
from fastapi import Request
from fastapi.responses import JSONResponse

SESSION_COOKIE = "pod_owner_session"
SESSION_TTL_SECONDS = int(os.getenv("SESSION_TTL_SECONDS", "43200"))
ROLE_PERMISSIONS = {
    "owner": {"read", "operate", "admin"},
    "operator": {"read", "operate"},
    "viewer": {"read"},
}
OWNER_ROLE = os.getenv("OWNER_ROLE", "owner").strip().lower()
_LOGIN_FAILURES: dict[str, list[float]] = {}
_LOGIN_WINDOW_SECONDS = 900
_LOGIN_MAX_FAILURES = 8


def _auth_configured() -> bool:
    return bool(os.getenv("OWNER_PASSWORD", "").strip())


def _session_secret() -> str:
    return os.getenv("SESSION_SECRET", "").strip()


def _session_signature(payload: str) -> str:
    return hmac.new(_session_secret().encode(), payload.encode(), hashlib.sha256).hexdigest()


def _session_role(request: Request) -> str | None:
    token = request.cookies.get(SESSION_COOKIE, "")
    if not token or not _session_secret():
        return None
    try:
        payload, signature = token.rsplit(".", 1)
        if not secrets.compare_digest(_session_signature(payload), signature):
            return None
        expires, role = payload.split(":", 1)
        if int(expires) < int(time.time()) or role not in ROLE_PERMISSIONS:
            return None
        return role
    except (ValueError, TypeError):
        return None


def _required_scope(method: str, path: str) -> str:
    if method in {"GET", "HEAD", "OPTIONS"}:
        return "read"
    if path.endswith("/decision") or method == "DELETE":
        return "admin"
    return "operate"


@app.middleware("http")
async def owner_security_middleware(request: Request, call_next):
    path = request.url.path
    if not path.startswith("/api/") or path in {
        "/api/health", "/api/auth/login", "/api/auth/session", "/api/auth/logout"
    }:
        return await call_next(request)
    # Local development remains convenient. Hosted Supabase mode is blocked at startup
    # unless owner authentication is configured.
    if not _auth_configured():
        # Hosted Supabase deployments are stopped by the startup guard below.
        return await call_next(request)
    role = _session_role(request)
    if not role:
        return JSONResponse(status_code=401, content={"detail": "Please sign in to continue."})
    origin = request.headers.get("origin")
    if request.method not in {"GET", "HEAD", "OPTIONS"} and origin:
        if origin.rstrip("/") not in {item.rstrip("/") for item in allowed_origins}:
            return JSONResponse(status_code=403, content={"detail": "Cross-origin request blocked."})
    scope = _required_scope(request.method, path)
    if scope not in ROLE_PERMISSIONS[role]:
        return JSONResponse(status_code=403, content={"detail": "Your account role cannot perform this action."})
    request.state.owner_role = role
    return await call_next(request)


class LoginIn(BaseModel):
    password: str = Field(min_length=1, max_length=512)


@app.post("/api/auth/login")
def owner_login(body: LoginIn, request: Request):
    configured_password = os.getenv("OWNER_PASSWORD", "")
    secret = _session_secret()
    if not configured_password or not secret:
        raise HTTPException(503, "Owner login is not configured. Set OWNER_PASSWORD and SESSION_SECRET.")
    client_ip = request.client.host if request.client else "unknown"
    current_time = time.time()
    recent_failures = [stamp for stamp in _LOGIN_FAILURES.get(client_ip, [])
                       if current_time - stamp < _LOGIN_WINDOW_SECONDS]
    _LOGIN_FAILURES[client_ip] = recent_failures
    if len(recent_failures) >= _LOGIN_MAX_FAILURES:
        raise HTTPException(429, "Too many failed sign-in attempts. Try again in 15 minutes.")
    if not secrets.compare_digest(body.password.encode(), configured_password.encode()):
        _LOGIN_FAILURES[client_ip].append(current_time)
        audit("security", "auth.login_failed", {"ip": client_ip})
        raise HTTPException(401, "Incorrect password.")
    _LOGIN_FAILURES.pop(client_ip, None)
    role = OWNER_ROLE if OWNER_ROLE in ROLE_PERMISSIONS else "owner"
    expires = int(time.time()) + max(300, min(SESSION_TTL_SECONDS, 604800))
    payload = f"{expires}:{role}"
    response = JSONResponse({"authenticated": True, "role": role, "expires_in": expires - int(time.time())})
    secure_cookie = os.getenv("COOKIE_SECURE", "").lower() in {"1", "true", "yes"} or os.getenv("APP_ENV", "").lower() == "production"
    response.set_cookie(
        SESSION_COOKIE, payload + "." + _session_signature(payload),
        max_age=expires - int(time.time()), httponly=True, secure=secure_cookie,
        samesite="strict", path="/",
    )
    audit("owner", "auth.login", {"role": role})
    return response


@app.get("/api/auth/session")
def owner_session(request: Request):
    if not _auth_configured():
        return {"authenticated": True, "role": "local-development"}
    role = _session_role(request)
    return {"authenticated": bool(role), "role": role}


@app.post("/api/auth/logout")
def owner_logout():
    response = JSONResponse({"authenticated": False})
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="strict")
    audit("owner", "auth.logout", {})
    return response



def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def audit(actor: str, action: str, details: dict[str, Any]) -> None:
    store.audit(actor, action, details, now())


@app.on_event("startup")
def startup() -> None:
    if store.mode == "sqlite":
        init_db()
    store.check_connection()
    if (isinstance(store.remote, SupabaseRestStore) or os.getenv("APP_ENV", "development").lower() == "production") and (
        not _auth_configured() or len(os.getenv("OWNER_PASSWORD", "")) < 12 or len(_session_secret()) < 32
    ):
        raise RuntimeError("Hosted Supabase mode requires OWNER_PASSWORD (12+ characters) and SESSION_SECRET (32+ characters).")
    if _auth_configured() and (not _session_secret() or OWNER_ROLE not in ROLE_PERMISSIONS):
        raise RuntimeError("Set SESSION_SECRET and OWNER_ROLE to owner, operator or viewer when owner authentication is enabled.")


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
    return {
        "status": "ok", "app": "POD Business AI", "version": app.version,
        "mode": store.mode, "timestamp": now(), "ai": model_health(),
    }


@app.get("/api/agents")
def list_agents():
    from backend.agents import AGENTS
    configured = bool(os.getenv("NVIDIA_API_KEY", "").strip())
    return {
        "manager": "CEO / Central Business Manager",
        "execution": "shared_model_with_specialist_prompts" if configured else "prompt_ready_model_not_configured",
        "agents": [{**agent, "execution_status": "model_connected" if configured else "awaiting_model_key"}
                   for agent in AGENTS],
    }


def build_business_report() -> dict[str, Any]:
    products = store.list("products", limit=500)
    orders = store.list("orders", limit=1000)
    revenue = sum(float(row.get("revenue") or 0) for row in orders)
    costs = sum(float(row.get("cost") or 0) for row in orders)
    profit = revenue - costs
    statuses: dict[str, int] = {}
    product_sales: dict[str, dict[str, Any]] = {}
    for order in orders:
        status = str(order.get("status") or "UNKNOWN").upper()
        statuses[status] = statuses.get(status, 0) + 1
        name = str(order.get("product_name") or "Unknown product")
        item = product_sales.setdefault(name, {"product_name": name, "orders": 0, "revenue": 0.0, "cost": 0.0})
        item["orders"] += 1
        item["revenue"] += float(order.get("revenue") or 0)
        item["cost"] += float(order.get("cost") or 0)
    top_products = sorted(
        [{**item, "profit": item["revenue"] - item["cost"]} for item in product_sales.values()],
        key=lambda item: item["revenue"], reverse=True,
    )[:8]
    pipeline: dict[str, int] = {}
    for product in products:
        status = str(product.get("status") or "UNKNOWN")
        pipeline[status] = pipeline.get(status, 0) + 1
    known_views = sum(int(p.get("views") or 0) for p in products if p.get("views_available"))
    known_clicks = sum(int(p.get("clicks") or 0) for p in products if p.get("clicks_available"))
    known_sales = sum(int(p.get("sales") or 0) for p in products if p.get("sales_available"))
    return {
        "currency": "INR", "order_statuses": statuses, "product_pipeline": pipeline,
        "top_products": top_products, "known_metrics": {
            "views": known_views, "clicks": known_clicks, "sales": known_sales,
            "products_with_views": sum(1 for p in products if p.get("views_available")),
            "products_with_clicks": sum(1 for p in products if p.get("clicks_available")),
            "products_with_sales": sum(1 for p in products if p.get("sales_available")),
        },
        "average_order_value": revenue / len(orders) if orders else 0,
        "profit_margin_percent": (profit / revenue * 100) if revenue else None,
        "orders_recorded": len(orders), "revenue": revenue, "costs": costs, "profit": profit,
        "data_note": "Reports include only records entered in this app; marketplace analytics are not connected.",
    }


@app.get("/api/reports/overview")
def reports_overview():
    return build_business_report()


@app.get("/api/dashboard")
def dashboard():
    products = store.count("products")
    active = store.count("products", {"status": "eq.PUBLISHED"})
    orders = store.count("orders")
    revenue = store.total("orders", "revenue")
    costs = store.total("orders", "cost")
    pending = store.count("approvals", {"status": "eq.PENDING"})
    recent = store.list("products", limit=8)
    lifecycle = store.grouped_count("products", "status")
    return {
        "products": products, "published_products": active, "orders": orders,
        "revenue": revenue, "estimated_profit": revenue - costs,
        "pending_approvals": pending, "recent_products": recent, "lifecycle": lifecycle,
        "average_order_value": revenue / orders if orders else 0,
        "profit_margin_percent": ((revenue - costs) / revenue * 100) if revenue else None,
    }


@app.get("/api/products")
def list_products():
    return store.list("products")


@app.post("/api/products")
def add_product(item: ProductIn):
    if item.status not in {"IDEA", "RESEARCHED", "DESIGNED", "DRAFT"}:
        raise HTTPException(400, "New products can start only in IDEA, RESEARCHED, DESIGNED or DRAFT.")
    stamp = now()
    row = store.insert("products", {
        "name": item.name, "niche": item.niche, "status": item.status,
        "selling_price": item.selling_price, "unit_cost": item.unit_cost,
        "currency": item.currency.upper(), "created_at": stamp, "updated_at": stamp,
    })
    audit("owner", "product.created", {"product_id": row["id"], "name": item.name})
    return {"id": row["id"], "message": "Product idea saved."}


@app.patch("/api/products/{product_id}")
def edit_product(product_id: int, body: ProductUpdateIn):
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(400, "Provide at least one product field to update.")
    if changes.get("name") is not None:
        changes["name"] = changes["name"].strip()
        if not changes["name"]:
            raise HTTPException(400, "Product name cannot be empty.")
    if changes.get("niche") is not None:
        changes["niche"] = changes["niche"].strip()
    if not store.get("products", product_id):
        raise HTTPException(404, "Product not found")
    changes["updated_at"] = now()
    store.update("products", product_id, changes)
    audit("owner", "product.updated", {"product_id": product_id, "fields": list(body.model_dump(exclude_unset=True))})
    return {"id": product_id, "message": "Product updated."}


@app.delete("/api/products/{product_id}")
def delete_product(product_id: int):
    row = store.get("products", product_id)
    if not row:
        raise HTTPException(404, "Product not found")
    if row["status"] not in {"IDEA", "RESEARCHED", "DESIGNED", "DRAFT", "ARCHIVED"}:
        raise HTTPException(409, "Only unpublished or archived products can be deleted.")
    store.delete("products", product_id)
    audit("owner", "product.deleted", {"product_id": product_id, "name": row["name"]})
    return {"id": product_id, "message": "Product deleted."}


@app.patch("/api/products/{product_id}/metrics")
def update_product_metrics(product_id: int, body: ProductMetricsIn):
    supplied = body.model_dump(exclude_unset=True)
    if not supplied:
        raise HTTPException(400, "Provide at least one metric. Omit unavailable metrics; do not enter zero unless verified.")
    if not store.get("products", product_id):
        raise HTTPException(404, "Product not found")
    changes: dict[str, Any] = {"metrics_updated_at": now(), "updated_at": now()}
    for metric, value in supplied.items():
        changes[metric] = value
        changes[metric + "_available"] = 1 if value is not None else 0
    store.update("products", product_id, changes)
    audit("owner", "product.metrics_updated", {"product_id": product_id, "metrics": supplied, "source": "owner_entered"})
    return {"message": "Metrics saved. Unprovided metrics were left unchanged.", "updated": supplied}


@app.post("/api/products/{product_id}/lifecycle")
def change_product_lifecycle(product_id: int, body: ProductLifecycleIn):
    transitions = {
        "IDEA": {"RESEARCHED"}, "RESEARCHED": {"DESIGNED", "IDEA"},
        "DESIGNED": {"DRAFT", "RESEARCHED"}, "DRAFT": {"PENDING_APPROVAL"},
        "PENDING_APPROVAL": {"APPROVED", "DRAFT"}, "APPROVED": {"PUBLISHED", "DRAFT"},
        "PUBLISHED": {"EVALUATING"}, "EVALUATING": {"WINNER", "RETEST"},
        "WINNER": {"EVALUATING"}, "RETEST": {"EVALUATING", "ARCHIVED"}, "ARCHIVED": set(),
    }
    row = store.get("products", product_id)
    if not row:
        raise HTTPException(404, "Product not found")
    current, target = row["status"], body.status.upper()
    if target not in transitions.get(current, set()):
        raise HTTPException(409, f"Invalid lifecycle transition: {current} → {target}")
    if target == "PUBLISHED":
        raise HTTPException(403, "Publishing must be performed through a verified marketplace integration and explicit owner approval.")
    if target == "ARCHIVED":
        raise HTTPException(403, "Archiving a product requires an approval request; use the approval queue.")
    stamp = now()
    store.update("products", product_id, {
        "status": target,
        "published_at": stamp if target == "EVALUATING" and current == "PUBLISHED" else row.get("published_at"),
        "evaluation_started_at": stamp if target == "EVALUATING" else row.get("evaluation_started_at"),
        "updated_at": stamp,
    })
    audit("owner", "product.lifecycle_changed", {
        "product_id": product_id, "from": current, "to": target, "reason": body.reason,
    })
    return {"product_id": product_id, "from": current, "status": target}


@app.post("/api/products/{product_id}/request-archive")
def request_product_archive(product_id: int, body: ProductLifecycleIn):
    row = store.get("products", product_id)
    if not row:
        raise HTTPException(404, "Product not found")
    if row["status"] not in {"EVALUATING", "RETEST", "WINNER"}:
        raise HTTPException(409, "Only evaluated products can be considered for archiving.")
    approval = store.insert("approvals", {
        "action_type": "product.archive", "payload": json.dumps({"product_id": product_id}),
        "reason": body.reason or "Owner review requested for product archive.",
        "status": "PENDING", "created_at": now(),
    })
    audit("assistant", "product.archive_requested", {
        "product_id": product_id, "approval_id": approval["id"],
    })
    return {"approval_id": approval["id"], "status": "PENDING",
            "message": "Archive request created; product remains unchanged."}


@app.get("/api/orders")
def list_orders():
    return store.list("orders")


@app.post("/api/orders")
def create_order(body: OrderIn):
    try:
        row = store.insert("orders", {
            "external_id": body.external_id, "product_name": body.product_name.strip(),
            "status": body.status.upper(), "revenue": body.revenue, "cost": body.cost,
            "created_at": now(),
        })
    except Exception as exc:
        if body.external_id:
            raise HTTPException(409, "An order with this external ID already exists.") from exc
        raise
    audit("owner", "order.created", {"order_id": row["id"], "product_name": body.product_name})
    return {"id": row["id"], "message": "Order recorded."}


@app.patch("/api/orders/{order_id}")
def update_order(order_id: int, body: OrderUpdateIn):
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(400, "Provide at least one order field to update.")
    if changes.get("status") is not None:
        changes["status"] = changes["status"].strip().upper()
        if not changes["status"]:
            raise HTTPException(400, "Order status cannot be empty.")
    if not store.get("orders", order_id):
        raise HTTPException(404, "Order not found")
    store.update("orders", order_id, changes)
    audit("owner", "order.updated", {"order_id": order_id, "fields": list(changes)})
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
    return {
        "currency": "INR", "selling_price": selling_price, "estimated_fees": round(fees, 2),
        "estimated_profit": round(profit, 2),
        "profit_margin_percent": round(margin, 2) if margin is not None else None,
        "note": "Estimate only. Replace assumptions with verified supplier, shipping, marketplace and payment fees.",
    }


@app.get("/api/approvals")
def list_approvals():
    return store.list("approvals")


@app.post("/api/approvals")
def create_approval(body: ApprovalCreateIn):
    row = store.insert("approvals", {
        "action_type": body.action_type, "payload": json.dumps(body.payload),
        "reason": body.reason, "status": "PENDING", "created_at": now(),
    })
    audit("assistant", "approval.created", {"approval_id": row["id"], "action_type": body.action_type})
    return {"id": row["id"], "status": "PENDING"}


@app.post("/api/approvals/{approval_id}/decision")
def decide_approval(approval_id: int, body: ApprovalIn):
    row = store.get("approvals", approval_id)
    if not row:
        raise HTTPException(404, "Approval not found")
    if row["status"] != "PENDING":
        raise HTTPException(409, "This approval has already been decided")
    store.update("approvals", approval_id, {"status": body.decision, "decided_at": now()})
    audit("owner", "approval." + body.decision.lower(), {
        "approval_id": approval_id, "action_type": row["action_type"],
    })
    return {"status": body.decision, "executed": False,
            "message": "Decision recorded. No external action was executed."}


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


@app.get("/api/chat/history")
def chat_history():
    rows = store.list("audit_log", limit=100, filters={"action": "eq.chat.turn"})
    history = []
    for row in reversed(rows):
        try:
            details = json.loads(row.get("details") or "{}")
        except (TypeError, ValueError):
            continue
        if details.get("user_message"):
            history.append({"role": "user", "content": details["user_message"], "created_at": row["created_at"]})
        if details.get("assistant_message"):
            history.append({"role": "assistant", "content": details["assistant_message"],
                            "mode": details.get("mode"), "created_at": row["created_at"]})
    return history[-100:]


@app.delete("/api/chat/history")
def clear_chat_history():
    # Chat turns are immutable audit records. This endpoint intentionally does not
    # delete audit history; the UI can start a fresh view without erasing audit data.
    return {"cleared": False, "message": "Chat history is retained in the audit log for traceability."}


@app.post("/api/chat")
async def chat(body: ChatIn):
    question = body.message.strip()
    statuses = store.grouped_count("products", "status")
    summary = {
        "products": store.count("products"), "orders": store.count("orders"),
        "revenue": store.total("orders", "revenue"),
        "pending_approvals": store.count("approvals", {"status": "eq.PENDING"}),
        "product_statuses": statuses,
    }
    model_answer = await ask_configured_model(
        "User question: " + question +
        "\nCurrent database summary (not external market research): " + json.dumps(summary)
    )
    answer = model_answer or (
        "POD Business AI is running in safe advisor mode.\n\n"
        f"Current records: {summary['products']} products, {summary['orders']} orders, "
        f"revenue ₹{summary['revenue']:.2f}, and {summary['pending_approvals']} pending approvals.\n"
        f"Product pipeline: {json.dumps(summary['product_statuses'])}.\n\n"
        "Add verified product and order data. No market, sales or competitor facts are invented."
    )
    mode = "connected_model" if model_answer else "safe_advisor"
    store.audit("owner", "chat.turn", {
        "user_message": question, "assistant_message": answer, "mode": mode,
    }, now())
    return {"answer": answer, "mode": mode, "business_context": summary}


@app.get("/api/audit")
def get_audit():
    return store.list("audit_log", limit=100)


async def ask_agent_model(department: str, task: str, business_context: str) -> str | None:
    from backend.manager import build_specialist_system_prompt
    system = build_specialist_system_prompt(department)
    routine = {"design", "seo", "marketing", "support", "product"}
    result = await generate_model(
        [{"role": "system", "content": system},
         {"role": "user", "content": "OWNER TASK:\\n" + task + "\\n\\nBUSINESS CONTEXT:\\n" + business_context}],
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
    snapshot = {
        "product_count": store.count("products"),
        "product_pipeline": store.grouped_count("products", "status"),
        "recent_products": store.list(
            "products", limit=12,
            columns="id,name,niche,status,selling_price,unit_cost,views,clicks,sales,views_available,clicks_available,sales_available",
        ),
        "order_count": store.count("orders"),
        "recorded_revenue": store.total("orders", "revenue"),
        "pending_approvals": store.count("approvals", {"status": "eq.PENDING"}),
    }
    context = build_agent_context(snapshot)
    output = await ask_agent_model(department, body.task, context)
    mode = "connected_model" if output else "template_mode"
    if output is None:
        output = (
            "## " + department.title() + " task brief\n\n"
            "**Task:** " + body.task + "\n\n"
            "**Available business context:** " + json.dumps(snapshot, ensure_ascii=False) + "\n\n"
            "**Next step:** Configure NVIDIA_API_KEY and model settings to generate a full specialist draft. "
            "No external research or business action was performed."
        )
    row = store.insert("agent_runs", {
        "department": department, "task": body.task, "output": output,
        "mode": mode, "status": "DRAFT", "created_at": now(),
    })
    audit("assistant", "agent.task_created", {
        "run_id": row["id"], "department": department, "mode": mode,
    })
    return {
        "id": row["id"], "department": department, "task": body.task,
        "output": output, "mode": mode, "status": "DRAFT",
        "message": "Draft created. Review it before using it in your business.",
    }


@app.get("/api/agent/history")
def agent_history():
    return store.list("agent_runs", limit=50)
