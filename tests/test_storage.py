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
