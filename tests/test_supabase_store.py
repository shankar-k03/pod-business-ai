import httpx
import pytest

from backend.supabase_store import (
    SupabaseConfigurationError,
    SupabaseRequestError,
    SupabaseRestStore,
)


class FakeResponse:
    def __init__(self, status_code=200, data=None):
        self.status_code = status_code
        self._data = data
        self.content = b"" if data is None else b"json"

    def json(self):
        return self._data


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.responses.pop(0)

    def close(self):
        pass


def test_requires_supabase_url_and_secret_key(monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SECRET_KEY", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    with pytest.raises(SupabaseConfigurationError):
        SupabaseRestStore()


def test_insert_uses_server_key_and_returns_row():
    fake = FakeClient([FakeResponse(data=[{"id": 7, "name": "Test Tee"}])])
    store = SupabaseRestStore("https://example.supabase.co", "sb_secret_test", client=fake)
    row = store.insert("products", {"name": "Test Tee"})
    assert row["id"] == 7
    method, url, options = fake.calls[0]
    assert method == "POST"
    assert url.endswith("/rest/v1/products")
    assert options["headers"]["apikey"] == "sb_secret_test"
    assert options["headers"]["Authorization"] == "Bearer sb_secret_test"
    assert options["headers"]["Prefer"] == "return=representation"
    assert "sb_secret_test" not in str(row)


def test_list_applies_filters_order_and_limit():
    fake = FakeClient([FakeResponse(data=[{"id": 4}])])
    store = SupabaseRestStore("https://example.supabase.co", "secret", client=fake)
    assert store.list("orders", filters={"status": "eq.NEW"}, order="id.desc", limit=10) == [{"id": 4}]
    params = fake.calls[0][2]["params"]
    assert params == {"select": "*", "status": "eq.NEW", "order": "id.desc", "limit": "10"}


def test_update_and_delete_are_filtered_by_id():
    fake = FakeClient([
        FakeResponse(data=[{"id": 2, "status": "SHIPPED"}]),
        FakeResponse(data=[{"id": 2}]),
    ])
    store = SupabaseRestStore("https://example.supabase.co", "secret", client=fake)
    assert store.update("orders", 2, {"status": "SHIPPED"})["status"] == "SHIPPED"
    assert store.delete("orders", 2)["id"] == 2
    assert fake.calls[0][2]["params"] == {"id": "eq.2"}
    assert fake.calls[1][2]["params"] == {"id": "eq.2"}


def test_rejects_unknown_table_and_masks_http_failure():
    fake = FakeClient([FakeResponse(status_code=401, data={"message": "invalid key"})])
    store = SupabaseRestStore("https://example.supabase.co", "top-secret", client=fake)
    with pytest.raises(ValueError):
        store.list("users")
    with pytest.raises(SupabaseRequestError) as error:
        store.list("products")
    assert "top-secret" not in str(error.value)
    assert "HTTP 401" in str(error.value)


def test_new_secret_key_is_sent_only_as_apikey():
    fake = FakeClient([FakeResponse(data=[{"id": 1}])])
    store = SupabaseRestStore("https://example.supabase.co", "sb_secret_new_key", client=fake)
    store.list("products")
    headers = fake.calls[0][2]["headers"]
    assert headers["apikey"] == "sb_secret_new_key"
    assert "Authorization" not in headers


def test_legacy_service_role_key_keeps_bearer_header():
    fake = FakeClient([FakeResponse(data=[{"id": 1}])])
    legacy = "eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoic2VydmljZV9yb2xlIn0.signature"
    store = SupabaseRestStore("https://example.supabase.co", legacy, client=fake)
    store.list("products")
    headers = fake.calls[0][2]["headers"]
    assert headers["apikey"] == legacy
    assert headers["Authorization"] == "Bearer " + legacy
