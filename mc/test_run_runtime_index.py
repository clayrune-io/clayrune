"""Run membership for Floor and background job queries in the server process.

Canonical telemetry remains on disk. Bootstrap and writers observe each run
under its existing run lock. The index locks protect membership only and are
never held for a disk read or write.
"""
from __future__ import annotations

import threading
from collections.abc import Callable, Collection, Iterable, Mapping
from pathlib import Path
from typing import Any

PARENT_RUNNER = 'launcher'


class RuntimeRunIndex:
    def __init__(self) -> None:
        self._bootstrap = threading.Lock()
        self._loaded = False
        self._lock = threading.Lock()
        self._active: set[str] = set()
        self._unreadable: set[str] = set()
        self._links: dict[str, tuple[str | None, str | None]] = {}
        self._children: dict[str, set[str]] = {}
        self._jobs: dict[str, set[str]] = {}

    def load(self, scan: Callable[[], None]) -> None:
        with self._bootstrap:
            if not self._loaded:
                scan()
                self._loaded = True

    def _unlink(self, run_id: str) -> None:
        parent, job = self._links.pop(run_id, (None, None))
        for key, groups in ((parent, self._children), (job, self._jobs)):
            if key is not None:
                group = groups[key]
                group.remove(run_id)
                if not group:
                    del groups[key]

    def observe(self, snapshot: Mapping[str, Any], *, active: bool) -> None:
        run_id = snapshot['run_id']
        parent = snapshot.get('parent_run_id')
        job = snapshot.get('job_id') if not parent and snapshot['runner'] == PARENT_RUNNER else None
        with self._lock:
            self._unreadable.discard(run_id)
            if active:
                self._active.add(run_id)
            else:
                self._active.discard(run_id)
            if self._links.get(run_id, (None, None)) != (parent, job):
                self._unlink(run_id)
                if parent is not None:
                    self._children.setdefault(parent, set()).add(run_id)
                if job is not None:
                    self._jobs.setdefault(job, set()).add(run_id)
                if parent is not None or job is not None:
                    self._links[run_id] = (parent, job)

    def discard(self, run_id: str) -> None:
        with self._lock:
            self._active.discard(run_id)
            self._unreadable.discard(run_id)
            self._unlink(run_id)

    def retry(self, run_id: str) -> None:
        with self._lock:
            self._unreadable.add(run_id)

    def unreadable_ids(self) -> set[str]:
        with self._lock:
            return set(self._unreadable)

    def active_ids(self) -> set[str]:
        with self._lock:
            return self._active | self._unreadable

    def flow_ids(self, roots: Iterable[Mapping[str, Any]]) -> set[str]:
        """The active launcher roots, all parts of their jobs, and their children."""
        parents: set[str] = set()
        with self._lock:
            for root in roots:
                if root.get('parent_run_id') is None and root['runner'] == PARENT_RUNNER:
                    parents.add(root['run_id'])
                    parents.update(self._jobs.get(root.get('job_id') or '', ()))
            return parents.union(*(self._children[p] for p in parents if p in self._children))

    def covered_jobs(self, job_ids: Collection[str]) -> set[str]:
        with self._lock:
            return {job_id for job_id in job_ids if job_id in self._jobs}


class RuntimeRunIndexes:
    def __init__(self) -> None:
        self._projects: dict[Path, RuntimeRunIndex] = {}
        self._lock = threading.Lock()

    def for_folder(self, folder: Path) -> RuntimeRunIndex:
        with self._lock:
            index = self._projects.get(folder)
            if index is None:
                index = self._projects[folder] = RuntimeRunIndex()
            return index
