"""Pin the pytest data-root wiring for the stores polled by the Floor.

Other files' fixtures legitimately rewire these module globals to their own
tmp_path (and some do not restore them), so an exact-path check here depends
on test order. What must hold in every order: the server derives its stores
from the isolated suite root, and no store global points into the live
checkout's data directory.
"""
from pathlib import Path


def _under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root)
        return True
    except ValueError:
        return False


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
    assert (Path(server._DATA_ROOT) / "data").resolve() == suite_data

    store_paths = [delegation_waiting._db_path, floor_routes.LABELS_PATH]
    if test_run_routes._data_root is not None:
        store_paths.append(test_run_routes._storage().root)
    for path in store_paths:
        if path is None:
            continue
        for live in live_data:
            assert not _under(Path(path), live), f"{path} is under live {live}"
