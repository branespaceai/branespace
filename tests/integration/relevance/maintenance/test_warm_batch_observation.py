"""Actual warm text-batch fusion retains cold and effect boundaries."""

import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.relevance.maintenance import materialization, worker_protocol
from branespace.app.services.relevance.maintenance import service as service_module
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.relevance.runtime import test_selected_worker as workers


class WarmBatchObservationTests(unittest.TestCase):
    def fixture(self):
        case = workers.SQLiteSelectedWorkerTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.prepare(text_only_source=True)
        self.authorization = case.authorize()
        service = case.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        return case, service

    def check_path(self, *, cold=False, native=False):
        case, service = self.fixture()
        if cold:
            case.resolver._embedding_bindings._prepared = None
        if native:
            service._native_vector_layouts = object()
        active, effects = [], []
        storage_type = type(service._storage)
        original = storage_type.read
        planner = case.resolver._invoke_planner
        embedding = worker_protocol._invoke_presealed_model_embedding

        @contextmanager
        def read(storage):
            with original(storage) as selected:
                active.append(selected)
                try:
                    yield selected
                finally:
                    active.pop()

        def invoke_planner(*args, **kwargs):
            self.assertFalse(active, "cold provider callback ran inside host observation")
            effects.append("planner")
            return planner(*args, **kwargs)

        def invoke_embedding(*args, **kwargs):
            self.assertFalse(active, "model dispatch retained host observation")
            effects.append("embedding")
            return embedding(*args, **kwargs)

        def prepare_native(*_args, **_kwargs):
            self.assertFalse(active, "native preparation retained host observation")
            effects.append("native")

        with (
            patch.object(storage_type, "read", read),
            patch.object(case.resolver, "_invoke_planner", invoke_planner),
            patch.object(worker_protocol, "_invoke_presealed_model_embedding", invoke_embedding),
            patch.object(service_module, "prepare_native_projection", prepare_native),
            patch.object(
                service, "_build_revalidated_batch", wraps=service._build_revalidated_batch
            ) as fallback,
        ):
            result = service.run_once()
        self.assertEqual(str(result.state), "applied", result)
        self.assertEqual(fallback.call_count, int(cold or native))
        self.assertEqual(effects.count("embedding"), 1)
        if cold:
            self.assertIn("planner", effects)
        if native:
            self.assertIn("native", effects)
        self.assertFalse(active)

    def test_warm_plan_captures_batch_without_second_plan_observation(self):
        self.check_path()

    def test_cold_ranking_keeps_later_capture_outside_provider_callback(self):
        self.check_path(cold=True)

    def test_native_preparation_keeps_independent_posteffect_capture(self):
        self.check_path(native=True)

    def release_mutation(self, *, revoke):
        case, service = self.fixture()
        captured = mutated = False
        storage_type = type(service._storage)
        original = storage_type.read
        build = materialization.materialize_relevance_host_projection_batch

        def capture(**kwargs):
            nonlocal captured
            result = build(**kwargs)
            captured = True
            return result

        @contextmanager
        def read(storage):
            nonlocal mutated
            with original(storage) as selected:
                yield selected
            if captured and not mutated:
                mutated = True
                if revoke:
                    grant = self.authorization.maintenance_authority_scope.grant
                    with case.storage.session() as session, session.transaction() as scope:
                        ScopedPermissionGrantService(
                            grants=session.scoped_permissions,
                            events=session.events,
                            transactions=session,
                        ).revoke_in_current_transaction(
                            scope=scope,
                            caller_plugin_id=grant.caller_plugin_id,
                            capability_name=grant.capability_name,
                            risk_class=grant.risk_class,
                            authority_scope_schema_id=grant.authority_scope_schema_id,
                            authority_scope_digest=grant.authority_scope_digest,
                            actor_id=None,
                        )
                else:
                    case.message(case.focus, text="New source after warm capture")

        with (
            patch.object(storage_type, "read", read),
            patch.object(materialization, "materialize_relevance_host_projection_batch", capture),
            patch.object(worker_protocol, "_invoke_presealed_model_embedding") as effect,
        ):
            result = service.run_once()
        self.assertTrue(mutated)
        self.assertNotEqual(str(result.state), "applied", result)
        effect.assert_not_called()
        self.assertFalse(case.call_log.exists())

    def test_source_change_after_warm_capture_is_confirmed_before_dispatch(self):
        self.release_mutation(revoke=False)

    def test_grant_revocation_after_warm_capture_is_confirmed_before_dispatch(self):
        self.release_mutation(revoke=True)

    def test_record_grant_revocation_after_capture_is_confirmed_before_dispatch(self):
        from tests.integration.relevance.runtime.test_selected_record_retrieval import (
            SQLiteSelectedRecordRetrievalTests,
        )

        case = SQLiteSelectedRecordRetrievalTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        require_record_batch_release_proof(case, revoke=True)


    def test_record_batch_rejects_missing_or_misaligned_ownership_before_materialization(self):
        from tests.integration.relevance.runtime.test_selected_record_retrieval import (
            SQLiteSelectedRecordRetrievalTests,
        )

        for mode in ("empty", "short", "another_valid_record"):
            with self.subTest(mode=mode):
                case = SQLiteSelectedRecordRetrievalTests()
                self.addCleanup(case.doCleanups)
                case.setUp()
                case.prepare()
                first, _ = case.create("First selected record")
                second, _ = case.create("Second selected record")
                case.authorize()
                service = case.composition.maintenance_runtime.service
                self.assertEqual(service.reconcile().created, 1)
                original_read = materialization._read_batch_changes
                attempted = []

                def read(owner, record, prepared, storage, *, _read=original_read,
                         _mode=mode, _attempted=attempted):
                    store_type = type(storage.source.session.ownership)
                    original_many = store_type.get_owned_many

                    def malformed(store, identities, principal):
                        actual = original_many(store, identities, principal)
                        _attempted.append((tuple(identities), actual))
                        return () if _mode == "empty" else actual[:1] if _mode == "short" else actual[::-1]

                    with patch.object(store_type, "get_owned_many", malformed):
                        return _read(owner, record, prepared, storage)

                with (
                    patch.object(materialization, "_read_batch_changes", read),
                    patch.object(materialization, "materialize_relevance_host_projection_batch",
                                 wraps=materialization.materialize_relevance_host_projection_batch) as build,
                    patch.object(worker_protocol, "_invoke_presealed_model_embedding") as dispatch,
                ):
                    result = service.run_once()
                self.assertTrue(attempted)
                self.assertTrue(all(len(rows) == 2 and set(ids) == {
                    first["record_id"], second["record_id"],
                } for ids, rows in attempted))
                build.assert_not_called()
                dispatch.assert_not_called()
                self.assertNotEqual(str(result.state), "applied", result)
                self.assertFalse(case.call_log.exists())



