from backend.storage import Repository


def test_sqlite_repository_crud_and_aggregates(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "repo.db"))
    import importlib
    import backend.database as database
    importlib.reload(database)
    database.init_db()
    repo = Repository()
    created = repo.insert("products", {
        "name": "Repository Tee", "niche": "Nature", "status": "IDEA",
        "created_at": "2026-12-05T00:00:00+00:00",
        "updated_at": "2026-12-05T00:00:00+00:00",
    })
    assert repo.get("products", created["id"])["name"] == "Repository Tee"
    assert repo.count("products") == 1
    assert repo.grouped_count("products", "status") == {"IDEA": 1}
    assert repo.update("products", created["id"], {"status": "RESEARCHED"})["status"] == "RESEARCHED"
    assert repo.delete("products", created["id"])["id"] == created["id"]
    assert repo.count("products") == 0


def test_repository_uses_supabase_transport_for_reads_and_writes():
    class Remote:
        def __init__(self):
            self.calls = []
        def list(self, table, **kwargs):
            self.calls.append(("list", table, kwargs))
            return [{"id": 9, "status": "IDEA"}]
        def insert(self, table, values):
            self.calls.append(("insert", table, values))
            return {"id": 9, **values}
        def count(self, table, filters=None):
            self.calls.append(("count", table, filters))
            return 1
    remote = Remote()
    repo = Repository(remote)
    assert repo.mode == "supabase"
    assert repo.list("products", limit=2)[0]["id"] == 9
    assert repo.insert("products", {"name": "Remote Tee"})["id"] == 9
    assert repo.count("products", {"status": "eq.IDEA"}) == 1
    assert [call[0] for call in remote.calls] == ["list", "insert", "count"]
