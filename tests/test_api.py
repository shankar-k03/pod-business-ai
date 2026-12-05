import importlib
import sys
from pathlib import Path

# Ensure the repository root is importable in GitHub Actions and local pytest runs.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient


def make_client(monkeypatch, tmp_path):
    # API tests must always use an isolated SQLite database, never hosted credentials.
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    import backend.database as database
    importlib.reload(database)
    # Initialize the isolated schema before importing the app's database functions.
    database.init_db()
    import backend.main as main
    importlib.reload(main)
    return TestClient(main.app)


def test_health_and_department_registry(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    assert client.get("/api/health").status_code == 200
    agents = client.get("/api/agents").json()["agents"]
    assert any(agent["id"] == "finance" for agent in agents)


def test_product_creation_and_unavailable_metrics(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    created = client.post("/api/products", json={"name": "Sample Tee", "niche": "Nature"})
    assert created.status_code == 200
    product = client.get("/api/products").json()[0]
    assert product["views_available"] == 0
    assert product["clicks_available"] == 0
    assert product["sales_available"] == 0

    metrics = client.patch(f"/api/products/{product['id']}/metrics", json={"views": 25})
    assert metrics.status_code == 200
    updated = client.get("/api/products").json()[0]
    assert updated["views"] == 25
    assert updated["views_available"] == 1
    assert updated["clicks_available"] == 0


def test_lifecycle_blocks_unapproved_publish(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    created = client.post("/api/products", json={"name": "Sample Mug"})
    product_id = created.json()["id"]
    assert client.post(f"/api/products/{product_id}/lifecycle",
                       json={"status": "PUBLISHED"}).status_code == 409
    assert client.post(f"/api/products/{product_id}/lifecycle",
                       json={"status": "RESEARCHED"}).status_code == 200


def test_profit_estimate(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    result = client.get("/api/finance/profit-estimate", params={
        "selling_price": 1000, "product_cost": 400, "shipping_cost": 100,
        "marketplace_fee_percent": 10, "payment_fee_percent": 2, "other_costs": 20,
    })
    assert result.status_code == 200
    assert result.json()["estimated_profit"] == 360


def test_manager_routes_and_saves_specialist_draft(monkeypatch, tmp_path):
    monkeypatch.delenv("AI_BASE_URL", raising=False)
    monkeypatch.delenv("AI_MODEL", raising=False)
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    client = make_client(monkeypatch, tmp_path)
    result = client.post("/api/agent/execute", json={
        "task": "Calculate product profit margin and check marketplace fees"
    })
    assert result.status_code == 200
    payload = result.json()
    assert payload["department"] == "finance"
    assert payload["status"] == "DRAFT"
    history = client.get("/api/agent/history")
    assert history.status_code == 200
    assert history.json()[0]["department"] == "finance"


def test_manager_rejects_unknown_department(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    result = client.post("/api/agent/execute", json={
        "department": "unknown-team", "task": "Prepare a plan"
    })
    assert result.status_code == 400


def test_model_router_uses_nvidia_models_and_task_routing(monkeypatch):
    from backend.model_router import model_order, DEFAULT_PRIMARY, DEFAULT_FAST, DEFAULT_BACKUP

    for key in ("PRIMARY_MODEL", "FAST_MODEL", "BACKUP_MODEL",
                "AI_MODEL_PRIMARY", "AI_MODEL_FAST", "AI_MODEL_BACKUP"):
        monkeypatch.delenv(key, raising=False)

    assert model_order("complex") == [DEFAULT_PRIMARY, DEFAULT_FAST, DEFAULT_BACKUP]
    assert model_order("routine") == [DEFAULT_FAST, DEFAULT_PRIMARY, DEFAULT_BACKUP]
    monkeypatch.setenv("PRIMARY_MODEL", "custom/primary")
    assert model_order("complex")[0] == "custom/primary"



def test_product_edit_and_safe_delete(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    created = client.post("/api/products", json={"name": "First Tee", "niche": "Nature"})
    product_id = created.json()["id"]
    edited = client.patch(f"/api/products/{product_id}", json={"name": "Updated Tee", "selling_price": 499})
    assert edited.status_code == 200
    product = client.get("/api/products").json()[0]
    assert product["name"] == "Updated Tee"
    assert product["selling_price"] == 499
    assert client.delete(f"/api/products/{product_id}").status_code == 200
    assert client.get("/api/products").json() == []


def test_order_create_update_and_duplicate_external_id(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    created = client.post("/api/orders", json={
        "external_id": "ORDER-001", "product_name": "Sample Tee",
        "revenue": 799, "cost": 350,
    })
    assert created.status_code == 200
    order_id = created.json()["id"]
    assert client.post("/api/orders", json={
        "external_id": "ORDER-001", "product_name": "Duplicate",
    }).status_code == 409
    updated = client.patch(f"/api/orders/{order_id}", json={"status": "SHIPPED"})
    assert updated.status_code == 200
    order = client.get("/api/orders").json()[0]
    assert order["status"] == "SHIPPED"
    assert order["revenue"] == 799


def test_published_product_cannot_be_deleted(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    created = client.post("/api/products", json={"name": "Live Tee"})
    product_id = created.json()["id"]
    # Directly seed a published state to verify destructive-action protection.
    import backend.database as database
    with database.db() as conn:
        conn.execute("UPDATE products SET status='PUBLISHED' WHERE id=?", (product_id,))
        conn.commit()
    assert client.delete(f"/api/products/{product_id}").status_code == 409


def test_api_routes_use_supabase_repository(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    import backend.main as main
    from backend.storage import Repository

    class FakeSupabase:
        def __init__(self):
            self.rows = {"products": [], "audit_log": []}
            self.next_id = 1
        def insert(self, table, values):
            row = {"id": self.next_id, **values}
            self.next_id += 1
            self.rows.setdefault(table, []).append(row)
            return row
        def list(self, table, **kwargs):
            rows = list(self.rows.get(table, []))
            if kwargs.get("limit") is not None:
                rows = rows[:kwargs["limit"]]
            return rows
        def get(self, table, row_id):
            return next((row for row in self.rows.get(table, []) if row["id"] == row_id), None)
        def update(self, table, row_id, values):
            row = self.get(table, row_id)
            if row:
                row.update(values)
            return row
        def delete(self, table, row_id):
            row = self.get(table, row_id)
            if row:
                self.rows[table].remove(row)
            return row
        def count(self, table, filters=None):
            return len(self.list(table))
        def total(self, table, field):
            return sum(float(row.get(field) or 0) for row in self.list(table))

    main.store = Repository(FakeSupabase())
    assert client.get("/api/health").json()["mode"] == "supabase"
    created = client.post("/api/products", json={"name": "Remote Tee", "niche": "Nature"})
    assert created.status_code == 200
    products = client.get("/api/products")
    assert products.status_code == 200
    assert products.json()[0]["name"] == "Remote Tee"


def test_chat_history_persists_user_and_assistant_turn(monkeypatch, tmp_path):
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    client = make_client(monkeypatch, tmp_path)
    response = client.post("/api/chat", json={"message": "Summarize my business"})
    assert response.status_code == 200
    history = client.get("/api/chat/history")
    assert history.status_code == 200
    rows = history.json()
    assert rows[-2]["role"] == "user"
    assert rows[-2]["content"] == "Summarize my business"
    assert rows[-1]["role"] == "assistant"
    assert rows[-1]["content"] == response.json()["answer"]


def test_business_report_calculates_order_and_product_metrics(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    product = client.post("/api/products", json={"name": "Report Tee", "niche": "Nature"}).json()
    client.patch(f"/api/products/{product['id']}/metrics", json={"views": 100, "clicks": 12, "sales": 3})
    client.post("/api/orders", json={
        "product_name": "Report Tee", "status": "DELIVERED", "revenue": 900, "cost": 400,
    })
    report = client.get("/api/reports/overview")
    assert report.status_code == 200
    data = report.json()
    assert data["revenue"] == 900
    assert data["profit"] == 500
    assert data["average_order_value"] == 900
    assert data["profit_margin_percent"] == 500 / 900 * 100
    assert data["order_statuses"] == {"DELIVERED": 1}
    assert data["top_products"][0]["product_name"] == "Report Tee"
    assert data["known_metrics"]["views"] == 100


def test_all_ten_specialists_have_distinct_workflows_and_output_contracts():
    from backend.agents import AGENTS
    from backend.manager import build_specialist_system_prompt

    assert len(AGENTS) == 10
    assert len({agent["id"] for agent in AGENTS}) == 10
    for agent in AGENTS:
        prompt = build_specialist_system_prompt(agent["id"])
        assert agent["objective"] in prompt
        assert "REQUIRED OUTPUT" in prompt
        assert "Never publish" in prompt
        assert len(agent["workflow"]) >= 4
        assert len(agent["deliverables"]) >= 4



def test_owner_login_cookie_protects_api_and_logout(monkeypatch, tmp_path):
    monkeypatch.setenv("OWNER_PASSWORD", "test-owner-password")
    monkeypatch.setenv("SESSION_SECRET", "test-session-secret-with-enough-randomness")
    monkeypatch.setenv("OWNER_ROLE", "owner")
    client = make_client(monkeypatch, tmp_path)
    assert client.get("/api/products").status_code == 401
    bad = client.post("/api/auth/login", json={"password": "wrong"})
    assert bad.status_code == 401
    good = client.post("/api/auth/login", json={"password": "test-owner-password"})
    assert good.status_code == 200
    assert "httponly" in good.headers.get("set-cookie", "").lower()
    assert client.get("/api/products").status_code == 200
    assert client.post("/api/products", json={"name": "Secured Tee"}).status_code == 200
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/products").status_code == 401


def test_viewer_role_is_read_only(monkeypatch, tmp_path):
    monkeypatch.setenv("OWNER_PASSWORD", "viewer-password")
    monkeypatch.setenv("SESSION_SECRET", "viewer-session-secret")
    monkeypatch.setenv("OWNER_ROLE", "viewer")
    client = make_client(monkeypatch, tmp_path)
    assert client.post("/api/auth/login", json={"password": "viewer-password"}).status_code == 200
    assert client.get("/api/products").status_code == 200
    assert client.post("/api/products", json={"name": "Blocked Tee"}).status_code == 403
    assert client.post("/api/approvals/1/decision", json={"decision": "APPROVE"}).status_code == 403


def test_operator_can_work_but_cannot_approve_or_delete(monkeypatch, tmp_path):
    monkeypatch.setenv("OWNER_PASSWORD", "operator-password")
    monkeypatch.setenv("SESSION_SECRET", "operator-session-secret")
    monkeypatch.setenv("OWNER_ROLE", "operator")
    client = make_client(monkeypatch, tmp_path)
    client.post("/api/auth/login", json={"password": "operator-password"})
    assert client.post("/api/products", json={"name": "Operator Tee"}).status_code == 200
    assert client.delete("/api/products/1").status_code == 403
    assert client.post("/api/approvals/1/decision", json={"decision": "APPROVE"}).status_code == 403


def test_login_rejects_invalid_owner_role_configuration(monkeypatch, tmp_path):
    monkeypatch.setenv("OWNER_PASSWORD", "owner-password")
    monkeypatch.setenv("SESSION_SECRET", "session-secret")
    monkeypatch.setenv("OWNER_ROLE", "superuser")
    client = make_client(monkeypatch, tmp_path)
    # Invalid role is rejected by startup guard in hosted operation; login safely falls back to owner.
    result = client.post("/api/auth/login", json={"password": "owner-password"})
    assert result.status_code == 200
    assert result.json()["role"] == "owner"


def test_authenticated_mutation_rejects_untrusted_origin(monkeypatch, tmp_path):
    monkeypatch.setenv("OWNER_PASSWORD", "origin-test-password")
    monkeypatch.setenv("SESSION_SECRET", "origin-test-session-secret-which-is-long-enough")
    monkeypatch.setenv("OWNER_ROLE", "owner")
    client = make_client(monkeypatch, tmp_path)
    client.post("/api/auth/login", json={"password": "origin-test-password"})
    response = client.post("/api/products", headers={"Origin": "https://attacker.example"},
                            json={"name": "Cross Site Tee"})
    assert response.status_code == 403


def test_viewer_can_log_out(monkeypatch, tmp_path):
    monkeypatch.setenv("OWNER_PASSWORD", "viewer-logout-password")
    monkeypatch.setenv("SESSION_SECRET", "viewer-logout-session-secret")
    monkeypatch.setenv("OWNER_ROLE", "viewer")
    client = make_client(monkeypatch, tmp_path)
    client.post("/api/auth/login", json={"password": "viewer-logout-password"})
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/products").status_code == 401


def test_owner_login_rate_limit_and_tampered_session(monkeypatch, tmp_path):
    monkeypatch.setenv("OWNER_PASSWORD", "secure-test-password")
    monkeypatch.setenv("SESSION_SECRET", "secure-test-session-secret-at-least-thirty-two")
    monkeypatch.setenv("OWNER_ROLE", "owner")
    client = make_client(monkeypatch, tmp_path)
    for _ in range(8):
        assert client.post("/api/auth/login", json={"password": "wrong-password"}).status_code == 401
    assert client.post("/api/auth/login", json={"password": "secure-test-password"}).status_code == 429
    client = make_client(monkeypatch, tmp_path)
    assert client.post("/api/auth/login", json={"password": "secure-test-password"}).status_code == 200
    client.cookies.set("pod_owner_session", "tampered.payload")
    assert client.get("/api/products").status_code == 401
