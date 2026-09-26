"""Deterministic rollback-journal contention without changing fixture data."""

import sqlite3
import threading
import time
from contextlib import closing, contextmanager, nullcontext

from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot


@contextmanager
def held_read_snapshot(home):
    with (
        closing(connect_readonly_database(database_path(home))) as database,
        sqlite_read_snapshot(database),
    ):
        database.execute("SELECT count(*) FROM events").fetchone()
        yield database


@contextmanager
def pending_commit(home, *, held_database=None):
    """A writer awaits this reader; a supplied reader must close before exit."""
    started = threading.Event()
    failures = []

    def commit():
        try:
            with closing(connect_existing_database(database_path(home))) as writer:
                writer.execute("BEGIN IMMEDIATE")
                writer.execute("SELECT count(*) FROM events").fetchone()
                started.set()
                writer.execute("COMMIT")
        except BaseException as exc:
            failures.append(exc)
            started.set()

    worker = threading.Thread(target=commit, daemon=True)
    try:
        with (
            held_read_snapshot(home) if held_database is None else nullcontext(held_database)
        ) as database:
            worker.start()
            if not started.wait(1):
                raise AssertionError("fixture writer did not start")
            with closing(connect_readonly_database(database_path(home))) as probe:
                probe.execute("PRAGMA busy_timeout = 0")
                deadline = time.monotonic() + 1
                while True:
                    try:
                        probe.execute("SELECT count(*) FROM events").fetchone()
                    except sqlite3.OperationalError as exc:
                        if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                            raise
                        break
                    if failures or time.monotonic() >= deadline:
                        raise AssertionError("fixture writer did not reach pending commit")
                    time.sleep(0.001)
            yield database
    finally:
        worker.join(2)
        if worker.is_alive():
            raise AssertionError("fixture writer did not finish after the reader closed")
        if failures:
            raise AssertionError("fixture writer failed") from failures[0]
