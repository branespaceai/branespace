"""Real selected-DB Memory Job authority and recoverable operator-only DDL."""

import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.memory.revectorization_jobs import MemoryRevectorizeJobAuthorization
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState as State,
)
from branespace.kernel.domain.substrate.storage import CoreStorageRevision, CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.memory.corpus import (
    MemoryCorpusOwner,
    MemoryCorpusStorageError,
    MemoryForgetAction,
)
from branespace.kernel.ports.memory.native_vector_layouts import MemoryNativeVectorLayoutRequest
from tests.integration.memory.provider_database.test_selected_corpus import MemoryCorpusContract
from tests.integration.relevance.storage.fixture import OracleVectorFixture
from tests.support.memory.revectorization.authorization import NOW, _parts
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED

if ORACLE_AVAILABLE:
    from branespace.data_layer.common.memory_corpus.store import SelectedMemoryCorpusStore
    from branespace.data_layer.oracle.agents.memory.native_layout import (
        create_layout_sql,
        inspect_layout,
        layout_name,
    )
    from branespace.data_layer.oracle.agents.memory.native_provisioning import (
        OracleMemoryNativeVectorLayoutProvisioner,
    )
    from branespace.data_layer.oracle.database.connection import open_connection
    from branespace.data_layer.oracle.database.statements import execute, row, rows
    from branespace.data_layer.oracle.models import native_vector_provisioning as steps


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleMemoryNativeProvisioningTests(OracleVectorFixture, unittest.TestCase):
    facts = MemoryCorpusContract.facts
    publish = MemoryCorpusContract.publish

    def setUp(self):
        super().setUp()
        self.revision = CoreStorageRevision(
            self.initialization_identity, 1, "2" * 64, self.initialization_identity.bootstrap_digest
        )
        self.provisioner = OracleMemoryNativeVectorLayoutProvisioner(
            self.owner, self.runtime, self.revision
        )

    def prepared_request(self, *, dimensions=768, pin=None, empty=False):
        facts = self.facts(
            dimensions=3, owner=MemoryCorpusOwner("test.memory.p" + uuid4().hex, "scope")
        )
        self.publish(facts)
        owner, _, source, items = facts
        if empty:
            with self.provider.session() as session, session.transaction() as scope:
                for item in items:
                    session.memory_corpus.record_forget(
                        owner=owner,
                        action=MemoryForgetAction(str(uuid4()), item.memory_id, item.revision),
                        outcome="forgotten",
                        scope=scope,
                    )
        target = replace(
            self.facts(dimensions=dimensions)[2],
            desired_settings_revision="settings-revision-7",
            generation_pin=pin or str(uuid4()),
        )
        parts = _parts(
            provider_id=owner.plugin_id + ".revectorize",
            provider_plugin_id=owner.plugin_id,
            memory_scope_id=owner.memory_scope_id,
            source_space=source.vector_space,
            target_space=target.vector_space,
        )
        with self.provider.session() as session, session.transaction() as scope:
            job = session.runtime.create_job(
                job_type="memory.revectorize.v1", payload=parts.metadata.payload
            )
            authorization = MemoryRevectorizeJobAuthorization.from_parts(
                job_id=job.id,
                job_metadata=parts.metadata,
                binding=parts.binding,
                authority_scope=parts.scope,
            )
            session.memory_authorizations.create(authorization=authorization, now=NOW)
            acquired = session.memory_authorizations.acquire(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_state=State.ACTIVE,
                now=NOW,
            )
            rebuild = session.memory_corpus.begin_rebuild(
                owner=owner,
                job_id=job.id,
                source_generation_pin=source.generation_pin,
                target=target,
                scope=scope,
            )
        request = MemoryNativeVectorLayoutRequest(
            job.id, authorization.digest, acquired.acquisition_generation, target.generation_pin
        )
        return request, owner, rebuild

    def retained(self, request):
        with open_connection(self.owner) as connection:
            return rows(
                connection,
                "SELECT step,intent_event_id,completion_event_id "
                "FROM memory_native_vector_steps WHERE job_id=:id ORDER BY step",
                {"id": request.job_id},
            )

    def test_dimensions_exact_owner_and_generation_are_native_and_reinspectable(self):
        for dimensions, pin in ((768, "synthetic ' pin"), (1536, None)):
            with self.subTest(dimensions=dimensions):
                request, owner, rebuild = self.prepared_request(dimensions=dimensions, pin=pin)
                receipt = self.provisioner.prepare_rebuild_layout(request)
                with patch.object(steps, "execute", side_effect=AssertionError("DDL repeated")):
                    self.assertEqual(self.provisioner.prepare_rebuild_layout(request), receipt)
                with open_connection(self.owner) as connection:
                    self.assertTrue(
                        inspect_layout(
                            connection, request, SelectedMemoryCorpusStore._key(owner), rebuild
                        )
                    )
                self.assertEqual(len(self.retained(request)), 2)
                self.assertTrue(all(step["completion_event_id"] for step in self.retained(request)))
                with self.provider.session(readonly=True) as session, session.read_snapshot():
                    self.assertEqual(
                        session.memory_corpus.snapshot(owner=owner).generation, rebuild.source
                    )
                    event = session.events.get_event(receipt.completion_event_id)
                    self.assertEqual(
                        event.payload["vector_space"], rebuild.target.vector_space.payload
                    )
                    self.assertEqual(event.payload["generation_pin"], rebuild.target.generation_pin)
                with open_connection(self.runtime) as connection:
                    with self.assertRaises(self.native_error):
                        execute(
                            connection, f'CREATE TABLE "NO_{uuid4().hex[:16].upper()}" (id NUMBER)'
                        )
                    with self.assertRaises(self.native_error):
                        execute(
                            connection,
                            "UPDATE memory_native_vector_layouts SET request_digest=:digest WHERE job_id=:id",
                            {"digest": "sha256:" + "f" * 64, "id": request.job_id},
                        )

    def test_stale_acquisition_wrong_authority_or_target_cannot_enter_ddl(self):
        request, _, _ = self.prepared_request()
        for invalid in (
            replace(request, acquisition_generation=2),
            replace(request, authorization_digest="sha256:" + "f" * 64),
            replace(request, target_generation_pin="wrong"),
        ):
            with (
                self.subTest(request=invalid),
                patch.object(steps, "execute", side_effect=AssertionError("DDL entered")),
                self.assertRaises(CoreStorageUnavailable),
            ):
                self.provisioner.prepare_rebuild_layout(invalid)
        self.assertFalse(self.retained(request))

    def test_cancellation_prevents_further_preparation(self):
        request, _, _ = self.prepared_request()
        with self.provider.session() as session, session.transaction():
            session.memory_authorizations.transition(
                job_id=request.job_id,
                authorization_digest=request.authorization_digest,
                expected_state=State.ACTIVE,
                expected_acquisition_generation=request.acquisition_generation,
                state=State.CANCEL_REQUESTED,
                now=NOW,
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.provisioner.prepare_rebuild_layout(request)
        self.assertFalse(self.retained(request))

    def lose_ack(self, request, prefix):
        def lose(connection, statement):
            result = execute(connection, statement)
            if statement.startswith(prefix):
                raise TimeoutError("synthetic lost acknowledgement")
            return result

        with (
            patch.object(steps, "execute", side_effect=lose),
            self.assertRaises((TimeoutError, ConversationStorageError)),
        ):
            self.provisioner.prepare_rebuild_layout(request)

    def test_lost_table_acknowledgement_reconciles_only_the_exact_catalog(self):
        request, _, _ = self.prepared_request()
        self.lose_ack(request, "CREATE TABLE")
        self.assertIsNone(self.retained(request)[0]["completion_event_id"])
        statements = []

        def capture(connection, statement):
            statements.append(statement)
            return execute(connection, statement)

        with patch.object(steps, "execute", side_effect=capture):
            self.provisioner.prepare_rebuild_layout(request)
        self.assertEqual(len(statements), 1)
        self.assertTrue(statements[0].startswith("GRANT "))

    def test_lost_grant_acknowledgement_reconciles_without_ddl(self):
        request, _, _ = self.prepared_request()
        self.lose_ack(request, "GRANT ")
        with patch.object(steps, "execute", side_effect=AssertionError("DDL repeated")):
            self.provisioner.prepare_rebuild_layout(request)

    def test_absent_object_after_intent_is_unresolved_and_never_replayed(self):
        request, _, _ = self.prepared_request()
        with (
            patch.object(steps, "execute", side_effect=TimeoutError("synthetic timeout")),
            self.assertRaises((TimeoutError, ConversationStorageError)),
        ):
            self.provisioner.prepare_rebuild_layout(request)
        with (
            patch.object(steps, "execute", side_effect=AssertionError("DDL repeated")),
            self.assertRaisesRegex(CoreStorageUnavailable, "outcome is unresolved"),
        ):
            self.provisioner.prepare_rebuild_layout(request)
        self.assertIsNone(self.retained(request)[0]["completion_event_id"])

    def test_unowned_object_and_changed_foreign_key_are_not_adopted(self):
        for retained in (False, True):
            with self.subTest(retained=retained):
                request, owner, rebuild = self.prepared_request()
                if retained:
                    self.lose_ack(request, "CREATE TABLE")
                with open_connection(self.owner) as connection:
                    if retained:
                        execute(
                            connection,
                            f'ALTER TABLE "{layout_name(request.job_id)}" '
                            f'DROP CONSTRAINT "{layout_name(request.job_id)}_F"',
                        )
                    else:
                        execute(
                            connection,
                            create_layout_sql(
                                request, SelectedMemoryCorpusStore._key(owner), rebuild
                            ),
                        )
                with self.assertRaises(CoreStorageUnavailable):
                    self.provisioner.prepare_rebuild_layout(request)

    def test_existing_shadow_vectors_refuse_late_layout_preparation(self):
        import struct

        request, owner, rebuild = self.prepared_request(dimensions=4)
        with self.provider.session() as session, session.transaction() as scope:
            page = session.memory_corpus.read_rebuild_page(
                owner=owner, expected=rebuild, scope=scope
            )
            session.memory_corpus.commit_rebuild_page(
                owner=owner,
                expected=rebuild,
                page=page,
                vectors=tuple(struct.pack("<4f", 1, 0, 0, 0) for _ in page),
                scope=scope,
            )
        with self.assertRaisesRegex(CoreStorageUnavailable, "precede shadow publication"):
            self.provisioner.prepare_rebuild_layout(request)
        self.assertFalse(self.retained(request))

    def commit_vectors(self, request, owner, rebuild):
        import struct

        dimensions = rebuild.target.vector_space.dimensions
        raw = struct.pack(f"<{dimensions}f", 1, *([0] * (dimensions - 1)))
        with self.provider.session() as session, session.transaction() as scope:
            page = session.memory_corpus.read_rebuild_page(
                owner=owner, expected=rebuild, scope=scope
            )
            return session.memory_corpus.commit_rebuild_page(
                owner=owner,
                expected=rebuild,
                page=page,
                vectors=tuple(raw for _ in page),
                scope=scope,
            )

    def vector_counts(self, request, owner):
        key = SelectedMemoryCorpusStore._key(owner)
        with open_connection(self.runtime) as connection:
            base = row(
                connection,
                "SELECT COUNT(*) AS total FROM memory_corpus_vectors "
                "WHERE scope_key=:key AND generation_pin=:pin",
                {"key": key, "pin": request.target_generation_pin},
            )["total"]
            native = row(
                connection, f'SELECT COUNT(*) AS total FROM "{layout_name(request.job_id)}"'
            )["total"]
        return base, native

    def test_native_publication_rollback_and_subsequent_retention_remain_atomic(self):
        import struct

        request, owner, rebuild = self.prepared_request(dimensions=4)
        self.provisioner.prepare_rebuild_layout(request)
        with (
            self.assertRaisesRegex(RuntimeError, "synthetic rollback"),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            page = session.memory_corpus.read_rebuild_page(
                owner=owner, expected=rebuild, scope=scope
            )
            session.memory_corpus.commit_rebuild_page(
                owner=owner,
                expected=rebuild,
                page=page,
                vectors=tuple(struct.pack("<4f", 1, 0, 0, 0) for _ in page),
                scope=scope,
            )
            raise RuntimeError("synthetic rollback")
        self.assertEqual(self.vector_counts(request, owner), (0, 0))
        rebuild = self.commit_vectors(request, owner, rebuild)
        self.assertEqual(self.vector_counts(request, owner), (2, 2))
        # Preparation remains inspectable after atomic publication, without DDL.
        with patch.object(steps, "execute", side_effect=AssertionError("DDL repeated")):
            self.provisioner.prepare_rebuild_layout(request)
        with self.provider.session() as session, session.transaction() as scope:
            ready = session.memory_corpus.ready_rebuild(owner=owner, expected=rebuild, scope=scope)
            self.assertEqual(ready.state, "ready")
        self.provisioner.build_rebuild_index(request)
        with self.provider.session() as session, session.transaction() as scope:
            session.memory_corpus.promote_rebuild(owner=owner, job_id=request.job_id, scope=scope)
        facts = self.facts(dimensions=4, owner=owner, generation=rebuild.target, count=1)
        self.publish(facts, expected_pin=rebuild.target.generation_pin)
        self.assertEqual(self.vector_counts(request, owner), (3, 3))

    def test_unsettled_grant_blocks_corpus_commit_without_advancing_checkpoint(self):
        request, owner, rebuild = self.prepared_request(dimensions=4)
        self.lose_ack(request, "GRANT ")
        with self.assertRaises((MemoryCorpusStorageError, ConversationStorageError)):
            self.commit_vectors(request, owner, rebuild)
        self.assertEqual(self.vector_counts(request, owner), (0, 0))
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.memory_corpus.read_rebuild(owner=owner, job_id=request.job_id), rebuild
            )
        self.provisioner.prepare_rebuild_layout(request)
        self.commit_vectors(request, owner, rebuild)
        self.assertEqual(self.vector_counts(request, owner), (2, 2))

    def test_foreign_generation_cannot_populate_same_width_layout(self):
        first, owner, rebuild = self.prepared_request(dimensions=4)
        second, other, other_build = self.prepared_request(dimensions=4)
        self.provisioner.prepare_rebuild_layout(first)
        self.provisioner.prepare_rebuild_layout(second)
        self.commit_vectors(second, other, other_build)
        with open_connection(self.runtime) as connection:
            with self.assertRaises(self.native_error):
                execute(
                    connection,
                    f'INSERT INTO "{layout_name(first.job_id)}" '
                    f'SELECT * FROM "{layout_name(second.job_id)}"',
                )
            connection.rollback()
        self.assertEqual(self.vector_counts(first, owner), (0, 0))

    def test_reacquisition_reconciles_same_intent_but_refuses_the_stale_attempt(self):
        request, _, _ = self.prepared_request()
        self.lose_ack(request, "CREATE TABLE")
        with self.provider.session() as session, session.transaction():
            acquired = session.memory_authorizations.acquire(
                job_id=request.job_id,
                authorization_digest=request.authorization_digest,
                expected_state=State.ACTIVE,
                now=NOW,
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.provisioner.prepare_rebuild_layout(request)
        renewed = replace(request, acquisition_generation=acquired.acquisition_generation)
        receipt = self.provisioner.prepare_rebuild_layout(renewed)
        self.assertEqual(len(self.retained(renewed)), 2)
        with patch.object(steps, "execute", side_effect=AssertionError("DDL repeated")):
            self.assertEqual(self.provisioner.prepare_rebuild_layout(renewed), receipt)

    def test_wrong_selected_store_identity_refuses_before_intent(self):
        request, _, _ = self.prepared_request()
        wrong = replace(
            self.revision, identity=replace(self.revision.identity, store_id=str(uuid4()))
        )
        provisioner = OracleMemoryNativeVectorLayoutProvisioner(self.owner, self.runtime, wrong)
        with self.assertRaises(CoreStorageUnavailable):
            provisioner.prepare_rebuild_layout(request)
        self.assertFalse(self.retained(request))

    def test_late_mirror_failure_rolls_back_savepoint_even_when_caller_catches(self):
        import struct

        from branespace.data_layer.oracle.agents.memory import native_publication

        request, owner, rebuild = self.prepared_request(dimensions=4)
        self.provisioner.prepare_rebuild_layout(request)
        original = native_publication.execute
        copied = 0

        def fail_second(connection, statement, bindings):
            nonlocal copied
            result = original(connection, statement, bindings)
            copied += 1
            if copied == 2:
                raise RuntimeError("synthetic late copy failure")
            return result

        with self.provider.session() as session, session.transaction() as scope:
            page = session.memory_corpus.read_rebuild_page(
                owner=owner, expected=rebuild, scope=scope
            )
            with (
                patch.object(native_publication, "execute", side_effect=fail_second),
                self.assertRaisesRegex(RuntimeError, "late copy failure"),
            ):
                session.memory_corpus.commit_rebuild_page(
                    owner=owner,
                    expected=rebuild,
                    page=page,
                    vectors=tuple(struct.pack("<4f", 1, 0, 0, 0) for _ in page),
                    scope=scope,
                )
            self.assertEqual(
                session.memory_corpus.read_rebuild(owner=owner, job_id=request.job_id), rebuild
            )
        self.assertEqual(copied, 2)
        self.assertEqual(self.vector_counts(request, owner), (0, 0))
        self.commit_vectors(request, owner, rebuild)
        self.assertEqual(self.vector_counts(request, owner), (2, 2))

    def ready_index_request(self, *, empty=False):
        request, owner, rebuild = self.prepared_request(dimensions=4, empty=empty)
        self.provisioner.prepare_rebuild_layout(request)
        if not empty:
            rebuild = self.commit_vectors(request, owner, rebuild)
        with self.provider.session() as session, session.transaction() as scope:
            ready = session.memory_corpus.ready_rebuild(owner=owner, expected=rebuild, scope=scope)
        return request, owner, ready

    def test_index_requires_complete_shadow_and_settled_receipt_before_promotion(self):
        request, owner, rebuild = self.prepared_request(dimensions=4)
        self.provisioner.prepare_rebuild_layout(request)
        with self.assertRaises(CoreStorageUnavailable):
            self.provisioner.build_rebuild_index(request)
        rebuilt = self.commit_vectors(request, owner, rebuild)
        with self.provider.session() as session, session.transaction() as scope:
            session.memory_corpus.ready_rebuild(owner=owner, expected=rebuilt, scope=scope)
            with self.assertRaises(MemoryCorpusStorageError):
                session.memory_corpus.promote_rebuild(
                    owner=owner, job_id=request.job_id, scope=scope
                )
            self.assertEqual(session.memory_corpus.snapshot(owner=owner).generation, rebuild.source)
        receipt = self.provisioner.build_rebuild_index(request)
        with patch.object(steps, "execute", side_effect=AssertionError("index DDL repeated")):
            self.assertEqual(self.provisioner.build_rebuild_index(request), receipt)
        with self.provider.session() as session, session.transaction() as scope:
            session.memory_corpus.promote_rebuild(owner=owner, job_id=request.job_id, scope=scope)
            self.assertEqual(session.memory_corpus.snapshot(owner=owner).generation, rebuild.target)

    def test_missing_native_vector_blocks_index_without_entering_ddl(self):
        request, _owner, _ready = self.ready_index_request()
        with open_connection(self.owner) as connection:
            execute(connection, f'DELETE FROM "{layout_name(request.job_id)}"')
            connection.commit()
        with self.assertRaisesRegex(CoreStorageUnavailable, "coverage is incomplete"):
            self.provisioner.build_rebuild_index(request)
        self.assertNotIn("index", {step["step"] for step in self.retained(request)})

    def test_empty_index_normalization_survives_later_retention(self):
        from branespace.data_layer.oracle.agents.memory.native_indexes import inspect_index

        request, owner, ready = self.ready_index_request(empty=True)
        self.assertEqual(ready.checkpoint_sequence, 0)
        self.provisioner.build_rebuild_index(request)
        with self.provider.session() as session, session.transaction() as scope:
            session.memory_corpus.promote_rebuild(owner=owner, job_id=request.job_id, scope=scope)
        self.publish(
            self.facts(dimensions=4, owner=owner, generation=ready.target, count=1),
            expected_pin=ready.target.generation_pin,
        )
        self.assertEqual(self.vector_counts(request, owner), (1, 1))
        with open_connection(self.owner) as connection:
            self.assertTrue(
                inspect_index(connection, layout_name(request.job_id), empty_at_build=True)
            )
            with self.assertRaises(CoreStorageUnavailable):
                inspect_index(connection, layout_name(request.job_id), empty_at_build=False)

    def test_oracle_readiness_runs_before_index_settlement_and_reconciles_new_and_legacy_records(
        self,
    ):
        from branespace.data_layer.oracle.agents.memory import (
            native_provisioning as oracle_provisioning,
        )
        from branespace.kernel.ports.memory.native_vector_layouts import (
            MemoryNativeVectorOutcomeUnknown,
            MemoryNativeVectorPreconditionUnavailable,
            MemoryNativeVectorReadinessUnavailable,
        )

        # 1) New record: readiness failure keeps index step unsettled (completion_event_id IS NULL).
        request, owner, ready = self.ready_index_request()
        with (
            patch.object(
                oracle_provisioning,
                "require_readable_index",
                side_effect=MemoryNativeVectorReadinessUnavailable("synthetic readiness timeout"),
            ),
            self.assertRaises(MemoryNativeVectorReadinessUnavailable),
        ):
            self.provisioner.build_rebuild_index(request)

        journal_steps = {
            item.step: item for item in self.provisioner.inspect_rebuild_journal(request)
        }
        self.assertIn("index", journal_steps)
        self.assertIsNone(journal_steps["index"].completion_event_id)

        # Reconciling settles once with zero DDL when readability succeeds.
        with patch.object(steps, "execute", side_effect=AssertionError("DDL repeated")):
            reconciled = self.provisioner.reconcile_rebuild_step(request, step="index")
        self.assertEqual(reconciled.step, "index")
        self.assertIsNotNone(reconciled.completion_event_id)
        journal_after = {
            item.step: item for item in self.provisioner.inspect_rebuild_journal(request)
        }
        self.assertEqual(journal_after["index"].completion_event_id, reconciled.completion_event_id)

        # 2) Older already-settled record: rechecks readability under custody, reuses receipt
        # without duplicating settled.v1 events and with zero DDL.
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            settled_before = [
                e
                for e in session.events.list_events_by_type(
                    event_types=("kernel.storage.native_vector_layout.settled.v1",)
                )
                if e.payload.get("job_id") == request.job_id and e.payload.get("step") == "index"
            ]
        self.assertEqual(len(settled_before), 1)
        with (
            patch.object(steps, "execute", side_effect=AssertionError("DDL repeated")),
            patch.object(
                oracle_provisioning,
                "require_readable_index",
                side_effect=MemoryNativeVectorReadinessUnavailable("still unreadable"),
            ),
            self.assertRaises(MemoryNativeVectorReadinessUnavailable),
        ):
            self.provisioner.reconcile_rebuild_step(request, step="index")

        with patch.object(steps, "execute", side_effect=AssertionError("DDL repeated")):
            reused = self.provisioner.reconcile_rebuild_step(request, step="index")
            reused_build = self.provisioner.build_rebuild_index(request)
        self.assertEqual(reused.completion_event_id, reconciled.completion_event_id)
        self.assertEqual(reused_build.completion_event_id, reconciled.completion_event_id)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            settled_after = [
                e
                for e in session.events.list_events_by_type(
                    event_types=("kernel.storage.native_vector_layout.settled.v1",)
                )
                if e.payload.get("job_id") == request.job_id and e.payload.get("step") == "index"
            ]
        self.assertEqual(len(settled_after), 1)

        # 3) Missing intent refuses as PreconditionUnavailable; wrong definition after intent is OutcomeUnknown.
        req_pre, _, _ = self.ready_index_request()
        with (
            patch.object(steps, "execute", side_effect=AssertionError("DDL entered")),
            self.assertRaises(MemoryNativeVectorPreconditionUnavailable),
        ):
            self.provisioner.reconcile_rebuild_step(req_pre, step="index")

        req_bad, _, _ = self.ready_index_request()
        with (
            patch.object(steps, "execute", side_effect=TimeoutError("synthetic lost reply")),
            self.assertRaises(
                (TimeoutError, ConversationStorageError, MemoryNativeVectorOutcomeUnknown)
            ),
        ):
            self.provisioner.build_rebuild_index(req_bad)
        with open_connection(self.owner) as connection:
            execute(
                connection,
                f'CREATE INDEX "{layout_name(req_bad.job_id)}_A" '
                f'ON "{layout_name(req_bad.job_id)}" (memory_id)',
            )
        with (
            patch.object(steps, "execute", side_effect=AssertionError("DDL repeated")),
            self.assertRaises(MemoryNativeVectorOutcomeUnknown) as ctx,
        ):
            self.provisioner.reconcile_rebuild_step(req_bad, step="index")
        self.assertEqual(ctx.exception.reason, "mismatched")


class MemoryNativeVectorRequestTests(unittest.TestCase):
    def test_request_is_closed_and_rejects_missing_job_authority(self):
        valid = MemoryNativeVectorLayoutRequest(str(uuid4()), "sha256:" + "1" * 64, 1, "generation")
        for values in (
            {"job_id": "not-a-job"},
            {"authorization_digest": "no"},
            {"acquisition_generation": 0},
            {"acquisition_generation": True},
            {"target_generation_pin": ""},
            {"target_generation_pin": "bad\x00pin"},
        ):
            with self.subTest(values=values), self.assertRaises(CoreStorageUnavailable):
                replace(valid, **values)
