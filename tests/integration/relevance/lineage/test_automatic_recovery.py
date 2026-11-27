"""Durable automatic recovery allowance in disposable selected databases."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.data_layer.common.relevance.commands.automatic_recovery import (
    ACTOR,
    CLAIMED,
    SOURCE,
    claim_queries,
    require_automatic_recovery_claim,
    validate_abandonment_claim,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionJobAuthorization,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionCoverageState as Coverage,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind as Kind,
)
from branespace.kernel.ports.relevance.projection_current import ProjectionOperationCurrentRequest
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.relevance.maintenance._fixtures import NOW, metadata
from tests.integration.relevance.performance.test_native_operation_current import freeze_operation
from tests.integration.relevance.storage import fixture
from tests.integration.relevance.storage.test_projection_journal import ProjectionJournalContract
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED

DIGEST = "sha256:" + "a" * 64


class AutomaticRecoveryContract:
    def create(self, generation=1, *, source=None, **changes):
        selected = metadata(
            generation, source_plugin_id=source or "test.recovery.a" + uuid4().hex, **changes
        )
        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
            job = session.runtime.create_job(
                job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE, payload=selected.payload
            )
            store = session.relevance_projections
            record = store.create(
                scope=scope,
                authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                    job_id=job.id, metadata=selected
                ),
                target_corpus_revision=2,
                now=NOW,
            )
            record = store.acquire(
                job_id=job.id,
                authorization_digest=record.authorization_digest,
                expected_lifecycle_state=record.lifecycle_state,
                expected_acquisition_generation=record.acquisition_generation,
                now=NOW,
            )
            return ProjectionJournalContract.open_operation(self, store, record, Kind.APPLY)

    def claim(self, record):
        with self.provider.session() as session, session.transaction() as scope:
            return session.relevance_projections.claim_automatic_recovery(
                scope=scope, record=record
            )

    def abandon(self, record, claim_id=None):
        with self.provider.session() as session, session.transaction() as scope:
            return session.relevance_projections.append_abandonment(
                scope=scope,
                record=record,
                failure_id=str(uuid4()),
                failure_revision=1,
                request_digest=DIGEST,
                provider_receipt_digest=DIGEST,
                provider_runtime_artifact_digest=DIGEST,
                automatic_recovery_claim_id=claim_id,
            )

    def promote(self, record):
        with self.provider.session() as session, session.transaction() as scope:
            store = session.relevance_projections
            for kind in (Kind.APPLY, Kind.FINALIZE):
                if kind is Kind.FINALIZE:
                    record = ProjectionJournalContract.open_operation(self, store, record, kind)
                operation = record.inflight_operation
                record = store.advance_checkpoint(
                    job_id=record.job_id,
                    authorization_digest=record.authorization_digest,
                    expected_acquisition_generation=record.acquisition_generation,
                    expected_checkpoint_revision=record.checkpoint.revision,
                    expected_target_revision=record.checkpoint.target_revision,
                    operation_id=operation.operation_id,
                    operation_kind=operation.operation_kind,
                    batch_digest=operation.batch_digest,
                    indexed_through_revision=2,
                    coverage=Coverage.COMPLETE,
                    ranking_descriptor=record.ranking_descriptor,
                    provider_receipt_digest=DIGEST,
                    now=NOW,
                )
            for method in (store.reserve_promotion, store.promote):
                record = method(
                    job_id=record.job_id,
                    authorization_digest=record.authorization_digest,
                    expected_acquisition_generation=record.acquisition_generation,
                    expected_checkpoint_revision=record.checkpoint.revision,
                    expected_target_revision=record.checkpoint.target_revision,
                    now=NOW,
                )
            jobs = RuntimeService(
                runtime=session.runtime, events=session.events, transactions=session.transactions
            )
            for state in ("running", "completed"):
                jobs.transition_job_in_current_transaction(
                    scope=scope, job_id=record.job_id, state=state, actor_id="fixture"
                )
            return record

    def test_claim_is_durable_and_abandonment_preserves_unknown(self):
        record = freeze_operation(self.provider, self.create())
        claim, fresh = self.claim(record)
        self.assertTrue(fresh)
        self.assertEqual(self.claim(record), (claim, False))
        event = self.abandon(record, claim.id)
        self.assertEqual(event.actor_id, ACTOR)
        self.assertEqual(event.payload["automatic_recovery_claim_id"], claim.id)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertTrue(session.relevance_projections.automatic_recovery_available(record))
            self.assertEqual(session.relevance_projections.get(record.job_id), record)
            self.assertEqual(session.relevance_projections.read_abandonment(record), event)
        request = ProjectionOperationCurrentRequest(record, "abandon_generation")
        reader = self.provider.preparation_reader()
        try:
            history = reader.observe_current().history
        finally:
            reader.close()
        with self.provider.projection_operation_session(
            request, readonly=True, expected_history=history
        ) as (_, _, observation):
            self.assertEqual(observation.read().abandoned, event)

    def test_source_budget_survives_provider_release_change_until_promotion(self):
        first = freeze_operation(self.provider, self.create())
        source = first.authorization.payload["source_plugin_id"]
        claim, _ = self.claim(first)
        self.abandon(first, claim.id)
        second = freeze_operation(
            self.provider,
            self.create(2, source=source, runtime_character="4", provider_id="another.provider"),
        )
        self.assertEqual(self.claim(second), (None, False))
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertFalse(session.relevance_projections.automatic_recovery_available(second))
        self.abandon(second)  # Explicit recovery remains available.
        self.promote(self.create(3, source=source))
        third = freeze_operation(self.provider, self.create(4, source=source))
        next_claim, fresh = self.claim(third)
        self.assertTrue(fresh)
        self.assertNotEqual(next_claim.id, claim.id)
        self.assertIsNotNone(next_claim.payload["promotion_event_id"])

    def test_claim_rolls_back_and_requires_exact_frozen_record(self):
        active = self.create()
        with self.assertRaises(ValueError):
            self.claim(active)
        record = freeze_operation(self.provider, active)
        with (
            self.assertRaisesRegex(RuntimeError, "rollback"),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            session.relevance_projections.claim_automatic_recovery(scope=scope, record=record)
            raise RuntimeError("rollback")
        claim, fresh = self.claim(record)
        self.assertTrue(fresh)
        other = freeze_operation(self.provider, self.create())
        with self.assertRaises(ValueError):
            self.abandon(other, claim.id)
        with self.assertRaises(ValueError):
            self.abandon(record, str(uuid4()))

    def test_duplicate_or_foreign_claim_evidence_is_rejected(self):
        record = freeze_operation(self.provider, self.create())
        claim, _ = self.claim(record)
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type=CLAIMED, actor_id=ACTOR, source=SOURCE, payload=dict(claim.payload)
            )
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.claim(record)

    def test_claim_cannot_borrow_another_operation_or_event_owner(self):
        for change in ({"operation_digest": "sha256:" + "b" * 64}, {"foreign_owner": True}):
            with self.subTest(change=change):
                record = freeze_operation(self.provider, self.create())
                claim, _ = self.claim(record)
                payload = dict(claim.payload)
                if "operation_digest" in change:
                    payload.update(change)
                with self.provider.session() as session, session.transaction():
                    fake = session.events.append(
                        event_type=CLAIMED,
                        actor_id=ACTOR,
                        source="foreign.owner" if "foreign_owner" in change else SOURCE,
                        payload=payload,
                    )
                with self.assertRaises(ValueError):
                    self.abandon(record, fake.id)

    def test_distinct_source_coordinates_have_independent_allowances(self):
        source = "test.recovery.a" + uuid4().hex
        first = freeze_operation(
            self.provider,
            self.create(
                source=source, source_authority_id="authority/local", source_corpus_id="corpus/Café"
            ),
        )
        self.claim(first)
        for authority, corpus in (
            ("authority/local", "corpus/café"),
            ("authority/other", "corpus/Café"),
            ("authority/local", "corpus/Cafe\u0301"),
        ):
            with self.subTest(authority=authority, corpus=corpus):
                other = freeze_operation(
                    self.provider,
                    self.create(
                        source=source, source_authority_id=authority, source_corpus_id=corpus
                    ),
                )
                self.assertTrue(self.claim(other)[1])

    def test_older_promotions_duplicate_terminal_cannot_reset_current_budget(self):
        first = self.promote(self.create())
        source = first.authorization.payload["source_plugin_id"]
        self.promote(self.create(2, source=source))
        failed = freeze_operation(self.provider, self.create(3, source=source))
        self.claim(failed)
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type="kernel.job.state_changed",
                actor_id="fixture",
                source="kernel.runtime",
                payload={"job_id": first.job_id, "from_state": "running", "to_state": "completed"},
            )
        with self.assertRaisesRegex(ValueError, "duplicate terminal"):
            self.claim(failed)

    def test_old_epoch_claim_duplicates_cannot_hide_consumed_current_budget(self):
        first = self.promote(self.create())
        source = first.authorization.payload["source_plugin_id"]
        failed = freeze_operation(self.provider, self.create(2, source=source))
        old_claim, _ = self.claim(failed)
        self.abandon(failed, old_claim.id)
        self.promote(self.create(3, source=source))
        failed = freeze_operation(self.provider, self.create(4, source=source))
        current_claim, _ = self.claim(failed)
        self.abandon(failed, current_claim.id)
        next_failed = freeze_operation(self.provider, self.create(5, source=source))
        with self.provider.session() as session, session.transaction():
            for _ in range(2):
                session.events.append(
                    event_type=CLAIMED,
                    actor_id=ACTOR,
                    source=SOURCE,
                    payload=dict(old_claim.payload),
                )
        self.assertEqual(self.claim(next_failed), (None, False))

    def test_retirement_cannot_precede_or_omit_its_automatic_claim(self):
        record = freeze_operation(self.provider, self.create())
        claim, _ = self.claim(record)
        abandoned = self.abandon(record, claim.id)
        for proof in (
            None,
            replace(claim, sequence=abandoned.sequence),
            replace(claim, sequence=abandoned.sequence + 1),
        ):
            with self.subTest(proof=proof), self.assertRaises(ValueError):
                validate_abandonment_claim(abandoned, record, proof)

    def test_claim_cannot_precede_its_promotion_proof(self):
        promoted = self.promote(self.create())
        record = freeze_operation(
            self.provider, self.create(2, source=promoted.authorization.payload["source_plugin_id"])
        )
        claim, _ = self.claim(record)
        with self.provider.session(readonly=True) as session, session.read_snapshot():

            def event(identity):
                result = session.events.get_event(identity)
                return (
                    replace(result, sequence=claim.sequence + 1)
                    if identity == claim.payload["promotion_event_id"]
                    else result
                )

            dialect = session.relevance_projections.__class__.__module__.split(".")[2]
            with (
                patch(
                    "branespace.data_layer.common.relevance.commands.automatic_recovery._events",
                    return_value=SimpleNamespace(get_event=event),
                ),
                self.assertRaisesRegex(ValueError, "predates"),
            ):
                require_automatic_recovery_claim(
                    session.relevance_projections, dialect=dialect, record=record, claim_id=claim.id
                )


class SQLiteAutomaticRecoveryTests(
    AutomaticRecoveryContract, fixture.SQLiteVectorFixture, unittest.TestCase
):
    def test_threaded_claim_race_has_one_dispatch_winner(self):
        record = freeze_operation(self.provider, self.create())
        barrier = Barrier(2)

        def claim():
            barrier.wait(timeout=5)
            return self.claim(record)

        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = [workers.submit(claim) for _ in range(2)]
            results = [future.result(timeout=10) for future in futures]
        self.assertEqual(sorted(fresh for _, fresh in results), [False, True])
        self.assertEqual(results[0][0], results[1][0])

    def test_claim_reads_use_source_and_job_indexes(self):
        record = freeze_operation(self.provider, self.create())
        values = {
            key: record.authorization.payload[key]
            for key in ("source_authority_id", "source_corpus_id", "source_plugin_id")
        }
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            plans = [
                session._connection.execute(
                    "EXPLAIN QUERY PLAN " + sql,
                    values
                    | {
                        "claim_type": CLAIMED,
                        "promotion_event_id": None,
                        "claim_job_id": record.job_id,
                    },
                ).fetchall()
                for sql in claim_queries("sqlite")
            ]
        text = " ".join(str(tuple(row)) for plan in plans for row in plan)
        self.assertIn("relevance_host_projection_source_provider_generation_idx", text)
        self.assertIn("events_job_identity_idx", text)
        self.assertNotIn("SCAN events", text)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires disposable PostgreSQL",
)
class PostgreSQLAutomaticRecoveryTests(AutomaticRecoveryContract, fixture.PostgreSQLVectorFixture):
    pass


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLAutomaticRecoveryTests(
    AutomaticRecoveryContract, fixture.MySQLVectorFixture, unittest.TestCase
):
    pass


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleAutomaticRecoveryTests(
    AutomaticRecoveryContract, fixture.IsolatedOracleVectorFixture, unittest.TestCase
):
    pass


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerAutomaticRecoveryTests(
    AutomaticRecoveryContract, fixture.SQLServerVectorFixture, unittest.TestCase
):
    pass
