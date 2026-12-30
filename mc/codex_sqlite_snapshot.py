"""Read a Codex database without letting SQLite touch the original store."""
from __future__ import annotations

import shutil
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Iterator


@contextmanager
def open_snapshot(path: Path) -> Iterator[sqlite3.Connection]:
    with TemporaryDirectory(prefix='clayrune-codex-') as temp:
        copy = Path(temp) / 'state.sqlite'
        shutil.copyfile(path, copy)
        wal = path.with_name(path.name + '-wal')
        if wal.exists():
            shutil.copyfile(wal, copy.with_name(copy.name + '-wal'))
        with closing(sqlite3.connect(copy)) as db:
            yield db
