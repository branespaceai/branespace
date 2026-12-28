from __future__ import annotations

import sqlite3
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Event
from typing import Any
from unittest.mock import patch

from branespace.app.services.memory.provider_databases.corpus_controller import (
    SelectedMemoryCorpusController,
)
from branespace.app.services.memory.provider_databases.pin_reads import (
    MemoryActiveGenerationPinDatabaseReadUnavailable,
    _read_prepared_memory_active_generation_pin_database,
)
from branespace.app.services.memory.provider_databases.queries import (
    MemoryProviderDatabaseFacetUnavailable,
    _prepare_memory_revectorization_active_generation_pin_database,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MemoryRevectorizationProviderContextPinReadPurpose,
    MemoryRevectorizationStartPinReadPurpose,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
)
from tests.support.memory.providers.provider_database import (
    FixtureProvider,
    MemoryDatabaseFacetFixture,
)

_MEMORY_SCOPE_DIGEST = "sha256:" + ("c" * 64)
_OPERATION_NONCE = "30d195ae-dd59-4a6a-a3ae-a35bd1699617"


class MemoryRevectorizationActiveGenerationPinDatabaseCustodyTests(unittest.TestCase):
    def test_pending_writer_can_commit_while_the_pin_uses_its_admitted_reader(self) -> None:
        with (
            _revectorization_route("writer") as (fixture, mounted, provider),
            ThreadPoolExecutor(max_workers=1) as worker,
        ):
            prepared = _prepare_revectorization_pin(
                fixture, mounted, provider, purpose=MemoryRevectorizationStartPinReadPurpose()
            )
            path = database_path(fixture.app_home)
            committing = Event()

            def write():
                with closing(sqlite3.connect(path, isolation_level=None, timeout=2)) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    version = connection.execute("PRAGMA user_version").fetchone()[0]
                    connection.execute(f"PRAGMA user_version = {version}")
                    committing.set()
                    connection.execute("COMMIT")

            check = SelectedMemoryCorpusController._check_authority
            writers = []

            def contend(controller, **kwargs):
                if kwargs.get("session") is not None:
                    writers.append(worker.submit(write))
                    self.assertTrue(committing.wait(2))
                    # A pending writer refuses fresh readers. The existing snapshot can finish.
                    with closing(sqlite3.connect(path, timeout=0)) as probe:
                        deadline = time.monotonic() + 1
                        while time.monotonic() < deadline:
                            try:
                                probe.execute("SELECT count(*) FROM sqlite_schema").fetchone()
                            except sqlite3.OperationalError as error:
                                self.assertEqual(error.sqlite_errorcode, sqlite3.SQLITE_BUSY)
                                break
                            time.sleep(0.005)
                        else:
                            self.fail("writer never excluded new readers")
                return check(controller, **kwargs)

            calls = []

            def read(database):
                calls.append(database.snapshot().generation)
                return "read completed"

            with patch.object(SelectedMemoryCorpusController, "_check_authority", new=contend):
                result = _read_pin(prepared, work=read, revalidate=lambda: None)
            self.assertEqual(len(writers), 1)
            writers[0].result(timeout=3)
            self.assertEqual(calls, [None])
            self.assertEqual(result, "read completed")

    def test_revoked_caller_cannot_release_the_result(self) -> None:
        with _revectorization_route("release") as (fixture, mounted, provider):
            prepared = _prepare_revectorization_pin(
                fixture, mounted, provider, purpose=MemoryRevectorizationStartPinReadPurpose()
            )
            calls = []

            def work(database):
                calls.append(database.snapshot().generation)
                return "private result"

            def revalidate():
                if calls:
                    raise RuntimeError("runtime authority revoked")

            with self.assertRaises(MemoryActiveGenerationPinDatabaseReadUnavailable):
                _read_pin(prepared, work=work, revalidate=revalidate)
            self.assertEqual(calls, [None])

    def test_revectorization_preparation_is_capability_closed(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            MemoryDatabaseFacetFixture(Path(tmpdir)) as fixture,
        ):
            observe_provider = fixture.add_provider("wrong_capability")
            mounted = fixture.mount()

            with self.assertRaises(MemoryProviderDatabaseFacetUnavailable):
                _prepare_revectorization_pin(
                    fixture,
                    mounted,
                    observe_provider,
                    purpose=MemoryRevectorizationStartPinReadPurpose(),
                )


@contextmanager
def _revectorization_route(suffix: str):
    with (
        tempfile.TemporaryDirectory() as tmpdir,
        MemoryDatabaseFacetFixture(Path(tmpdir)) as fixture,
    ):
        provider = fixture.install_provider(
            FixtureProvider(
                plugin_id=f"ai.branespace.fixture.memory_revectorization_{suffix}",
                provider_id=f"fixture.memory_revectorization_{suffix}.revectorize",
                plugin_dir=fixture.plugin_root / f"memory-revectorization-{suffix}",
                marker_path=fixture.root / f"handler-revectorization-{suffix}-called",
            ),
            capability_name=MEMORY_REVECTORIZE_CAPABILITY_NAME,
            contract={
                "steward_plugin_id": MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
                "contract_id": MEMORY_REVECTORIZE_CONTRACT_ID,
                "contract_digest": MEMORY_REVECTORIZE_CONTRACT_DIGEST,
            },
            handler_error="database custody must not invoke the provider handler",
        )
        yield fixture, fixture.mount(), provider


def _read_pin(prepared, *, work, revalidate):
    return _read_prepared_memory_active_generation_pin_database(
        prepared=prepared,
        memory_scope_id="fixture.memory.scope.v1",
        work=work,
        revalidate=revalidate,
    )


def _prepare_revectorization_pin(
    fixture: MemoryDatabaseFacetFixture,
    mounted: Any,
    provider: FixtureProvider,
    *,
    purpose: MemoryRevectorizationStartPinReadPurpose
    | MemoryRevectorizationProviderContextPinReadPurpose,
):
    return _prepare_memory_revectorization_active_generation_pin_database(
        home=fixture.app_home,
        plugin_source_roots=fixture.source_roots,
        mounted_runtime=mounted,
        provider_id=provider.provider_id,
        memory_scope_digest=_MEMORY_SCOPE_DIGEST,
        operation_nonce=_OPERATION_NONCE,
        read_purpose=purpose,
    )


if __name__ == "__main__":
    unittest.main()
