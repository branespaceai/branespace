"""Worker-owned transport reuse; every grant observation gets a fresh snapshot."""

from contextlib import contextmanager
from threading import get_ident

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from .operations import query_grant_revision, query_storage


class RelevanceQueryStorageReads:
    """Retain no authorization result or open transaction between checks.

    The invocation worker owns this scope, independently of its caller's wait.
    Preparation and later recovery observations still use independent sessions.
    A failed observation poisons this scope instead of reopening or retrying it.
    """

    def __init__(self, open_storage):
        self._open_storage = open_storage
        self._storage = None
        self._thread = None
        self._used = False
        self._failed = False

    @contextmanager
    def scope(self):
        if self._used:
            raise CoreStorageUnavailable("Query read scope was already used.")
        self._used = True
        self._thread = get_ident()
        try:
            with self._open_storage() as storage:
                self._storage = storage
                yield
        finally:
            self._storage = None
            self._thread = None

    @contextmanager
    def snapshot(self):
        if self._thread is None:
            with self._open_storage() as storage, storage.snapshot():
                yield storage
            return
        if self._thread != get_ident() or self._storage is None or self._failed:
            raise CoreStorageUnavailable("Query read scope is unavailable.")
        try:
            with self._storage.snapshot():
                yield self._storage
        except BaseException:
            self._failed = True
            raise


class RelevanceQueryGrantReads(RelevanceQueryStorageReads):
    def __init__(self, owner):
        super().__init__(lambda: query_storage(owner, readonly=True))
        self._owner = owner

    def revision(self, grant):
        with self.snapshot() as storage:
            return query_grant_revision(self._owner, grant, storage=storage)
