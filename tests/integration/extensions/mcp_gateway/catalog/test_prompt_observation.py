"""Proof reuse retains fresh source/binding checks at catalog exits."""

import json
import sqlite3
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
from branespace.app.services.governance.connections import disable_connection
from branespace.app.services.governance.connections.catalog import prompt_observation
from branespace.app.services.governance.connections.catalog.outcomes import (
    RemoteCatalogDiscoveryUnavailable,
)
from branespace.data_layer.sqlite.database.manager import database_path
from tests.integration.extensions.authorization.catalog import (
    test_saved_catalog_read as oauth_fixture,
)
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.extensions.catalogs.test_selected_client_selections import graph_acquisitions
from tools.repository.repository_paths import REPOSITORY_ROOT

from . import test_catalog_caller_runtime as fixture


class CatalogPromptObservationTests(unittest.TestCase):
    setUp = fixture.CatalogCallerRuntimeTests.setUp

    def warm(self):
        authority = self.f.authority
        selected = select_core_storage(self.f.home)
        self.addCleanup(selected.close)
        authority._provider = authority._options._provider = selected.conversation_storage()
        self.observed = self.enterContext(
            PreparationObservations(
                provider=authority._provider,
                history=self.requirement.generation._publication_metadata.history,
                require_local=lambda: None,
            )
        )
        self.builds = 0
        original = prompt_observation.checked_selection

        def measured(owner, read, **values):
            def build():
                self.builds += 1
                return read()

            return original(owner, build, **values)

        self.enterContext(patch.object(prompt_observation, "checked_selection", measured))
        self.check()
        self.check()
        self.assertEqual(self.builds, 1)

    def check(self):
        self.f.authority._require_operation_current(
            self.requirement, _prompt_observations=self.observed
        )

    def corrupt_binding(self, *, external):
        self.warm()
        sql = (
            "UPDATE connections SET status='disabled', disabled_at=created_at WHERE connection_id=?"
        )
        values = (self.requirement.selection.connection_id,)
        if external:
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import sqlite3,sys,json; c=sqlite3.connect(sys.argv[1]); "
                    "c.execute(sys.argv[2],json.loads(sys.argv[3])); c.commit(); c.close()",
                    str(database_path(self.f.home)),
                    sql,
                    json.dumps(values),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            with self.f.authority._provider.session() as storage, storage.transaction():
                storage._connection.execute(sql, values)
        with self.assertRaises(RuntimeError):
            self.check()

    def test_local_binding_change_refuses_next_catalog_exit(self):
        self.corrupt_binding(external=False)

    def test_other_process_binding_change_refuses_next_catalog_exit(self):
        self.corrupt_binding(external=True)

    def test_mutable_expected_selection_cannot_reuse_a_checked_result(self):
        self.warm()
        self.requirement = replace(
            self.requirement,
            selection=replace(
                self.requirement.selection,
                connection_revision=self.requirement.selection.connection_revision + 1,
            ),
        )
        with self.assertRaises(RuntimeError):
            self.check()
        self.assertEqual(self.builds, 2)

    def test_human_wait_and_rollback_discard_private_derivations(self):
        self.warm()
        self.observed.discard_prompt_facts()
        self.check()
        self.assertEqual(self.builds, 2)
        with (
            self.assertRaisesRegex(RuntimeError, "rollback"),
            self.f.authority._provider.session() as storage,
            storage.transaction(),
        ):
            raise RuntimeError("rollback")
        self.check()
        self.assertEqual(self.builds, 3)

    def test_current_public_source_witness_still_rejects_retired_plugin(self):
        self.warm()
        fixture.CatalogCallerRuntimeTests.disable_caller(self)
        with self.assertRaises(RuntimeError):
            self.check()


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

    def test_repeated_oauth_catalog_reads_share_decoding_and_check_authorization_each_time(self):
        from branespace.data_layer.common.authorization_journal.source.inputs import (
            decode_current_input_records,
        )
        from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
            SQLiteCatalogOperationStore,
        )

        self.open_observations()
        decoded = decode_current_input_records.__code__
        authorized = SQLiteCatalogOperationStore.require_saved_observation_authorization.__code__
        calls = {decoded: 0, authorized: 0}
        previous = sys.getprofile()

        def count(frame, event, _arg):
            if event == "call" and frame.f_code in calls:
                calls[frame.f_code] += 1

        try:
            sys.setprofile(count)
            first = self.read()
            second = self.read()
        finally:
            sys.setprofile(previous)
        self.assertEqual(first.selection, second.selection)
        self.assertEqual(calls[decoded], 1)
        self.assertEqual(calls[authorized], 2)

    def test_replaced_source_validator_runs_after_a_warm_catalog_read(self):
        from branespace.data_layer.common.authorization_journal.source import inputs

        self.open_observations()
        expected = self.read()
        with patch.object(
            inputs, "validate_input_graph", wraps=inputs.validate_input_graph
        ) as changed:
            current = self.read()
        changed.assert_called()
        self.assertEqual(current.selection, expected.selection)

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

    def test_explicit_discard_during_saved_catalog_read_stops_preparation(self):
        self.open_observations()
        discarded = []

        def discard_after_read(key):
            if key[0] == "catalog.facts":
                self.observed.discard_prompt_facts()
                discarded.append(key)

        with (
            self.during_acquisition(discard_after_read),
            self.assertRaises(RemoteCatalogDiscoveryUnavailable),
        ):
            self.read()
        self.assertTrue(discarded)
        self.assertFalse(self.observed._prompt_answers)

    def corrupt(self, *, external):
        self.warm()
        sql = (
            "UPDATE connections SET status='disabled', disabled_at=created_at WHERE connection_id=?"
        )
        values = (self.selection.connection_id,)
        if external:
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import sqlite3,sys,json; c=sqlite3.connect(sys.argv[1]); "
                    "c.execute(sys.argv[2],json.loads(sys.argv[3])); c.commit(); c.close()",
                    str(database_path(self.f.home)),
                    sql,
                    json.dumps(values),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            with self.f.catalog._provider.session() as storage, storage.transaction():
                storage._connection.execute(sql, values)
        with (
            patch.object(self.f.vault, "read_secret", side_effect=AssertionError("Vault used")),
            self.assertRaises(RuntimeError),
        ):
            self.read()

    def check_options(self):
        self.f.catalog._authority._options._revalidate_selection(
            self.selection,
            self.f.catalog._mounted.loading_result,
            _prompt_observations=self.observed,
        )

    def test_option_revalidation_binds_owner_before_source_acquisition(self):
        self.warm()
        meter = PortableDriverCalls(root=REPOSITORY_ROOT)
        with meter.enabled(), meter.measure("options"):
            self.check_options()
            self.check_options()
        self.assertEqual(
            graph_acquisitions(meter, "options", "/remote_sources.py:", "_read_current"), 0
        )
        self.assertEqual(
            graph_acquisitions(meter, "options", "/graph_sets/catalog_bindings.py:", "acquire"), 2
        )

    def corrupt_source_before_option_revalidation(self, *, external):
        self.warm()
        self.check_options()
        identity = self.selection.source_binding.payload["source_id"]
        with self.f.catalog._provider.session(readonly=True) as storage, storage.read_snapshot():
            source = storage.remote_sources.get(identity)
        sql = "DELETE FROM relation_participants WHERE relation_id=?"
        values = (source.relation_id,)
        if external:
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import sqlite3,sys,json; c=sqlite3.connect(sys.argv[1]); "
                    "c.execute(sys.argv[2],json.loads(sys.argv[3])); c.commit(); c.close()",
                    str(database_path(self.f.home)),
                    sql,
                    json.dumps(values),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            with self.f.catalog._provider.session() as storage, storage.transaction():
                storage._connection.execute(sql, values).close()
        with self.assertRaises(RuntimeError):
            self.check_options()

    def test_local_source_graph_change_refuses_next_option_revalidation(self):
        self.corrupt_source_before_option_revalidation(external=False)

    def test_foreign_source_graph_change_refuses_next_option_revalidation(self):
        self.corrupt_source_before_option_revalidation(external=True)

    def test_local_oauth_binding_change_refuses_after_private_preparation(self):
        self.corrupt(external=False)

    def test_equivalent_catalog_owners_share_only_canonical_acquisition(self):
        from branespace.app.services.governance.connections.catalog.authority import (
            RemoteCatalogAuthority,
        )
        from branespace.app.services.governance.connections.catalog.discovery import (
            RemoteCatalogDiscovery,
        )

        self.warm()
        authority = RemoteCatalogAuthority(
            home=self.f.home,
            plugin_source_roots=self.f.roots,
            mounted_runtime=self.f.catalog._mounted,
            storage_provider=self.f.catalog._provider,
        )
        other = RemoteCatalogDiscovery(authority=authority, vault=self.f.vault)
        self.addCleanup(other.close)
        self.addCleanup(authority.close)
        acquire = PreparationObservations.read_in_session
        builds = []

        def counted(owner, session, key, read, **kwargs):
            def build():
                if key[0] == "catalog.facts":
                    builds.append(True)
                return read()

            return acquire(owner, session, key, build, **kwargs)

        with patch.object(PreparationObservations, "read_in_session", counted):
            current = other._saved_binding_observation_at(
                self.revision,
                self.snapshot_id,
                maintenance=True,
                _prompt_observations=self.observed,
            )
        self.assertEqual(current.selection, self.selection)
        self.assertEqual(builds, [])
        # The independent owner still builds and validates its runtime
        # selection/participants; those are not the shared storage facts.
        self.assertEqual(self.builds, 2)

    def test_other_process_oauth_binding_change_refuses_after_private_preparation(self):
        self.corrupt(external=True)
