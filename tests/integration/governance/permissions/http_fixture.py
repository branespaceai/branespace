from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore


class PermissionHttpTestCase(unittest.TestCase):
    def new_root(self) -> Path:
        return Path(self.enterContext(tempfile.TemporaryDirectory()))

    def client(self, app: FastAPI, *, raise_server_exceptions: bool = True) -> TestClient:
        # Cleanup runs in reverse order. Stop mounted storage after closing the
        # client, without starting background services in these route tests.
        lifespan = app.state.services.lifespan_startup_service
        if lifespan is not None:
            self.addCleanup(lambda: asyncio.run(lifespan.stop()))
        return self.enterContext(
            closing(TestClient(app, raise_server_exceptions=raise_server_exceptions))
        )


def event_ids(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.id for event in SQLiteEventStore(connection).list_events())
