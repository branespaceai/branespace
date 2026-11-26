"""Prepared configuration reuse requires committed change and owner custody checks."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Event, Thread
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.agents.tools.preparation.changes import (
    ProfilePreparationChangesUnavailable,
    ProfilePreparationChangeTracker,
)
from branespace.app.services.agents.tools.preparation.index import (
    ProfilePreparationIndex,
    ProfilePreparationLease,
    ProfilePreparationStale,
)
from branespace.data_layer.sqlite.database import manager
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE as PROFILE_SOURCE,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE as PROFILE_REPLACED,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_EVENT_SOURCE,
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
)
from tests.support.substrate.database import bind_preparation_test_store

_PROFILE = "636b1800-1bd8-4a8f-a484-85b1622bebaa"
_OTHER_PROFILE = "434c9661-839c-4a0c-b541-9853903c682b"
_PLUGIN = "ai.fixture.preparation"
_CONNECTION = "c41c257f-96cb-4ea2-9a23-0566d624715e"


@dataclass
class _Configuration:
    """A deliberately corruptible stand-in for the consumer's sealed configuration."""

    lease: ProfilePreparationLease
    dependency_keys: frozenset[tuple[str, str]]
    intact: bool = True

    def require_integrity(self):
        if not self.intact:
            raise ValueError("fixture_configuration_changed")


class ProfilePreparationIndexTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.path = database_path(self.home)
        self.path.parent.mkdir(parents=True)
        self.database = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(self.database.close)
        self.assertEqual(self.database.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        # The tracker consumes canonical event envelopes, not Profile projections.
        self.database.execute(
            """CREATE TABLE events (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                id TEXT NOT NULL UNIQUE,
                event_type TEXT NOT NULL,
                actor_id TEXT,
                source TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT '2026-09-15T00:00:00Z'
            )"""
        )
        bind_preparation_test_store(self, self.home, self.database)
        self.generation_current = True
        self.index = self.new_index()

    def new_index(self, **kwargs):
        index = ProfilePreparationIndex(
            self.home, is_current=lambda: self.generation_current, **kwargs
        )
        self.addCleanup(index.close)
        return index

    def append(self, event_type, source, payload, *, writer=None):
        (self.database if writer is None else writer).execute(
            "INSERT INTO events(id,event_type,source,payload_json) VALUES(?,?,?,?)",
            (str(uuid4()), event_type, source, json.dumps(payload)),
        )

    def profile_changed(self, profile=_PROFILE, revision="B", *, writer=None):
        self.append(
            PROFILE_REPLACED,
            PROFILE_SOURCE,
            {"preset_id": profile, "revision": revision},
            writer=writer,
        )

    def configuration(self, lease, profile=_PROFILE, *, extra=()):
        return _Configuration(lease, frozenset({("profile", profile), *extra}))

    def prepare(self, profile=_PROFILE, revision="A", *, index=None, extra=()):
        owner = self.index if index is None else index
        return owner.get_or_prepare(
            profile, revision, lambda lease: self.configuration(lease, profile, extra=extra)
        )

    @contextmanager
    def read_connections(self):
        connections = []
        original = manager.connect_readonly_database

        def opened(*args, **options):
            connection = original(*args, **options)
            connections.append(connection)
            return connection

        with patch.object(manager, "connect_readonly_database", opened):
            yield connections

    def assert_connections_returned(self, connections):
        self.assertTrue(connections)
        for connection in connections:
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")

    def test_borrowed_lease_cannot_authenticate_a_substituted_configuration(self):
        original = self.prepare()
        substituted = self.configuration(original.lease)
        original.lease.require_configuration(original)
        with self.assertRaises(ProfilePreparationStale):
            original.lease.require_configuration(substituted)
        # Rejecting a caller's forgery does not invalidate the admitted object.
        original.lease.require_configuration(original)

    def test_detached_observation_capture_and_reconcile_do_not_open_storage(self):
        configuration = self.prepare()
        observation = configuration.lease.capture_observation(configuration)
        changes = self.index._tracker.changes_since(observation.cursor)
        with patch.object(self.index._tracker, "changes_since", side_effect=AssertionError):
            configuration.lease.reconcile_observation(observation, changes)
            with self.assertRaises(ProfilePreparationStale):
                configuration.lease.reconcile_observation(observation, changes)
            following = configuration.lease.capture_observation(configuration)
        configuration.lease.reconcile_observation(
            following, self.index._tracker.changes_since(following.cursor)
        )

    def test_older_detached_observation_cannot_regress_shared_frontier(self):
        configuration = self.prepare()
        first = configuration.lease.capture_observation(configuration)
        second = configuration.lease.capture_observation(configuration)
        self.profile_changed(_OTHER_PROFILE, revision="B")
        earlier = self.index._tracker.changes_since(first.cursor)
        self.profile_changed(_OTHER_PROFILE, revision="C")
        later = self.index._tracker.changes_since(second.cursor)
        configuration.lease.reconcile_observation(second, later)
        configuration.lease.reconcile_observation(first, earlier)
        self.assertEqual(self.index._cursor, later.cursor)

        pending = configuration.lease.capture_observation(configuration)
        unchanged = self.index._tracker.changes_since(pending.cursor)
        self.profile_changed()
        with self.assertRaises(ProfilePreparationStale):
            configuration.lease.require_current()
        with self.assertRaises(ProfilePreparationStale):
            configuration.lease.reconcile_observation(pending, unchanged)

    def test_provisional_observation_does_not_publish_frontier_or_invalidation(self):
        configuration = self.prepare()
        original = self.index._cursor
        for affected in (False, True):
            observation = configuration.lease.capture_observation(configuration)
            changes = self.index._tracker.changes_since(observation.cursor)
            changes = replace(
                changes,
                cursor=replace(changes.cursor, sequence=changes.cursor.sequence + 1),
                changed_keys=frozenset({("profile", _PROFILE if affected else _OTHER_PROFILE)}),
            )
            with self.subTest(affected=affected):
                if affected:
                    with self.assertRaisesRegex(
                        ProfilePreparationStale, "profile_preparation_stale"
                    ):
                        configuration.lease.reconcile_observation(
                            observation, changes, publish=False
                        )
                else:
                    configuration.lease.reconcile_observation(observation, changes, publish=False)
                self.assertEqual(self.index._cursor, original)
                configuration.lease.require_local_configuration(configuration)
        # A later committed read remains valid after the provisional writer rolls back.
        configuration.lease.require_current()

    def test_existing_snapshot_uses_publication_baseline_after_shared_index_advances(self):
        configuration = self.prepare()
        publication = self.index._cursor
        self.profile_changed(_OTHER_PROFILE, revision="B")
        earlier = self.index._tracker.changes_since(publication)
        self.profile_changed(_OTHER_PROFILE, revision="C")
        configuration.lease.require_current()
        latest = self.index._cursor

        observation = configuration.lease.capture_storage_observation(configuration)
        self.assertEqual(observation.cursor, publication)
        configuration.lease.reconcile_observation(observation, earlier, publish=False)
        self.assertEqual(self.index._cursor, latest)
        self.assertEqual(configuration.lease.capture_observation(configuration).cursor, latest)

        # An old native snapshot cannot resurrect known invalidation.
        pending = configuration.lease.capture_storage_observation(configuration)
        self.profile_changed()
        with self.assertRaises(ProfilePreparationStale):
            configuration.lease.require_current()
        with self.assertRaises(ProfilePreparationStale):
            configuration.lease.reconcile_observation(pending, earlier, publish=False)
        with self.assertRaises(ProfilePreparationStale):
            configuration.lease.capture_storage_observation(configuration)

    def test_existing_snapshot_rejects_changes_and_history_before_publication(self):
        self.profile_changed(_OTHER_PROFILE)
        configuration = self.prepare()
        observation = configuration.lease.capture_storage_observation(configuration)
        baseline = self.index._tracker.changes_since(observation.cursor)
        for cursor in (
            replace(baseline.cursor, sequence=baseline.cursor.sequence - 1),
            replace(baseline.cursor, history_id=str(uuid4())),
            replace(baseline.cursor, event_id=str(uuid4())),
        ):
            with self.subTest(cursor=cursor), self.assertRaises(ProfilePreparationStale):
                configuration.lease.reconcile_observation(
                    configuration.lease.capture_storage_observation(configuration),
                    replace(baseline, cursor=cursor),
                    publish=False,
                )
        self.profile_changed()
        changed = self.index._tracker.changes_since(observation.cursor)
        with self.assertRaises(ProfilePreparationStale):
            configuration.lease.reconcile_observation(observation, changed, publish=False)

    def test_detached_observation_rejects_foreign_history_and_stays_invalid(self):
        configuration = self.prepare()
        observation = configuration.lease.capture_observation(configuration)
        changes = self.index._tracker.changes_since(observation.cursor)
        foreign = replace(changes, cursor=replace(changes.cursor, history_id=str(uuid4())))
        with self.assertRaises(ProfilePreparationStale):
            configuration.lease.reconcile_observation(observation, foreign)
        with self.assertRaises(ProfilePreparationStale):
            configuration.lease.capture_observation(configuration)

    def test_failed_detached_acquisition_invalidates_captured_configuration(self):
        configuration = self.prepare()
        observation = configuration.lease.capture_observation(configuration)
        configuration.lease.fail_observation(observation)
        with self.assertRaises(ProfilePreparationStale):
            configuration.lease.require_current()
        with self.assertRaises(ProfilePreparationStale):
            configuration.lease.fail_observation(observation)

    def start(self, operation):
        outcome = {}
        done = Event()

        def execute():
            try:
                outcome["result"] = operation()
            except BaseException as error:
                outcome["error"] = error
            finally:
                done.set()

        thread = Thread(target=execute, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        return done, outcome

    def result(self, task):
        done, outcome = task
        self.assertTrue(done.wait(3), "bounded fixture thread did not finish")
        if "error" in outcome:
            raise outcome["error"]
        return outcome["result"]

    def test_same_key_concurrent_callers_share_one_completed_build(self):
        entered, release, waiting = Event(), Event(), Event()
        self.addCleanup(release.set)
        calls = []

        def build(lease):
            calls.append(lease)
            entered.set()
            if not release.wait(3):
                raise AssertionError("fixture build was not released")
            return self.configuration(lease)

        original_wait = self.index._condition.wait

        def observed_wait(*args, **kwargs):
            waiting.set()
            return original_wait(*args, **kwargs)

        with patch.object(self.index._condition, "wait", side_effect=observed_wait):
            first = self.start(lambda: self.index.get_or_prepare(_PROFILE, "A", build))
            self.assertTrue(entered.wait(3))
            second = self.start(lambda: self.index.get_or_prepare(_PROFILE, "A", build))
            self.assertTrue(waiting.wait(3))
            release.set()
            left, right = self.result(first), self.result(second)
        self.assertIs(left, right)
        self.assertEqual(len(calls), 1)
        left.lease.require_current()

    def test_borrowed_build_lease_cannot_be_used_before_publication(self):
        def build(lease):
            with self.assertRaises(ProfilePreparationStale):
                lease.require_current()

            def borrowed_check():
                with self.assertRaises(ProfilePreparationStale):
                    lease.require_current()

            self.result(self.start(borrowed_check))
            return self.configuration(lease)

        configuration = self.index.get_or_prepare(_PROFILE, "A", build)
        configuration.lease.require_current()

    def test_unrelated_configuration_and_many_ordinary_events_keep_same_object(self):
        configuration = self.prepare()
        self.profile_changed(_OTHER_PROFILE)
        for _ in range(513):
            self.append("kernel.run.created", "kernel.runtime", {"run_id": str(uuid4())})
        unexpected = Mock(side_effect=AssertionError("unchanged configuration was rebuilt"))
        self.assertIs(self.index.get_or_prepare(_PROFILE, "A", unexpected), configuration)
        unexpected.assert_not_called()
        configuration.lease.require_current()

    def test_selected_change_and_change_back_invalidate_only_matching_leases(self):
        first = self.prepare()
        unrelated = self.prepare(_OTHER_PROFILE)
        self.profile_changed(revision="B")
        self.profile_changed(revision="A")
        with self.assertRaises(ProfilePreparationStale):
            first.lease.require_current()
        self.assertIs(self.prepare(_OTHER_PROFILE), unrelated)
        replacement = self.prepare()
        self.assertIsNot(replacement, first)
        with self.assertRaises(ProfilePreparationStale):
            first.lease.require_current()

    def test_selected_plugin_and_connection_changes_invalidate_dependents(self):
        cases = (
            (
                ("plugin", _PLUGIN),
                PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
                PLUGIN_SETTINGS_EVENT_SOURCE,
                {"plugin_id": _PLUGIN},
            ),
            (
                ("connection", _CONNECTION),
                CONNECTION_UPDATED_EVENT_TYPE,
                CONNECTION_EVENT_SOURCE,
                {"connection_id": _CONNECTION},
            ),
        )
        for key, event_type, source, payload in cases:
            with self.subTest(dependency=key):
                index = self.new_index()
                selected = self.prepare(index=index, extra=(key,))
                unrelated = self.prepare(_OTHER_PROFILE, index=index)
                self.append(event_type, source, payload)
                with self.assertRaises(ProfilePreparationStale):
                    selected.lease.require_current()
                unrelated.lease.require_current()
                self.assertIs(self.prepare(_OTHER_PROFILE, index=index), unrelated)

    def test_other_connection_commit_invalidates_but_rollback_does_not(self):
        configuration = self.prepare()
        writer = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(writer.close)
        writer.execute("BEGIN IMMEDIATE")
        self.profile_changed(writer=writer)
        self.assertIs(self.prepare(), configuration)
        writer.rollback()
        self.assertIs(self.prepare(), configuration)
        self.profile_changed(writer=writer)
        with self.assertRaises(ProfilePreparationStale):
            configuration.lease.require_current()

    def test_relevant_change_during_build_rejects_publication(self):
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        captured = []

        def build(lease):
            captured.append(lease)
            entered.set()
            if not release.wait(3):
                raise AssertionError("fixture build was not released")
            return self.configuration(lease)

        task = self.start(lambda: self.index.get_or_prepare(_PROFILE, "A", build))
        self.assertTrue(entered.wait(3))
        self.profile_changed(revision="B")
        self.profile_changed(revision="A")
        release.set()
        with self.assertRaises(ProfilePreparationStale):
            self.result(task)
        with self.assertRaises(ProfilePreparationStale):
            captured[0].require_current()
        self.assertIsNot(self.prepare().lease, captured[0])

    def test_unrelated_change_during_build_does_not_discard_the_build(self):
        def build(lease):
            self.profile_changed(_OTHER_PROFILE)
            return self.configuration(lease)

        configuration = self.index.get_or_prepare(_PROFILE, "A", build)
        self.assertIs(self.prepare(), configuration)

    def test_eviction_preserves_live_lease_until_its_dependency_changes(self):
        index = self.new_index(capacity=1)
        evicted = self.prepare(index=index)
        retained = self.prepare(_OTHER_PROFILE, index=index)
        evicted.lease.require_current()
        retained.lease.require_current()
        self.profile_changed()
        with self.assertRaises(ProfilePreparationStale):
            evicted.lease.require_current()
        retained.lease.require_current()
        self.assertIs(self.prepare(_OTHER_PROFILE, index=index), retained)

    def test_observation_failure_permanently_invalidates_existing_leases(self):
        old = self.prepare()
        with (
            patch.object(
                self.index._tracker,
                "changes_since",
                side_effect=ProfilePreparationChangesUnavailable("fixture"),
            ),
            self.assertRaises(ProfilePreparationStale),
        ):
            old.lease.require_current()
        with self.assertRaises(ProfilePreparationStale):
            old.lease.require_current()
        self.assertIsNot(self.prepare(), old)

    def test_generation_read_exception_cannot_resurrect_existing_lease(self):
        old = self.prepare()
        with (
            patch.object(self.index, "_is_current", side_effect=ValueError("fixture")),
            self.assertRaises(ProfilePreparationStale),
        ):
            old.lease.require_current()
        with self.assertRaises(ProfilePreparationStale):
            old.lease.require_current()
        self.assertIsNot(self.prepare(), old)

    def test_final_publication_read_failure_invalidates_earlier_leases(self):
        old = self.prepare()
        original = self.index._tracker.changes_since
        reads = 0

        def fail_final_read(cursor):
            nonlocal reads
            reads += 1
            # Entry observation, then the single final build-frontier read.
            if reads == 2:
                raise ProfilePreparationChangesUnavailable("fixture")
            return original(cursor)

        with (
            patch.object(self.index._tracker, "changes_since", side_effect=fail_final_read),
            self.assertRaises(ProfilePreparationStale),
        ):
            self.prepare(_OTHER_PROFILE)
        self.assertEqual(reads, 2)
        with self.assertRaises(ProfilePreparationStale):
            old.lease.require_current()
        self.prepare(_OTHER_PROFILE).lease.require_current()

    def test_closed_or_lost_generation_remains_closed(self):
        for close_explicitly in (True, False):
            with (
                self.subTest(explicit_close=close_explicitly),
                self.read_connections() as connections,
            ):
                index = self.new_index()
                old = self.prepare(index=index)
                self.assert_connections_returned(connections)
                observed = len(connections)
                if close_explicitly:
                    index.close()
                else:
                    self.generation_current = False
                with self.assertRaises(ProfilePreparationStale):
                    old.lease.require_current()
                self.generation_current = True
                with self.assertRaises(ProfilePreparationStale):
                    old.lease.require_current()
                with self.assertRaises(ProfilePreparationStale):
                    self.prepare(index=index)
                self.assertTrue(index._tracker._reader._closed)
                self.assertEqual(len(connections), observed)
                self.assert_connections_returned(connections)

    def test_close_during_build_never_publishes_the_result(self):
        captured = []

        def build(lease):
            captured.append(lease)
            self.assert_connections_returned(connections)
            self.index.close()
            return self.configuration(lease)

        with (
            self.read_connections() as connections,
            self.assertRaises(ProfilePreparationStale),
        ):
            self.index.get_or_prepare(_PROFILE, "A", build)
        with self.assertRaises(ProfilePreparationStale):
            captured[0].require_current()
        self.assertTrue(self.index._tracker._reader._closed)
        self.assert_connections_returned(connections)

    def test_poisoned_cached_configuration_cannot_be_repaired_into_old_lease(self):
        old = self.prepare()
        old.intact = False
        with self.assertRaises(ProfilePreparationStale):
            self.prepare()
        old.intact = True
        with self.assertRaises(ProfilePreparationStale):
            old.lease.require_current()
        self.assertIsNot(self.prepare(), old)

    def test_malformed_configuration_events_invalidate_all_existing_leases(self):
        first = self.prepare()
        second = self.prepare(_OTHER_PROFILE)
        self.append(PROFILE_REPLACED, PROFILE_SOURCE, {"invalid": True})
        for configuration in (first, second):
            with self.assertRaises(ProfilePreparationStale):
                configuration.lease.require_current()
        # A reset frontier is not proof that a rebuild is valid: the compiler
        # still owns canonical validation and its error must reach the caller.
        reject_canonical_input = Mock(side_effect=ValueError("fixture_canonical_invalid"))
        with self.assertRaisesRegex(ValueError, "fixture_canonical_invalid"):
            self.index.get_or_prepare(_PROFILE, "A", reject_canonical_input)
        reject_canonical_input.assert_called_once()

    def test_invalid_dependency_sets_are_never_published(self):
        cases = (
            frozenset(),
            {("profile", _PROFILE)},
            frozenset({("profile", _PROFILE), ("unknown_kind", "fixture")}),
        )
        for dependencies in cases:
            with self.subTest(dependencies=dependencies):
                index = self.new_index()
                leases = []

                def build(lease, leases=leases, dependencies=dependencies):
                    leases.append(lease)
                    return _Configuration(lease, dependencies)

                with self.assertRaises(ValueError):
                    index.get_or_prepare(_PROFILE, "A", build)
                with self.assertRaises(ProfilePreparationStale):
                    leases[0].require_current()
                self.prepare(index=index).lease.require_current()

    def test_recursive_same_key_build_fails_without_retaining_failed_lease(self):
        leases = []

        def build(lease):
            leases.append(lease)
            return self.index.get_or_prepare(_PROFILE, "A", build)

        with self.assertRaises(ProfilePreparationStale):
            self.index.get_or_prepare(_PROFILE, "A", build)
        self.assertEqual(len(leases), 1)
        with self.assertRaises(ProfilePreparationStale):
            leases[0].require_current()
        self.prepare().lease.require_current()


class PreparationStorageLifetimeTests(unittest.TestCase):
    def test_tracker_retains_its_owned_selection_until_logical_reader_closes(self):
        closed = []
        reader = Mock()
        reader.close.side_effect = lambda: closed.append("reader")
        provider = Mock()
        provider.preparation_reader.return_value = reader

        @contextmanager
        def storage(_home, _injected):
            try:
                yield provider
            finally:
                closed.append("selection")

        with patch(
            "branespace.app.services.agents.tools.preparation.changes.plugin_configuration_storage_scope",
            storage,
        ):
            tracker = ProfilePreparationChangeTracker(Path("/disposable"))
            self.assertEqual(closed, [])
            tracker.acquire_snapshot()
            tracker.close()
            tracker.close()
        self.assertEqual(closed, ["reader", "selection"])

    def test_reader_construction_failure_closes_owned_selection(self):
        closed = []
        provider = Mock()
        provider.preparation_reader.side_effect = ValueError("synthetic reader failure")

        @contextmanager
        def storage(_home, _injected):
            try:
                yield provider
            finally:
                closed.append("selection")

        with (
            patch(
                "branespace.app.services.agents.tools.preparation.changes.plugin_configuration_storage_scope",
                storage,
            ),
            self.assertRaisesRegex(ValueError, "synthetic reader failure"),
        ):
            ProfilePreparationChangeTracker(Path("/disposable"))
        self.assertEqual(closed, ["selection"])

    def test_tracker_does_not_select_or_close_an_injected_provider(self):
        provider = Mock()
        with patch(
            "branespace.app.services.extensions.management.persistence.storage.selected_storage_scope",
            side_effect=AssertionError("unexpected selection"),
        ):
            tracker = ProfilePreparationChangeTracker(
                Path("/disposable"), storage_provider=provider
            )
            tracker.close()
        provider.preparation_reader.return_value.close.assert_called_once_with()
        provider.close.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class PreparationObservationTests(unittest.TestCase):
    def setUp(self):
        from contextlib import contextmanager
        from types import SimpleNamespace
        from unittest.mock import Mock
        from uuid import uuid4

        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.data_layer.transactions.connections import LocalStorageChanges
        from branespace.kernel.domain.substrate.storage import (
            CoreHistoryAdmission,
            CoreStorageRevision,
            CoreStoreIdentity,
        )
        from branespace.kernel.ports.substrate.transactions import CorePromptReadObservation

        changes = LocalStorageChanges()
        identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        history = CoreHistoryAdmission(identity, identity.history_id)
        revision = CoreStorageRevision(identity, 1, "b" * 64, "a" * 64)

        class Provider:
            local_changes = changes
            visits = 0
            clock = 0
            proof_available = True

            def observe_prompt_reads(inner, **_kwargs):
                if not inner.proof_available or changes.capture(None) is None:
                    return None
                return CorePromptReadObservation(
                    history, revision, f"{inner.clock:064x}", changes, changes.prompt_generation
                )

            @contextmanager
            def phase_session(inner, **_kwargs):
                inner.visits += 1
                yield inner

            @contextmanager
            def admitted_read(inner):
                yield (
                    SimpleNamespace(
                        require_coherent_read=lambda: None,
                        admitted_history=history,
                        observe_prompt_reads=inner.observe_prompt_reads,
                        _fact_cleanup_receipt=SimpleNamespace(confirmed=True),
                    ),
                    history,
                )

        self.provider = Provider()
        self.owner = PreparationObservations(
            provider=self.provider, history=history, require_local=lambda: None
        )
        self.addCleanup(self.owner.close)
        self.read, self.local, self.cancel = Mock(return_value="fact"), Mock(), Mock()
        self.time = self.enterContext(
            patch(
                "branespace.app.services.agents.tools.preparation.observations.monotonic",
                return_value=10.0,
            )
        )

    def answer(self, **kwargs):
        with self.owner.stage(read_cancellation=self.cancel) as stage:
            return stage.answer(
                "one",
                dependencies=(("profile", "one"),),
                read=self.read,
                require_local=self.local,
                **kwargs,
            )

    def test_once_while_valid_but_cancellation_and_stage_admission_are_always_fresh(self):
        self.assertEqual(self.answer(), "fact")
        self.time.return_value = 19.9
        self.assertEqual(self.answer(), "fact")
        self.assertEqual(self.provider.visits, 2)
        self.assertEqual(self.cancel.call_count, 2)
        self.read.assert_called_once()
        self.assertEqual(self.local.call_count, 2)
        self.time.return_value = 20.0
        self.assertEqual(self.answer(), "fact")
        self.read.assert_called_once()

    def test_conservative_proof_invalidates_on_every_local_commit(self):
        self.answer()
        changes = self.provider.local_changes
        changes.settle(changes.begin(), outcome="committed", dependencies=(("profile", "other"),))
        self.answer()
        self.assertEqual(self.read.call_count, 2)
        changes.settle(changes.begin(), outcome="committed", dependencies=(("profile", "one"),))
        self.answer()
        self.assertEqual(self.read.call_count, 3)
        changes.settle(changes.begin(), outcome="unknown", dependencies=())
        self.answer()
        self.assertEqual(self.read.call_count, 4)

    def test_caught_local_failure_still_ends_preparation(self):
        self.answer()
        self.local.side_effect = ValueError("changed")
        with (
            self.assertRaisesRegex(ValueError, "observation_unavailable"),
            self.owner.stage() as stage,
        ):
            with self.assertRaisesRegex(ValueError, "changed"):
                stage.answer(
                    "one",
                    dependencies=(("profile", "one"),),
                    read=self.read,
                    require_local=self.local,
                )
            self.assertEqual(self.owner._answers, {})

    def test_overlapping_writer_and_precommit_read_cannot_publish(self):
        changes = self.provider.local_changes
        writer = changes.begin()
        self.answer()
        self.assertEqual(self.owner._answers, {})
        changes.settle(writer, outcome="committed", dependencies=())

        def read(_session):
            changes.settle(changes.begin(), outcome="committed", dependencies=())
            return "fact"

        self.read.side_effect = read
        with self.assertRaisesRegex(ValueError, "observation_discarded"):
            self.answer()
        self.assertEqual(self.owner._answers, {})

    def read_runtime_during_admission(
        self, on_open, *, on_read=None, cancelled=False, cleanup=True
    ):
        from types import SimpleNamespace

        from branespace.app.services.agents.tools.preparation.observations import (
            PendingInputCancellation,
        )

        stop = Event()
        session_id = str(uuid4())
        self.owner._read_cancellation = PendingInputCancellation(
            session_id, str(uuid4()), "routed", stop
        )
        publication = SimpleNamespace(
            storage_provider=self.provider,
            history=self.owner.history,
            cursor=None,
            activation_namespace=(),
        )
        admitted = self.provider.admitted_read
        changes = self.provider.local_changes
        self.namespace = Mock()

        @contextmanager
        def admitted_read():
            visit = self.provider.visits
            if on_open(visit, stop):
                changes.settle(changes.begin(), outcome="committed")
            with admitted() as (session, history):
                session.local_identity = Mock()
                session.local_identity.read.return_value = SimpleNamespace(
                    principal_id=str(uuid4()), private_space_id=str(uuid4())
                )
                session.ownership = Mock()
                session.routing_attempts = Mock()
                session.routing_attempts.get.return_value = SimpleNamespace(
                    session_id=session_id, state="dispatching", cancellation_requested=cancelled
                )
                session.preparation_changes = self.namespace
                session._fact_cleanup_receipt.confirmed = cleanup
                self.namespace.read.return_value = visit
                if on_read is not None:
                    self.namespace.read.side_effect = lambda **_: on_read(visit, stop)
                yield session, history

        with patch.object(self.provider, "admitted_read", admitted_read):
            return self.owner._host_runtime_changes(publication, None)

    def test_host_runtime_reads_one_coherent_snapshot_under_continuous_commits(self):
        for visit in (1, 2):
            result = self.read_runtime_during_admission(lambda *_: True)
            self.assertEqual(result, visit)
            self.namespace.read.assert_called_once()
            self.assertEqual(self.owner._answers, {})
        self.assertEqual(self.provider.visits, 2)
        self.owner.require_open()

    def test_commit_during_namespace_read_returns_only_the_fresh_snapshot(self):
        def commit(visit, _stop):
            changes = self.provider.local_changes
            changes.settle(changes.begin(), outcome="committed")
            return visit

        self.assertEqual(self.read_runtime_during_admission(lambda *_: False, on_read=commit), 1)
        self.namespace.read.assert_called_once()
        self.assertEqual(self.owner._answers, {})
        self.owner.require_open()

    def test_host_runtime_stops_on_explicit_discard_during_read(self):
        def wait(_visit, _stop):
            self.owner.discard_prompt_facts()

        with self.assertRaisesRegex(ValueError, "observation_discarded"):
            self.read_runtime_during_admission(lambda *_: False, on_read=wait)
        self.assertEqual(self.provider.visits, 1)
        self.namespace.read.assert_called_once()
        with self.assertRaisesRegex(ValueError, "observation_unavailable"):
            self.owner.require_open()

    def test_host_runtime_rechecks_local_stop_after_the_uncached_read(self):
        with self.assertRaisesRegex(ValueError, "preparation_cancelled"):
            self.read_runtime_during_admission(
                lambda *_: True, on_read=lambda _visit, stop: stop.set()
            )
        self.namespace.read.assert_called_once()

    def test_busy_host_snapshot_still_rejects_a_cancelled_route(self):
        with self.assertRaisesRegex(ValueError, "preparation_route_unavailable"):
            self.read_runtime_during_admission(lambda *_: True, cancelled=True)
        self.namespace.read.assert_not_called()

    def test_busy_host_snapshot_still_requires_confirmed_cleanup(self):
        with self.assertRaisesRegex(ValueError, "cleanup_unconfirmed"):
            self.read_runtime_during_admission(lambda *_: True, cleanup=False)
        self.assertEqual(self.owner._answers, {})

    def test_commit_during_cached_validation_requires_one_fresh_host_read(self):
        changes = self.provider.local_changes
        self.read.side_effect = ("old", "fresh")
        options = dict(
            dependencies=(), read=self.read, require_local=self.local, snapshot_read=True
        )
        with self.owner.stage(host_only=True) as stage:
            self.assertEqual(stage.answer("fact", **options), "old")

        def check(value):
            if value == "old":
                changes.settle(changes.begin(), outcome="committed")

        self.local.side_effect = check
        with self.owner.stage(host_only=True) as stage:
            self.assertEqual(stage.answer("fact", **options), "fresh")
        self.assertEqual(self.read.call_count, 2)
        self.assertEqual(self.owner._answers, {})

    def test_existing_deadline_failure_and_end_of_preparation_cannot_extend_reuse(self):
        self.answer(deadline=lambda _value: 11.0)
        self.time.return_value = 11.0
        self.answer()
        self.assertEqual(self.read.call_count, 2)
        self.local.side_effect = ValueError("local identity changed")
        with self.assertRaises(ValueError):
            self.answer()
        self.assertEqual(self.owner._answers, {})
        self.owner.close()
        with self.assertRaises(ValueError):
            self.answer()

    def test_external_change_missing_proof_and_human_wait_force_reads(self):
        self.answer()
        self.provider.clock += 1
        self.answer()
        self.assertEqual(self.read.call_count, 2)
        self.provider.proof_available = False
        self.answer()
        self.answer()
        self.assertEqual(self.read.call_count, 4)
        self.provider.proof_available = True
        self.answer()
        self.owner.discard_prompt_facts()
        self.answer()
        self.assertEqual(self.read.call_count, 6)

    def test_discard_during_prompt_read_does_not_republish_inflight_value(self):
        def read():
            self.owner.discard_prompt_facts()
            return "before wait"

        with self.provider.admitted_read() as (session, _):
            with self.assertRaisesRegex(ValueError, "observation_discarded"):
                self.owner.read_in_session(session, "one", read, dependency="catalog")
            self.assertEqual(self.owner._prompt_answers, {})
            current = Mock(return_value="after wait")
            self.assertEqual(
                self.owner.read_in_session(session, "one", current, dependency="catalog"),
                "after wait",
            )
            current.assert_called_once()

    def test_discard_during_stage_clears_pending_and_prevents_republication(self):
        with self.owner.stage() as stage:
            stage.answer("one", dependencies=(), read=self.read, require_local=self.local)
            self.owner.discard_prompt_facts()
            self.assertEqual(stage._pending, {})
            self.read.return_value = "after wait"
            with self.assertRaisesRegex(ValueError, "observation_discarded"):
                stage.answer("one", dependencies=(), read=self.read, require_local=self.local)
        self.assertEqual(self.owner._answers, {})
        self.assertEqual(self.read.call_count, 1)

    def test_discard_in_stage_read_callback_does_not_publish(self):
        def read(_session):
            self.owner.discard_prompt_facts()
            return "before wait"

        self.read.side_effect = read
        with self.assertRaisesRegex(ValueError, "observation_discarded"):
            self.answer()
        self.assertEqual(self.owner._answers, {})

    def test_nested_capacity_eviction_preserves_proven_facts_and_bounds_entries(self):
        with self.provider.admitted_read() as (session, _):
            for index in range(32):
                self.owner.read_in_session(session, index, lambda: "fact", dependency="catalog")
            self.assertEqual(
                self.owner.read_in_session(session, 0, self.fail, dependency="catalog"), "fact"
            )

            def nested():
                self.owner.read_in_session(session, "nested", lambda: "fact", dependency="catalog")
                return "outer"

            self.assertEqual(
                self.owner.read_in_session(session, "outer", nested, dependency="catalog"), "outer"
            )
            self.assertEqual(len(self.owner._prompt_answers), 32)
            self.assertNotIn(1, self.owner._prompt_answers)
            self.assertNotIn(2, self.owner._prompt_answers)
            for key in (0, "nested"):
                self.assertEqual(
                    self.owner.read_in_session(session, key, self.fail, dependency="catalog"),
                    "fact",
                )
            self.owner.discard_prompt_facts()
            self.assertEqual(self.owner._prompt_answers, {})

    def test_unavailable_identity_sentinels_need_no_retention_callback(self):
        from types import SimpleNamespace

        from branespace.app.services.agents.tools.preparation.observations import _KEEP_ALL_RESULTS

        with self.provider.admitted_read() as (session, _):
            read = Mock(return_value=_KEEP_ALL_RESULTS)
            for _ in range(2):
                self.assertIs(
                    self.owner.read_in_session(session, "default", read), _KEEP_ALL_RESULTS
                )
            read.assert_called_once()
        for unavailable in (None, NotImplemented):
            with (
                self.subTest(unavailable=unavailable),
                self.provider.admitted_read() as (session, _),
            ):
                checkpoint = object()
                session.transactions = SimpleNamespace(
                    _scope=None,
                    phase_checkpoint=Mock(return_value=checkpoint),
                    require_phase_unchanged=Mock(),
                )
                read = Mock(return_value=unavailable)
                for _ in range(2):
                    self.assertIs(
                        self.owner.read_in_session(
                            session,
                            "unavailable",
                            read,
                            dependency="catalog",
                            skip_result=unavailable,
                        ),
                        unavailable,
                    )
                self.assertEqual(read.call_count, 2)
                self.assertEqual(session.transactions.phase_checkpoint.call_count, 2)
                self.assertEqual(session.transactions.require_phase_unchanged.call_count, 2)
                result = object()
                read.return_value = result
                self.assertIs(
                    self.owner.read_in_session(
                        session, "unavailable", read, dependency="catalog", skip_result=unavailable
                    ),
                    result,
                )
                self.assertIs(
                    self.owner.read_in_session(
                        session, "unavailable", read, dependency="catalog", skip_result=unavailable
                    ),
                    result,
                )
                self.assertEqual(read.call_count, 3)
                self.owner.discard_prompt_facts()

    def test_arbitrary_retention_callback_remains_guarded_and_identity_only(self):
        from types import SimpleNamespace

        class Result:
            def __eq__(self, _other):
                raise AssertionError("Retention must not invoke result equality")

        with self.provider.admitted_read() as (session, _):
            order = []

            class Retained:
                def __bool__(self):
                    order.append("retain_truth")
                    return True

            session.transactions = SimpleNamespace(
                _scope=None,
                phase_checkpoint=lambda _: order.append("checkpoint") or "witness",
                require_phase_unchanged=lambda *_: order.append("checked"),
            )
            result = Result()
            self.assertIs(
                self.owner.read_in_session(
                    session,
                    "identity",
                    lambda: order.append("read") or result,
                    skip_result=None,
                    retain=lambda _: order.append("retain") or Retained(),
                ),
                result,
            )
            self.assertEqual(
                order, ["checkpoint", "read", "checked", "retain", "retain_truth", "checked"]
            )
            with self.assertRaisesRegex(ValueError, "invalid_skip_result"):
                self.owner.read_in_session(session, "invalid", lambda: None, skip_result=Result())
