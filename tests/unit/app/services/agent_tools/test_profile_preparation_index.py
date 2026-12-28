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
)
from branespace.app.services.agents.tools.preparation.index import (
    ProfilePreparationIndex,
    ProfilePreparationLease,
    ProfilePreparationStale,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE as PROFILE_SOURCE,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE as PROFILE_REPLACED,
)
from tests.support.agents.runs.runtime_observations import (
    RuntimeObservationChecks,
)
from tests.support.substrate.database import bind_preparation_test_store

_PROFILE = "636b1800-1bd8-4a8f-a484-85b1622bebaa"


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

    def test_detached_observation_rejects_foreign_history_and_stays_invalid(self):
        configuration = self.prepare()
        observation = configuration.lease.capture_observation(configuration)
        changes = self.index._tracker.changes_since(observation.cursor)
        foreign = replace(changes, cursor=replace(changes.cursor, history_id=str(uuid4())))
        with self.assertRaises(ProfilePreparationStale):
            configuration.lease.reconcile_observation(observation, foreign)
        with self.assertRaises(ProfilePreparationStale):
            configuration.lease.capture_observation(configuration)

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


if __name__ == "__main__":
    unittest.main()


class PreparationObservationTests(RuntimeObservationChecks, unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace
        from uuid import uuid4

        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.data_layer.common.transactions.connections import LocalStorageChanges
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
