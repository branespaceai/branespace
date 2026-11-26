"""Real native ANN and record reads through revocable selected-generation views."""

import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.relevance.persistence.provider_query import (
    SelectedProjectionQueryController,
)
from branespace.kernel.ports.relevance.message_vectors import MessageVectorCandidate
from branespace.plugin_api.contracts.relevance.projection_storage_v1 import (
    ProjectionStorageUnavailable,
)
from tests.integration.relevance.storage import test_native_vector_query as native_queries
from tests.integration.relevance.storage.native_oracle_fixture import NativeOracleVectorFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED


class SQLiteLexicalQueryContextTests(unittest.TestCase):
    def bind(self):
        from tests.integration.relevance.runtime.test_selected_retrieval import (
            SQLiteSelectedRetrievalTests,
        )

        case = SQLiteSelectedRetrievalTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.prepare_index()
        parent = case.composition.maintenance_runtime.service.read_recovery_record(
            case.inspect_index(case.client)["job_id"]
        )
        with case.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(None)
            self.message_store_type = type(session.relevance_messages)

        @contextmanager
        def open_snapshot():
            with case.storage.session(readonly=True) as session, session.read_snapshot():
                yield SimpleNamespace(source=SimpleNamespace(session=session))

        controller = SelectedProjectionQueryController(
            operation=SimpleNamespace(
                deadline_unix_ms=int(time.time() * 1000) + 60_000,
                authority_id=parent.authorization.payload["source_authority_id"],
                authority_binding_digest="sha256:" + "a" * 64,
            ),
            record=parent,
            vector_space=case.maintenance_authorization.embedding_preplan.document_embedding_child.binding.vector_space,
            history=history,
            open_snapshot=open_snapshot,
            require_authority=lambda: None,
            require_selected_authority=lambda storage: None,
        )
        self.addCleanup(controller.revoke)
        return controller, case

    def test_append_only_growth_keeps_published_lexical_membership_current(self):
        controller, case = self.bind()

        def read(view):
            return view.lexical_revision(), view.lexical_documents()

        before = controller.with_snapshot(read)
        case.message(case.target_conversation, text="A concurrent new message outside this index.")
        after = controller.with_snapshot(read)
        self.assertEqual(after[1], before[1])
        self.assertEqual(after[0], before[0])

    def test_archive_restore_and_missing_growth_proof_change_the_lexical_revision(self):
        controller, case = self.bind()
        original = controller.with_snapshot(lambda view: view.lexical_revision())
        case.message(case.target_conversation, text="A concurrent new message.")
        with patch.object(self.message_store_type, "growth_preserves_messages", return_value=False):
            unproven = controller.with_snapshot(lambda view: view.lexical_revision())
        self.assertNotEqual(unproven, original)
        with (
            patch.object(self.message_store_type, "growth_preserves_messages", side_effect=OSError),
            self.assertRaises(ProjectionStorageUnavailable),
        ):
            controller.with_snapshot(lambda view: view.lexical_revision())
        for malformed in (None, 1, "true"):
            with (
                self.subTest(proof=malformed),
                patch.object(
                    self.message_store_type, "growth_preserves_messages", return_value=malformed
                ),
                self.assertRaises(ProjectionStorageUnavailable),
            ):
                controller.with_snapshot(lambda view: view.lexical_revision())
        observed = [original]
        for action in ("archived", "restored"):
            with case.storage.session() as session, session.transaction():
                session.events.append(
                    event_type="kernel.conversation.session." + action,
                    source="kernel.conversation.runtime",
                    actor_id=None,
                    payload={"session_id": case.target_conversation},
                )
            revision, items = controller.with_snapshot(
                lambda view: (view.lexical_revision(), view.lexical_documents())
            )
            self.assertNotIn(revision, observed)
            observed.append(revision)
            self.assertEqual(len(items), 1 if action == "archived" else 2)
            self.assertEqual(
                case.target in {item.message_id for item in items}, action == "restored"
            )


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleNativeQueryContextTests(NativeOracleVectorFixture, unittest.TestCase):
    ready = native_queries.OracleNativeVectorQueryTests.ready

    def bind(self, *, count=16):
        request, query, vectors, parent = self.ready(count=count)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(None)
            self.store_type = type(session.message_vectors)
        self.allowed, self.checks = True, []

        def require_authority():
            self.checks.append("authority")
            if not self.allowed:
                raise ProjectionStorageUnavailable("Synthetic revocation")

        def require_selected_authority(storage):
            storage.source.session.require_coherent_read()
            self.checks.append("selected")
            require_authority()

        @contextmanager
        def open_snapshot():
            # Production retains native serving custody for the entire callback.
            # A plain read snapshot cannot authorize HNSW nomination.
            with self.provider.projection_query_session(
                generation=query.generation,
                authorization_digest=query.authorization_digest,
                vector_space=query.vector_space,
                expected_history=history,
            ) as session:
                yield SimpleNamespace(source=SimpleNamespace(session=session))

        controller = SelectedProjectionQueryController(
            operation=SimpleNamespace(
                deadline_unix_ms=int(time.time() * 1000) + 60_000,
                authority_id=parent.authorization.payload["source_authority_id"],
                authority_binding_digest="sha256:" + "a" * 64,
            ),
            record=parent,
            vector_space=request.vector_space,
            history=history,
            open_snapshot=open_snapshot,
            require_authority=require_authority,
            require_selected_authority=require_selected_authority,
        )
        self.addCleanup(controller.revoke)
        return controller, request, query, vectors

    def test_lexical_revision_fences_change_back_and_never_materializes_vectors(self):
        controller, request, _, vectors = self.bind()
        with patch.object(self.store_type, "read_page", side_effect=AssertionError("vectors")):
            revision, actual = controller.with_snapshot(
                lambda view: (view.lexical_revision(), view.lexical_documents())
            )
        self.assertEqual(len(actual), len(vectors))
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            conversation = session.relevance_messages.get(vectors[0].message_id).conversation_id
        observed = [revision]
        for action in ("archived", "restored"):
            with self.provider.session() as session, session.transaction():
                session.events.append(
                    event_type="kernel.conversation.session." + action,
                    source="kernel.conversation.runtime",
                    actor_id=None,
                    payload={"session_id": conversation},
                )
            changed, items = controller.with_snapshot(
                lambda view: (view.lexical_revision(), view.lexical_documents())
            )
            self.assertNotIn(changed, observed)
            observed.append(changed)
            self.assertEqual(len(items), 0 if action == "archived" else len(vectors))
        self.allowed = False
        with self.assertRaises(ProjectionStorageUnavailable):
            controller.with_snapshot(lambda view: view.lexical_revision())

    def test_bad_lexical_adapter_results_and_counts_poison_snapshot(self):
        controller, _, _, _ = self.bind()
        rows = controller.with_snapshot(lambda view: view.lexical_documents())
        for values in (list(rows), (rows[0], rows[0]), tuple(reversed(rows))):
            with (
                patch.object(self.store_type, "read_lexical_page", return_value=values),
                self.assertRaises(ProjectionStorageUnavailable),
            ):

                def read(view):
                    with suppress(ProjectionStorageUnavailable):
                        view.lexical_documents()
                    return "cannot release"

                controller.with_snapshot(read)
        for count in (True, -1, "16"):
            with (
                patch.object(self.store_type, "count", return_value=count),
                self.assertRaises(ProjectionStorageUnavailable),
            ):
                controller.with_snapshot(lambda view: view.lexical_revision())

    def test_native_nomination_and_exact_hydration_share_authorized_snapshot(self):
        controller, request, query, vectors = self.bind(count=64)
        expected = {item.message_id: item for item in vectors}
        retained = []

        def read(view):
            retained.append(view)
            self.assertEqual(view.generation().promoted.job_id, request.job_id)
            found = view.native_candidates(query_f32le=query.query_f32le, limit=40)
            self.assertEqual(len(found), 40)
            hydrated = view.candidate_vectors(found[:32]) + view.candidate_vectors(found[32:])
            self.assertEqual(hydrated, tuple(expected[item.message_id] for item in found))
            self.assertEqual(hydrated[0], vectors[0])
            for name in ("execute", "connection", "transaction", "publish_vectors", "prepare"):
                self.assertFalse(hasattr(view, name), name)
            return found

        with patch.object(self.store_type, "read_page", side_effect=AssertionError("full scan")):
            found = controller.with_snapshot(read)
        self.assertEqual(len(found), 40)
        self.assertEqual(self.checks.count("selected"), 1)
        self.assertEqual(self.checks[-1], "authority")
        for method in (
            lambda: retained[0].native_candidates(query_f32le=query.query_f32le),
            lambda: retained[0].candidate_vectors(found[:1]),
        ):
            with self.assertRaises(ProjectionStorageUnavailable):
                method()

    def test_bad_inputs_poison_snapshot_even_when_plugin_catches_error(self):
        controller, _, query, vectors = self.bind()
        candidate = MessageVectorCandidate(vectors[0].message_id, vectors[0].content_object_id)
        bad_calls = (
            lambda view: view.native_candidates(query_f32le=query.query_f32le, limit=True),
            lambda view: view.native_candidates(query_f32le=query.query_f32le, limit=2049),
            lambda view: view.native_candidates(query_f32le=b"wrong dimension"),
            lambda view: view.candidate_vectors([candidate]),
            lambda view: view.candidate_vectors((candidate, candidate)),
            lambda view: view.candidate_vectors((candidate,) * 33),
        )
        for call in bad_calls:
            with self.subTest(call=bad_calls.index(call)):

                def read(view, call=call):
                    with self.assertRaises((ValueError, ProjectionStorageUnavailable)):
                        call(view)
                    return "must not be released"

                with (
                    patch.object(
                        self.store_type, "search_native", side_effect=AssertionError("SQL")
                    ),
                    patch.object(
                        self.store_type, "read_candidates", side_effect=AssertionError("SQL")
                    ),
                    self.assertRaises(ProjectionStorageUnavailable),
                ):
                    controller.with_snapshot(read)

    def test_malformed_adapter_results_are_not_released_to_plugin(self):
        controller, _, query, vectors = self.bind()
        candidates = tuple(
            MessageVectorCandidate(item.message_id, item.content_object_id) for item in vectors[:2]
        )
        bad_nominations = ([candidates[0]], candidates * 2, candidates)
        for result in bad_nominations:
            with (
                self.subTest(nomination=type(result).__name__, count=len(result)),
                patch.object(self.store_type, "search_native", return_value=result),
                self.assertRaises(ProjectionStorageUnavailable),
            ):
                controller.with_snapshot(
                    lambda view: view.native_candidates(query_f32le=query.query_f32le, limit=1)
                )
        bad_vectors = (
            list(vectors[:2]),
            (vectors[1], vectors[0]),
            (vectors[0], vectors[0]),
            (vectors[2],),
            (replace(vectors[0], vector_f32le=b"\x00" * 4),),
        )
        for result in bad_vectors:
            with (
                self.subTest(values=bad_vectors.index(result)),
                patch.object(self.store_type, "read_candidates", return_value=result),
                self.assertRaises(ProjectionStorageUnavailable),
            ):
                controller.with_snapshot(lambda view: view.candidate_vectors(candidates))

    def test_wrong_content_identity_and_foreign_history_cannot_release_vectors(self):
        controller, _, query, vectors = self.bind()
        changed = MessageVectorCandidate(vectors[0].message_id, vectors[1].content_object_id)
        with self.assertRaises(ProjectionStorageUnavailable):
            controller.with_snapshot(lambda view: view.candidate_vectors((changed,)))
        foreign_id = str(uuid4())
        foreign = replace(
            controller._history,
            history_id=foreign_id,
            identity=replace(controller._history.identity, history_id=foreign_id),
        )
        with (
            patch.object(controller, "_history", foreign),
            patch.object(self.store_type, "search_native", side_effect=AssertionError("ANN")),
            self.assertRaises(ProjectionStorageUnavailable),
        ):
            controller.with_snapshot(
                lambda view: view.native_candidates(query_f32le=query.query_f32le)
            )

    def test_revocation_after_native_read_withholds_result_and_blocks_later_sql(self):
        controller, _, query, _ = self.bind()

        def read(view):
            result = view.native_candidates(query_f32le=query.query_f32le)
            self.assertTrue(result)
            self.allowed = False
            return result

        with self.assertRaises(ProjectionStorageUnavailable):
            controller.with_snapshot(read)
        with (
            patch.object(self.store_type, "search_native", side_effect=AssertionError("ANN")),
            self.assertRaises(ProjectionStorageUnavailable),
        ):
            controller.with_snapshot(
                lambda view: view.native_candidates(query_f32le=query.query_f32le)
            )

    def test_wrong_thread_and_expired_invocation_cannot_enter_native_query(self):
        controller, _, query, _ = self.bind()

        def read(view):
            return view.native_candidates(query_f32le=query.query_f32le)

        with (
            patch.object(self.store_type, "search_native", side_effect=AssertionError("ANN")),
            ThreadPoolExecutor(max_workers=1) as worker,
        ):
            with self.assertRaises(ProjectionStorageUnavailable):
                worker.submit(controller.with_snapshot, read).result(timeout=5)
            controller._operation.deadline_unix_ms = 0
            with self.assertRaises(ProjectionStorageUnavailable):
                controller.with_snapshot(read)

    def test_missing_index_is_unavailable_without_scan_or_hydration_fallback(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.models.native_vector_indexes import index_name

        controller, request, query, _ = self.bind()
        with open_connection(self.owner) as connection:
            execute(connection, f'DROP INDEX "{index_name(request.job_id)}"')
        with (
            patch.object(self.store_type, "read_page", side_effect=AssertionError("full scan")),
            patch.object(
                self.store_type, "read_candidates", side_effect=AssertionError("fallback")
            ),
            self.assertRaises(ProjectionStorageUnavailable),
        ):
            controller.with_snapshot(
                lambda view: view.native_candidates(query_f32le=query.query_f32le)
            )


class SQLiteRecordQueryContextTests(unittest.TestCase):
    def bind(self):
        from branespace.app.services.relevance.sources.catalog import (
            list_activated_relevance_sources,
        )
        from branespace.app.services.relevance.sources.storage import relevance_source_storage
        from tests.integration.relevance.runtime.test_selected_record_retrieval import (
            SQLiteSelectedRecordRetrievalTests,
        )

        fixture = SQLiteSelectedRecordRetrievalTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.prepare()
        created, _ = fixture.create()
        authorization = fixture.authorize()
        service = fixture.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        fixture.finish(service, authorization)
        with fixture.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(None)
            parent = session.relevance_projections.get_promoted_for_route(
                authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
            )
            source = next(
                value
                for value in list_activated_relevance_sources(
                    app_home=fixture.home,
                    plugin_source_roots=(fixture.catalog,),
                    storage_session=session,
                )
                if value.source_plugin_id == parent.facet_set.source_plugin_id
            )
            self.store_type = type(session.record_vectors)
        self.allowed = True

        def require_authority():
            if not self.allowed:
                raise ProjectionStorageUnavailable("Synthetic revocation")

        @contextmanager
        def open_snapshot():
            with (
                relevance_source_storage(
                    provider=fixture.storage, readonly=True, expected_history=history
                ) as owner,
                owner.snapshot(),
            ):
                yield SimpleNamespace(source=owner)

        controller = SelectedProjectionQueryController(
            operation=SimpleNamespace(
                deadline_unix_ms=int(time.time() * 1000) + 60_000,
                authority_id=source.source_plugin_id + "/local",
                authority_binding_digest="sha256:" + "a" * 64,
            ),
            record=parent,
            vector_space=authorization.embedding_preplan.document_embedding_child.binding.vector_space,
            history=history,
            open_snapshot=open_snapshot,
            require_authority=require_authority,
            require_selected_authority=lambda storage: require_authority(),
            semantic_facets=source.semantic_facets,
        )
        self.addCleanup(controller.revoke)
        return controller, fixture, created

    def test_record_reads_are_scoped_readonly_and_expire_with_the_callback(self):
        controller, _, created = self.bind()
        retained = []

        def read(view):
            retained.append(view)
            self.assertEqual(view.vector_count(), 1)
            rows = view.record_vectors()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].source.record_id, created["record_id"])
            self.assertEqual(len(rows[0].vector_f32le), 16)
            self.assertEqual(view.record_vectors(after=rows[-1].source.key), ())
            for name in (
                "execute",
                "connection",
                "transaction",
                "publish_vectors",
                "prepare",
                "native_candidates",
                "vectors",
            ):
                self.assertFalse(hasattr(view, name), name)
            return rows

        self.assertTrue(controller.with_snapshot(read))
        for view in retained:
            for method in (view.generation, view.vector_count, view.record_vectors):
                with self.assertRaises(ProjectionStorageUnavailable):
                    method()
        self.allowed = False
        with self.assertRaises(ProjectionStorageUnavailable):
            controller.with_snapshot(lambda view: view.record_vectors())

    def test_bad_record_pages_or_counts_cannot_be_swallowed(self):
        controller, _, _ = self.bind()
        rows = controller.with_snapshot(lambda view: view.record_vectors())
        different = replace(
            rows[0], source=replace(rows[0].source, facet_declaration_digest="sha256:" + "0" * 64)
        )
        invalid = (list(rows), rows * 2, (replace(rows[0], vector_f32le=b"x" * 8),), (different,))
        for values in invalid:
            with (
                self.subTest(page=invalid.index(values)),
                patch.object(self.store_type, "read_page", return_value=values),
            ):

                def read(view):
                    with self.assertRaises(ProjectionStorageUnavailable):
                        view.record_vectors()
                    return "caught"

                with self.assertRaises(ProjectionStorageUnavailable):
                    controller.with_snapshot(read)
        for value in (True, -1, "1", 4097):
            with (
                self.subTest(count=value),
                patch.object(self.store_type, "count", return_value=value),
                patch.object(
                    self.store_type, "read_page", side_effect=AssertionError("unbounded read")
                ),
                self.assertRaises(ProjectionStorageUnavailable),
            ):
                controller.with_snapshot(lambda view: view.record_vectors())

    def test_record_ownership_loss_blocks_vectors_before_provider_read(self):
        controller, fixture, created = self.bind()
        self.assertTrue(controller.with_snapshot(lambda view: view.record_vectors()))
        fixture.edit_projection(
            "DELETE FROM resource_ownerships WHERE resource_id=?", (created["record_id"],)
        )
        received = []

        def read(view):
            received.extend(view.record_vectors())

        with self.assertRaises(ProjectionStorageUnavailable):
            controller.with_snapshot(read)
        self.assertEqual(received, [])

    def test_record_sets_reject_another_valid_private_selector(self):
        from branespace.app.services.relevance.sources.storage import relevance_source_read
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        controller, fixture, created = self.bind()
        other, _ = fixture.create("Another private record")
        identity = fixture.record_identity
        wanted = (identity["declaring_plugin_id"], identity["record_type_id"], created["record_id"])
        with (
            relevance_source_read(
                provider=fixture.storage, expected_history=controller._history
            ) as source,
            source.snapshot(),
        ):
            different = source.domain_records.get(
                declaring_plugin_id=identity["declaring_plugin_id"],
                record_type_id=identity["record_type_id"],
                record_id=other["record_id"],
            )
            different_owner = source.session.ownership.get_owned(
                other["record_id"], source.principal
            )
            self.assertIsNotNone(different)
            self.assertIsNotNone(different_owner)
            for kind in ("current_record", "ownership"):
                with self.subTest(kind=kind):
                    if kind == "current_record":
                        with (
                            patch.object(
                                type(source.domain_records), "get_many", return_value=(different,)
                            ),
                            self.assertRaises(CoreStorageUnavailable),
                        ):
                            source.current_record_rows((wanted,))
                    else:
                        with (
                            patch.object(
                                type(source.session.ownership),
                                "get_owned_many",
                                return_value=(different_owner,),
                            ),
                            self.assertRaises(CoreStorageUnavailable),
                        ):
                            source.require_owned_records((created["record_id"],))


