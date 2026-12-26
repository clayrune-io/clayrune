"""The guard and the reload put-back, run through the real conftest (MC-1299).

Each case runs a child pytest over throwaway files with `tests/conftest.py`
loaded as a plugin, so what is proved is the wiring that protects the suite,
not only the two modules.
"""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

_TESTS = Path(__file__).resolve().parent


def _run(tmp_path, **files):
    for name, body in files.items():
        (tmp_path / f"{name}.py").write_text(textwrap.dedent(body), encoding="utf-8")
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    env = dict(os.environ)
    env.pop("MC_DATA_DIR", None)  # the child makes its own throwaway root
    env.pop("MC_STATE_GUARD_REPORT", None)
    env["PYTHONPATH"] = os.pathsep.join([str(_TESTS), str(_TESTS.parent)])
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "conftest", "-p", "no:cacheprovider",
         "-q", "-rfE", "--rootdir", str(tmp_path), "-c", str(tmp_path / "pytest.ini"),
         *[str(tmp_path / f"{name}.py") for name in files]],
        cwd=str(tmp_path), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace")
    return done.returncode, done.stdout + done.stderr


def test_a_leak_fails_naming_the_file_and_each_name_then_is_put_back(tmp_path):
    code, out = _run(
        tmp_path,
        test_a_leaks="""
            import os
            from mc import core, state

            def test_one():
                state.CONFIG['mc1299_probe'] = 1
                os.environ['MC1299_PROBE'] = 'secret-value'
                core._LOG_LEVELS = {}
                core.mc1299_added = True
                state.agent_sessions['mc1299'] = {}

            def test_two():
                pass
        """,
        test_b_later="""
            import os
            from mc import core, state

            def test_it_sees_nothing():
                assert 'mc1299_probe' not in state.CONFIG
                assert 'MC1299_PROBE' not in os.environ
                assert core._LOG_LEVELS
                assert not hasattr(core, 'mc1299_added')
                assert 'mc1299' not in state.agent_sessions
        """)
    assert code == 1, out
    assert "test_a_leaks.py left shared state changed" in out, out
    for name in ("state.CONFIG['mc1299_probe']", "env[MC1299_PROBE] added",
                 "mc.core._LOG_LEVELS rebound", "mc.core.mc1299_added added",
                 "mc.state.agent_sessions gained ['mc1299']"):
        assert name in out, out
    assert "secret-value" not in out, "environment values must not be printed"
    assert "3 passed, 1 error" in out, out


def test_monkeypatched_values_are_not_reported(tmp_path):
    code, out = _run(tmp_path, test_clean="""
        from mc import core, state

        def test_one(monkeypatch):
            monkeypatch.setitem(state.CONFIG, 'mc1299_probe', 1)
            monkeypatch.setenv('MC1299_PROBE', 'x')
            monkeypatch.setattr(core, '_LOG_LEVELS', {})
    """)
    assert code == 0, out


def test_a_server_reload_is_put_back_with_the_same_objects(tmp_path):
    code, out = _run(
        tmp_path,
        test_a_reloads="""
            import importlib
            import server

            def test_reload_under_a_temp_dir(tmp_data_dir):
                before = server.CONFIG
                importlib.reload(server)
                assert server.CONFIG is not before
                assert server.DATA_DIR.is_relative_to(tmp_data_dir)
        """,
        test_b_reimports="""
            import sys

            def test_pop_and_import_again(tmp_path, monkeypatch):
                monkeypatch.setenv('MC_DATA_DIR', str(tmp_path))
                first = sys.modules.pop('server')
                import server
                assert server is not first
        """,
        test_c_later="""
            from pathlib import Path
            import os
            import server
            from server import CONFIG, load_project
            from mc import state
            from mc.blueprints import project_routes

            def test_everything_is_the_session_root_again():
                root = Path(os.environ['MC_DATA_DIR'])
                assert server.DATA_DIR == root / 'data' / 'projects'
                assert project_routes.DATA_DIR == server.DATA_DIR
                assert state.CONFIG is CONFIG and server.CONFIG is CONFIG
                assert server.load_project is load_project
        """)
    assert code == 0, out
    assert "3 passed" in out, out


def test_what_a_seam_and_a_cache_changed_is_put_back_at_the_end_of_the_file(tmp_path):
    code, out = _run(
        tmp_path,
        test_a_wires="""
            import server
            from mc import secrets_store
            from mc.blueprints import desk_routes
            import mc.desk

            fake = lambda: []

            def test_wire_to_fakes(tmp_path):
                desk_routes.wire(load_projects_fn=fake, store_path=tmp_path / 'desk.json')
                secrets_store._forms_cache = (['x'], [])

            def test_the_wiring_still_holds_inside_the_file():
                assert desk_routes.load_projects is fake
        """,
        test_b_later="""
            import server
            from mc import secrets_store
            from mc.blueprints import desk_routes
            import mc.desk

            def test_the_real_wiring_is_back():
                assert desk_routes.load_projects is server.load_projects
                assert mc.desk.STORE_PATH == server.DATA_DIR.parent / 'desk.json'
                assert secrets_store._forms_cache != (['x'], [])
        """)
    assert code == 0, out
    assert "3 passed" in out, out


def test_reloading_another_module_is_put_back_with_the_same_objects(tmp_path):
    code, out = _run(
        tmp_path,
        test_a_reloads="""
            import importlib
            from mc import github_sync

            def test_reload():
                before = github_sync.sync_project
                importlib.reload(github_sync)
                assert github_sync.sync_project is not before
                github_sync.mc1299_added = 1
        """,
        test_b_later="""
            from mc import github_sync
            from mc.github_sync import sync_project

            def test_same_objects():
                assert github_sync.sync_project is sync_project
                assert not hasattr(github_sync, 'mc1299_added')
        """)
    assert code == 0, out


def test_a_module_another_thread_is_still_importing_is_not_a_leak(tmp_path):
    slow = tmp_path / "extra" / "mc1299_slow.py"
    slow.parent.mkdir()
    slow.write_text("import sys\nsys.mc1299_started.set()\n"
                    "assert sys.mc1299_go.wait(20)\nlate = object()\n", encoding="utf-8")
    code, out = _run(
        tmp_path,
        test_a_half_loaded=f"""
            import importlib, sys, threading
            import mc

            mc.__path__.append({str(slow.parent)!r})
            sys.mc1299_started, sys.mc1299_go = threading.Event(), threading.Event()
            loader = threading.Thread(target=importlib.import_module, args=('mc.mc1299_slow',))
            loader.start()
            assert sys.mc1299_started.wait(20)

            def test_the_import_finishes_during_the_file():
                sys.mc1299_go.set()
                loader.join(20)
                assert sys.modules['mc.mc1299_slow'].late
        """,
        test_b_later="""
            import sys

            def test_the_module_is_whole():
                assert sys.modules['mc.mc1299_slow'].late
        """)
    assert code == 0, out
    assert "2 passed" in out, out
