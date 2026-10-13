"""Memory Job custody through the supplied Core storage interfaces."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorization,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState as State,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    MEMORY_REVECTORIZE_JOB_TYPE,
    MemoryRevectorizationValidationError,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.memory.memory_revectorizations import (
    MemoryRevectorizeLiveBuildConflict,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.substrate.persistence import test_conversation_storage as storage
from tests.support.memory.revectorization.authorization import NOW, _parts

LATER = "2026-07-18T08:00:01Z"
LATEST = "2026-07-18T08:00:02Z"


class SelectedAuthorizationContract:
    def create(self, **options):
        parts = _parts(**options)
        with self.provider.session() as session, session.transaction():
            job = session.runtime.create_job(
                job_type=MEMORY_REVECTORIZE_JOB_TYPE, payload=parts.metadata.payload
            )
            authorization = MemoryRevectorizeJobAuthorization.from_parts(
                job_id=job.id,
                job_metadata=parts.metadata,
                binding=parts.binding,
                authority_scope=parts.scope,
            )
            record = session.memory_authorizations.create(authorization=authorization, now=NOW)
        return record

    def test_job_custody_survives_provider_reconstruction(self):
        created = self.create()
        with self.reopen().session() as session, session.transaction():
            acquired = session.memory_authorizations.acquire(
                job_id=created.job_id,
                authorization_digest=created.authorization_digest,
                expected_state=State.ACTIVE,
                now=LATER,
            )
            self.assertEqual(acquired.acquisition_generation, 1)
            cancelled = session.memory_authorizations.transition(
                job_id=created.job_id,
                authorization_digest=created.authorization_digest,
                expected_state=State.ACTIVE,
                expected_acquisition_generation=1,
                state=State.CANCEL_REQUESTED,
                now=LATEST,
            )
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.memory_authorizations.get(created.job_id), cancelled)
            self.assertEqual(
                session.memory_authorizations.latest_job_id(
                    provider_id=created.provider_id, memory_scope_id=created.memory_scope_id
                ),
                created.job_id,
            )
            (live,) = session.memory_authorizations.list_live(limit=64)
            self.assertEqual(live.job.id, created.job_id)
            self.assertEqual(live.authorization_record, cancelled)

    def acquire(self, record, state=State.ACTIVE):
        with self.reopen().session() as session, session.transaction():
            return session.memory_authorizations.acquire(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                expected_state=state,
                now=LATER,
            )

    def transition(self, record, state):
        with self.reopen().session() as session, session.transaction():
            return session.memory_authorizations.transition(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                expected_state=record.state,
                expected_acquisition_generation=record.acquisition_generation,
                state=state,
                now=LATEST,
            )

    def settings(self, plugin_id, revision):
        with self.reopen().session() as session, session.transaction():
            session.settings.upsert(
                plugin_id=plugin_id,
                plugin_version="1.0.0",
                manifest_digest="sha256:" + "1" * 64,
                revision=revision,
                settings={},
            )

    def reserve(self, record):
        with self.reopen().session() as session, session.transaction():
            return session.memory_authorizations.reserve_cutover(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                expected_acquisition_generation=record.acquisition_generation,
                now=LATEST,
            )

    def test_new_acquisition_rejects_stale_cancel_and_cutover(self):
        created = self.create()
        old = self.acquire(created)
        current = self.acquire(created)
        self.assertEqual(current.acquisition_generation, 2)
        self.settings(current.provider_plugin_id, "settings-revision-7")
        for action in (
            lambda: self.transition(old, State.CANCEL_REQUESTED),
            lambda: self.reserve(old),
        ):
            with self.assertRaises(MemoryRevectorizationValidationError):
                action()
        cancelled = self.transition(current, State.CANCEL_REQUESTED)
        with self.assertRaises(MemoryRevectorizationValidationError):
            self.acquire(cancelled)
        reconciled = self.acquire(cancelled, State.CANCEL_REQUESTED)
        self.assertEqual(reconciled.acquisition_generation, 3)
        self.assertEqual(reconciled.state, State.CANCEL_REQUESTED)
        terminal = self.transition(reconciled, State.INVALIDATED)
        with self.assertRaises(MemoryRevectorizationValidationError):
            self.acquire(terminal, State.INVALIDATED)

    def test_cutover_requires_exact_settings_and_blocks_changes_until_invalidation(self):
        record = self.acquire(self.create())
        with self.assertRaises(MemoryRevectorizationValidationError):
            self.reserve(record)
        self.settings(record.provider_plugin_id, "different-revision")
        with self.assertRaises(MemoryRevectorizationValidationError):
            self.reserve(record)
        self.settings(record.provider_plugin_id, "settings-revision-7")
        reserved = self.reserve(record)
        with self.assertRaises(ConversationStorageError):
            self.settings(record.provider_plugin_id, "changed-revision")
        with (
            self.assertRaises(ConversationStorageError),
            self.reopen().session() as session,
            session.transaction(),
        ):
            session.runtime.update_job_state(job_id=record.job_id, state=JobState.COMPLETED)
        self.transition(reserved, State.INVALIDATED)
        with self.reopen().session() as session, session.transaction():
            session.runtime.update_job_state(job_id=record.job_id, state=JobState.COMPLETED)
        self.settings(record.provider_plugin_id, "changed-revision")
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.memory_authorizations.list_live(limit=64), ())
            self.assertEqual(session.runtime.get_job(record.job_id).state, JobState.COMPLETED)

    def test_one_live_physical_corpus_even_with_different_provider_and_digest(self):
        first = self.create()
        with self.assertRaises(MemoryRevectorizeLiveBuildConflict):
            self.create(
                provider_id="fixture.memory.other", memory_scope_digest="sha256:" + "4" * 64
            )
        self.transition(first, State.INVALIDATED)
        second = self.create()
        self.assertNotEqual(first.job_id, second.job_id)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.memory_authorizations.latest_job_id(
                    provider_id=first.provider_id, memory_scope_id=first.memory_scope_id
                ),
                second.job_id,
            )

    def test_unpaired_live_job_fails_closed_and_scan_is_bounded(self):
        parts = _parts()
        with self.provider.session() as session, session.transaction():
            session.runtime.create_job(
                job_type=MEMORY_REVECTORIZE_JOB_TYPE, payload=parts.metadata.payload
            )
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            for limit in (True, 0, -1, 65, "4"):
                with self.assertRaises(MemoryRevectorizationValidationError):
                    session.memory_authorizations.list_live(limit=limit)
            with self.assertRaises(MemoryRevectorizationValidationError):
                session.memory_authorizations.list_live(limit=64)

    def test_job_and_authorization_rollback_together(self):
        parts = _parts()
        with (
            self.assertRaisesRegex(RuntimeError, "rollback fixture"),
            self.provider.session() as session,
            session.transaction(),
        ):
            job = session.runtime.create_job(
                job_type=MEMORY_REVECTORIZE_JOB_TYPE, payload=parts.metadata.payload
            )
            authorization = MemoryRevectorizeJobAuthorization.from_parts(
                job_id=job.id,
                job_metadata=parts.metadata,
                binding=parts.binding,
                authority_scope=parts.scope,
            )
            session.memory_authorizations.create(authorization=authorization, now=NOW)
            raise RuntimeError("rollback fixture")
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.runtime.get_job(job.id))
            self.assertIsNone(session.memory_authorizations.get(job.id))

    def test_parallel_acquisitions_get_distinct_generations(self):
        record = self.create()
        start = Barrier(2)

        def acquire():
            start.wait(timeout=5)
            return self.acquire(record).acquisition_generation

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(acquire) for _ in range(2)]
            self.assertEqual({future.result(timeout=10) for future in futures}, {1, 2})

    def test_cancellation_and_cutover_race_has_one_winner(self):
        record = self.acquire(self.create())
        self.settings(record.provider_plugin_id, "settings-revision-7")
        start = Barrier(2)

        def run(cutover):
            start.wait(timeout=5)
            try:
                return (
                    self.reserve(record)
                    if cutover
                    else self.transition(record, State.CANCEL_REQUESTED)
                )
            except MemoryRevectorizationValidationError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(run, choice) for choice in (True, False)]
            winners = [future.result(timeout=10) for future in futures]
        self.assertEqual(sum(item is not None for item in winners), 1)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            stored = session.memory_authorizations.get(record.job_id)
        self.assertEqual(stored, next(item for item in winners if item is not None))

    def test_foreign_session_participant_is_rejected(self):
        with self.provider.session() as owner, self.provider.session() as foreign:
            owner.memory_authorizations = foreign.memory_authorizations
            with self.assertRaises(TransactionScopeError), owner.transaction():
                self.fail("foreign participant must prevent transaction admission")


class SQLiteSelectedMemoryAuthorizationTests(SelectedAuthorizationContract, unittest.TestCase):
    setUp = storage.SQLiteConversationStorageTests.setUp
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedMemoryAuthorizationTests(SelectedAuthorizationContract, unittest.TestCase):
    setUp = storage.PostgreSQLConversationStorageTests.setUp
    reopen = storage.PostgreSQLConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLMemoryGuardTests(unittest.TestCase):
    """Native constraints reject corrupt custody even without application validation."""

    setUp = storage.PostgreSQLConversationStorageTests.setUp
    reopen = storage.PostgreSQLConversationStorageTests.reopen
    create = SelectedAuthorizationContract.create
    acquire = SelectedAuthorizationContract.acquire
    settings = SelectedAuthorizationContract.settings
    reserve = SelectedAuthorizationContract.reserve
    transition = SelectedAuthorizationContract.transition

    def reject(self, statement, values=()):
        from psycopg import IntegrityError
        from psycopg.errors import GeneratedAlways

        from branespace.data_layer.postgresql.database.connection import open_connection

        with (
            open_connection(self.destination) as connection,
            self.assertRaises((IntegrityError, GeneratedAlways)),
        ):
            connection.execute(statement, values)

    def test_identity_deletion_and_lifecycle_rewrites_are_rejected(self):
        record = self.create()
        for assignment in (
            "provider_id='different'",
            "authorization_digest='sha256:' || repeat('b',64)",
            "authorization_json='{}'",
            "creation_order=creation_order+1",
            "created_at='later'",
            "acquisition_generation=2, last_acquired_at='later'",
            "state='cancel_requested'",
            "cancel_requested_at='later'",
            "state='cutover_reserved', cutover_reserved_at='later'",
        ):
            with self.subTest(assignment=assignment):
                self.reject(
                    "UPDATE memory_revectorization_job_authorizations SET "
                    + assignment
                    + " WHERE job_id=%s",
                    (record.job_id,),
                )
        self.reject(
            "DELETE FROM memory_revectorization_job_authorizations WHERE job_id=%s",
            (record.job_id,),
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.memory_authorizations.get(record.job_id), record)

    def test_job_identity_and_terminal_state_cannot_bypass_authorization(self):
        record = self.create()
        for assignment in ("job_type='different'", "payload_json='{}'", "state='completed'"):
            with self.subTest(assignment=assignment):
                self.reject("UPDATE jobs SET " + assignment + " WHERE id=%s", (record.job_id,))
        self.reject(
            "INSERT INTO jobs (id,job_type,payload_json,state,created_at,updated_at) "
            "SELECT 'terminal-forgery',job_type,payload_json,'completed',created_at,updated_at "
            "FROM jobs WHERE id=%s",
            (record.job_id,),
        )
        self.transition(record, State.INVALIDATED)
        self.reject(
            "UPDATE memory_revectorization_job_authorizations "
            "SET acquisition_generation=1,last_acquired_at='later' WHERE job_id=%s",
            (record.job_id,),
        )
        self.reject(
            "UPDATE memory_revectorization_job_authorizations "
            "SET state='active',invalidated_at=NULL WHERE job_id=%s",
            (record.job_id,),
        )

    def test_insert_requires_the_exact_job_and_complete_authorization(self):
        import json

        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        record = self.create()
        with open_connection(self.destination) as connection:
            original = dict(
                connection.execute(
                    "SELECT * FROM memory_revectorization_job_authorizations WHERE job_id=%s",
                    (record.job_id,),
                ).fetchone()
            )
        self.transition(record, State.INVALIDATED)
        cases = ("provider-mismatch", "missing-binding-digest", "null-binding-digest", "non-active")
        for case in cases:
            with self.subTest(case=case):
                parts = _parts(
                    provider_id="different.provider"
                    if case == "provider-mismatch"
                    else record.provider_id
                )
                with self.provider.session() as session, session.transaction():
                    job = session.runtime.create_job(
                        job_type=MEMORY_REVECTORIZE_JOB_TYPE, payload=parts.metadata.payload
                    )
                forged = dict(original)
                del forged["creation_order"]
                forged["job_id"] = job.id
                payload = json.loads(forged["authorization_json"])
                payload["job_id"] = job.id
                if case == "missing-binding-digest":
                    del payload["binding"]["digest"]
                if case == "null-binding-digest":
                    payload["binding"]["digest"] = None
                if case == "non-active":
                    forged.update(state="cancel_requested", cancel_requested_at=LATER)
                forged["authorization_json"] = json.dumps(payload)
                statement = sql.SQL(
                    "INSERT INTO memory_revectorization_job_authorizations ({}) VALUES ({})"
                ).format(
                    sql.SQL(",").join(map(sql.Identifier, forged)),
                    sql.SQL(",").join(sql.Placeholder() for _ in forged),
                )
                self.reject(statement, tuple(forged.values()))

    def test_cutover_blocks_settings_move_delete_and_revision_replacement(self):
        record = self.acquire(self.create())
        self.settings(record.provider_plugin_id, "settings-revision-7")
        reserved = self.reserve(record)
        for statement in (
            "DELETE FROM settings WHERE scope_type='plugin' AND scope_id=%s",
            "UPDATE settings SET scope_id='different' WHERE scope_type='plugin' AND scope_id=%s",
            "UPDATE settings SET key='different' WHERE scope_type='plugin' AND scope_id=%s",
            "UPDATE settings SET value_json='{}' WHERE scope_type='plugin' AND scope_id=%s",
        ):
            with self.subTest(statement=statement):
                self.reject(statement, (record.provider_plugin_id,))
        self.transition(reserved, State.INVALIDATED)
        self.settings(record.provider_plugin_id, "new-revision")
