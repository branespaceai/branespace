"""Proof reuse retains fresh source/binding checks at catalog exits."""

import json
import sqlite3
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from unittest.mock import patch

from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
from branespace.app.services.governance.connections import disable_connection
from branespace.app.services.governance.connections.catalog.outcomes import (
    RemoteCatalogDiscoveryUnavailable,
)
from branespace.data_layer.sqlite.database.manager import database_path
from tests.integration.extensions.authorization.catalog import (
    test_saved_catalog_read as oauth_fixture,
)


def _commit_change(case, owner, sql, values, *, external):
    if not external:
        with owner._provider.session() as storage, storage.transaction():
            storage._connection.execute(sql, values).close()
        return
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sqlite3,sys,json; c=sqlite3.connect(sys.argv[1]); "
            "c.execute(sys.argv[2],json.loads(sys.argv[3])); c.commit(); c.close()",
            str(database_path(case.f.home)),
            sql,
            json.dumps(values),
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    case.assertEqual(result.returncode, 0, result.stderr)


class OAuthSavedPromptObservationTests(unittest.TestCase):
    setUpClass = classmethod(oauth_fixture.SavedCatalogConjunctiveReadTests.setUpClass.__func__)
    setUp = oauth_fixture.SavedCatalogConjunctiveReadTests.setUp

    def open_observations(self):
        generation = self.f.catalog._mounted.loading_result
        self.observed = self.enterContext(
            PreparationObservations(
                provider=self.f.catalog._provider,
                history=generation._publication_metadata.history,
                require_local=lambda: None,
            )
        )

    def warm(self):
        self.open_observations()
        original = PreparationObservations.read_in_session
        self.builds = 0

        def measured(owner, session, key, read, **kwargs):
            def build():
                if key[0] == "catalog.preparation":
                    self.builds += 1
                return read()

            return original(owner, session, key, build, **kwargs)

        self.enterContext(patch.object(PreparationObservations, "read_in_session", measured))
        first, second = self.read(), self.read()
        self.assertEqual(first.selection, second.selection)
        self.assertEqual(self.builds, 1)

    def read(self):
        return self.f.catalog._saved_binding_observation_at(
            self.revision,
            self.snapshot_id,
            maintenance=True,
            _prompt_observations=self.observed,
        )

    def open_concurrent_reader(self):
        self.enterContext(
            patch("branespace.data_layer.sqlite.database.manager.DATABASE_JOURNAL_MODE", "WAL")
        )
        with closing(sqlite3.connect(database_path(self.f.home))) as connection:
            self.assertEqual(connection.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        self.open_observations()

    @contextmanager
    def during_acquisition(self, visit):
        original = PreparationObservations.read_in_session

        def overlapping_read(owner, storage, key, read, **kwargs):
            def acquire():
                result = read()
                visit(key)
                return result

            return original(owner, storage, key, acquire, **kwargs)

        with patch.object(PreparationObservations, "read_in_session", overlapping_read):
            yield

    def test_concurrent_commits_during_saved_catalog_read(self):
        self.open_concurrent_reader()
        acquired = set()

        def commit():
            with self.observed.provider.session() as writer, writer.transaction():
                writer.events.append(
                    event_type="fixture.background.completed",
                    source="fixture.background",
                    actor_id=None,
                    payload={"completed": True},
                )

        with ThreadPoolExecutor(max_workers=1) as background:

            def commit_after_read(key):
                background.submit(commit).result(timeout=20)
                acquired.add(key)

            with self.during_acquisition(commit_after_read):
                observed = self.read()
        self.assertEqual(observed.selection, self.selection)
        self.assertLessEqual(
            {"catalog.facts", "catalog.preparation", "oauth_ceremony_closure"},
            {key[0] for key in acquired},
        )
        self.assertTrue(acquired.isdisjoint(self.observed._prompt_answers))
        self.assertEqual(self.read().selection, self.selection)

    def test_disabling_connection_during_catalog_read_refuses_next_use(self):
        self.open_concurrent_reader()
        disabled = []
        with ThreadPoolExecutor(max_workers=1) as background:

            def disable_after_read(key):
                if key[0] == "catalog.facts" and not disabled:
                    disabled.append(
                        background.submit(
                            disable_connection,
                            home=self.f.home,
                            storage_provider=self.observed.provider,
                            connection_id=self.selection.connection_id,
                            command_origin="local.cli",
                        ).result(timeout=20)
                    )

            with self.during_acquisition(disable_after_read):
                self.read()
        self.assertEqual(len(disabled), 1)
        with (
            patch.object(self.f.vault, "read_secret", side_effect=AssertionError("Vault used")),
            self.assertRaises(RemoteCatalogDiscoveryUnavailable),
        ):
            self.read()

    def corrupt(self, *, external):
        self.warm()
        sql = (
            "UPDATE connections SET status='disabled', disabled_at=created_at WHERE connection_id=?"
        )
        values = (self.selection.connection_id,)
        _commit_change(self, self.f.catalog, sql, values, external=external)
        with (
            patch.object(self.f.vault, "read_secret", side_effect=AssertionError("Vault used")),
            self.assertRaises(RuntimeError),
        ):
            self.read()