def require_record_batch_release_proof(case, *, revoke=False):
    """The real Core record batch cannot outlive source/authority changes at release."""
    case.prepare()
    first, _ = case.create("Original record batch")
    second, _ = case.create("Second record in the same selected batch")
    authorization = case.authorize()
    service = case.composition.maintenance_runtime.service
    case.assertEqual(service.reconcile().created, 1)
    _require_selected_record_list_shapes(
        case, service._record_storage, (second["record_id"], first["record_id"])
    )
    captured = changed = False
    original_materialize = materialization.materialize_relevance_host_projection_batch
    original_snapshot = type(service._record_storage).snapshot

    def build(owner, *, record, prepared):
        with owner._read_storage() as storage:
            changes = materialization._read_batch_changes(owner, record, prepared, storage)
        owner._require_authorization(prepared.maintenance_authority_scope)
        return materialization._materialize_core_record_batch(
            owner, record=record, prepared=prepared, changes=changes
        )

    def materialize(**values):
        nonlocal captured
        result = original_materialize(**values)
        if values.get("record_sources") is not None:
            captured = True
        return result

    @contextmanager
    def snapshot(owner):
        nonlocal changed
        with original_snapshot(owner) as session:
            yield session
        if owner is service._record_storage and captured and not changed:
            if revoke:
                grant = authorization.maintenance_authority_scope.grant
                selector = dict(
                    caller_plugin_id=grant.caller_plugin_id,
                    capability_name=grant.capability_name,
                    risk_class=grant.risk_class,
                    authority_scope_schema_id=grant.authority_scope_schema_id,
                    authority_scope_digest=grant.authority_scope_digest,
                )
                with case.storage.session() as session, session.transaction() as scope:
                    result = ScopedPermissionGrantService(
                        grants=session.scoped_permissions,
                        events=session.events,
                        transactions=session,
                    ).revoke_in_current_transaction(scope=scope, actor_id=None, **selector)
                    case.assertTrue(result.grant_found)
                    case.assertFalse(result.already_revoked)
                with case.storage.session() as session, session.read_snapshot():
                    persisted = session.scoped_permissions.get(**selector)
                    case.assertIsNotNone(persisted)
                    case.assertEqual(str(persisted.status), "revoked")
            else:
                case.create("New record after complete batch capture")
            changed = True

    with (
        patch.object(service, "_build_batch", lambda **values: build(service, **values)),
        patch.object(materialization, "materialize_relevance_host_projection_batch", materialize),
        patch.object(type(service._record_storage), "snapshot", snapshot),
        patch.object(worker_protocol, "_invoke_presealed_model_embedding") as effect,
    ):
        result = service.run_once()
    case.assertTrue(captured)
    case.assertTrue(changed)
    case.assertNotEqual(str(result.state), "applied", result)
    effect.assert_not_called()
    case.assertFalse(case.call_log.exists())


def _require_selected_record_list_shapes(case, owner, expected):
    """Exercise global/private semantic ordering and exact-count SQL on the selected engine."""
    from branespace.app.services.extensions.domain_records.semantic_snapshots import (
        read_domain_record_semantic_snapshot,
    )

    for limit in (1, 257):
        snapshot = read_domain_record_semantic_snapshot(
            app_home=case.home,
            plugin_source_roots=(case.catalog,),
            storage=owner,
            limit=limit,
        )
        case.assertEqual(tuple(row.record_id for row in snapshot.rows), expected[:limit])
    identity = case.record_identity
    declaration = ((identity["record_type_id"], identity["declaration_digest"]),)
    with owner.snapshot() as session:
        store = session.domain_records
        revision = store.corpus_revision()[0]
        rows = store.list_semantic_snapshot_for_plugin(
            declaring_plugin_id=identity["declaring_plugin_id"],
            declaration_identities=declaration,
            limit=257,
        )
        case.assertEqual(tuple(row.record_id for row in rows), expected)
        case.assertEqual(
            store.count_active_records_for_declarations(
                declaring_plugin_id=identity["declaring_plugin_id"],
                declaration_identities=declaration,
                expected_corpus_revision=revision,
            ),
            (len(expected),),
        )