class SQLiteProjectionQuerySessionTests(unittest.TestCase):
    def test_exact_only_callback_uses_one_coherent_session_and_retires_it(self):
        from branespace.kernel.domain.relevance.host_projection_jobs import (
            RelevanceHostProjectionBaseGeneration,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError
        from tests.integration.relevance.storage.fixture import SQLiteVectorFixture
        from tests.integration.relevance.storage.test_message_vectors import vector_space

        class Fixture(SQLiteVectorFixture, unittest.TestCase):
            pass

        fixture = Fixture()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        self.addCleanup(fixture.doCleanups)
        with fixture.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(None)
        generation = RelevanceHostProjectionBaseGeneration(
            str(uuid4()),
            1,
            *["sha256:" + char * 64 for char in "12345"],
            8,
            "sha256:" + "6" * 64,
        )
        coordinates = dict(
            generation=generation,
            authorization_digest="sha256:" + "7" * 64,
            vector_space=vector_space(),
            expected_history=history,
        )
        observed = []
        for _ in range(2):
            with fixture.provider.projection_query_session(**coordinates) as session:
                session.require_coherent_read()
                self.assertEqual(session.require_observed_history(history), history)
                observed.append(session)
            with self.assertRaises(TransactionScopeError):
                session.require_coherent_read()
        self.assertIsNot(observed[0], observed[1])
