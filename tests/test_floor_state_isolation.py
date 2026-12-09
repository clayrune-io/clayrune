"""Pin the pytest data-root wiring for the stores polled by the Floor."""
from pathlib import Path


def test_floor_stores_resolve_to_the_isolated_data_root(monkeypatch):
    import server
    from mc import delegation_waiting
    from mc.blueprints import floor_routes, test_run_routes

    # Keep the test-run store created by this check out of later tests.
    monkeypatch.setattr(test_run_routes, "_store", None)
    suite_data = Path(server.DATA_DIR).resolve().parent
    repo_data = Path(__file__).resolve().parents[1] / "data"
    # In an agent worktree the projects junction points at the live checkout.
    live_data = {repo_data.resolve(), (repo_data / "projects").resolve().parent}
    assert suite_data not in live_data

    for path, filename in (
        (delegation_waiting._db_path, "delegation_delivery.sqlite3"),
        (floor_routes.LABELS_PATH, "agent_labels.json"),
        (test_run_routes._storage().root, "test_runs"),
    ):
        expected = suite_data / filename
        assert path is not None and path.resolve() == expected
