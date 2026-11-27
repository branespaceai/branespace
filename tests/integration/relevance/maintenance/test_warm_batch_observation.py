"""Actual warm text-batch fusion retains cold and effect boundaries."""

import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.relevance.maintenance import materialization, worker_protocol
from branespace.app.services.relevance.maintenance import service as service_module
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.relevance.runtime import test_selected_worker as workers


class WarmBatchObservationTests(unittest.TestCase):
    def test_warm_index_status_joins_one_snapshot_and_sees_revocation(self):
        from branespace.app.services.relevance.maintenance.operator import inspect_indexes
        from branespace.data_layer.common.transactions.connections import StorageVisitCounter

        case, service = self.fixture()
        before = inspect_indexes(service)
        counter = StorageVisitCounter()
        with (
            counter.capture(),
            patch.object(
                case.resolver,
                "_invoke_planner",
                side_effect=AssertionError("warm provider callback"),
            ),
        ):
            self.assertEqual(inspect_indexes(service), before)
        self.assertEqual(counter.snapshot()["visits"], 1, counter.snapshot())
        grant = self.authorization.maintenance_authority_scope.grant
        with case.storage.session() as writer:
            ScopedPermissionGrantService(
                grants=writer.scoped_permissions, events=writer.events, transactions=writer
            ).revoke(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=grant.authority_scope_digest,
                actor_id="fixture.operator",
            )
        counter = StorageVisitCounter()
        with counter.capture():
            (current,) = inspect_indexes(service)
        self.assertEqual(current.state, "permission_needed")
        self.assertFalse(current.can_reindex)
        self.assertEqual(counter.snapshot()["visits"], 1, counter.snapshot())

    def fixture(self, *, texts=()):
        case = workers.SQLiteSelectedWorkerTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.prepare(text_only_source=True)
        for text in texts:
            case.message(case.focus, text=text)
        self.authorization = case.authorize()
        service = case.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        return case, service

    def prepared_text(self, *, texts=()):
        case, service = self.fixture(texts=texts)
        route = self.authorization.source_coordinate.maintenance_route_digest(
            self.authorization.sealed_route
        )
        with service._read_storage() as storage:
            record = storage.projections.get_build_for_route(route)
        prepared = service._planner.prepare_for_record(
            record, require_maintenance_authorization=service._require_authorization
        )
        return case, service, record, prepared

    def test_text_materialization_owns_one_source_set_and_keeps_legacy_adapter_fallback(self):
        from branespace.app.services.relevance.sources.storage import RelevanceSourceStorage
        from branespace.data_layer.sqlite.relevance.projections.message_source import (
            SQLiteMessageRelevanceSource,
        )

        case, service, record, prepared = self.prepared_text(
            texts=tuple(f"Additional bounded input {index}" for index in range(7))
        )
        original = SQLiteMessageRelevanceSource.get_many
        with (
            patch.object(
                SQLiteMessageRelevanceSource, "get_many", autospec=True, side_effect=original
            ) as sets,
            patch.object(
                SQLiteMessageRelevanceSource, "get", side_effect=AssertionError("singleton source")
            ),
            patch.object(
                RelevanceSourceStorage,
                "require_message_material_authority",
                side_effect=AssertionError("per-message authority"),
            ),
        ):
            batch = service._build_batch(record=record, prepared=prepared)
        self.assertEqual(len(batch.items), 8)
        self.assertEqual(sets.call_count, 1)
        self.assertEqual(len(sets.call_args.args[1]), 8)
        with patch.object(SQLiteMessageRelevanceSource, "get_many", None):
            fallback = service._build_batch(record=record, prepared=prepared)
        self.assertEqual(fallback, batch)
        self.assertFalse(case.call_log.exists())

    def test_text_content_probes_keep_batch_digest_and_scalar_fallback(self):
        from branespace.data_layer.sqlite.substrate.content.store import (
            SQLiteStructuredContentStore,
        )

        case, service, record, prepared = self.prepared_text(
            texts=tuple(f"Batched canonical input {index}" for index in range(32))
        )
        calls = []
        original = SQLiteStructuredContentStore.read_batch

        def bounded(store, requests, *, max_bytes):
            calls.append((len(requests), max_bytes))
            return original(store, requests, max_bytes=max_bytes)

        with patch.object(SQLiteStructuredContentStore, "read_batch", bounded):
            batch = service._build_batch(record=record, prepared=prepared)
        self.assertEqual(len(batch.items), 33)
        self.assertEqual(calls, [(16, 65_536), (16, 65_536)])
        with patch.object(SQLiteStructuredContentStore, "read_batch", None):
            self.assertEqual(service._build_batch(record=record, prepared=prepared), batch)
        self.assertFalse(case.call_log.exists())

    def test_consumed_lookahead_error_is_preserved_but_unconsumed_suffix_is_lazy(self):
        from branespace.data_layer.sqlite.substrate.content.store import (
            SQLiteStructuredContentStore,
        )
        from branespace.kernel.domain.substrate.objects import (
            ObjectStoreIntegrityError,
            StructuredContentReadResult,
            StructuredContentReadState,
        )

        case, service, record, prepared = self.prepared_text(
            texts=tuple(f"Lookahead input {index}" for index in range(65))
        )
        with service._read_storage() as storage:
            changes = materialization._read_batch_changes(service, record, prepared, storage)
        self.assertEqual(len(changes), 66)
        original, scalar = (
            SQLiteStructuredContentStore.read_batch,
            SQLiteStructuredContentStore.read,
        )
        clean = service._build_batch(record=record, prepared=prepared)
        self.assertEqual(len(clean.items), 64)
        self.assertEqual(clean.through_revision, changes[63].corpus_revision)
        for position in (65, 64):
            selected = changes[position].source.message_id

            def fail_batch(store, requests, *, max_bytes, selected=selected):
                for result in original(store, requests, max_bytes=max_bytes):
                    yield (
                        StructuredContentReadResult(
                            result.request, StructuredContentReadState.INVALID
                        )
                        if result.request.brane_id == selected
                        else result
                    )

            def fail_scalar(store, *, brane_id, selected=selected, **values):
                if brane_id == selected:
                    raise ObjectStoreIntegrityError("Synthetic canonical payload mismatch")
                return scalar(store, brane_id=brane_id, **values)

            for batched in (True, False):
                with (
                    self.subTest(position=position, batched=batched),
                    patch.object(
                        SQLiteStructuredContentStore,
                        "read_batch",
                        fail_batch if batched else None,
                    ),
                    patch.object(
                        SQLiteStructuredContentStore, "read", scalar if batched else fail_scalar
                    ),
                ):
                    if position == 64:
                        with self.assertRaises(ObjectStoreIntegrityError):
                            service._build_batch(record=record, prepared=prepared)
                    else:
                        self.assertEqual(
                            service._build_batch(record=record, prepared=prepared), clean
                        )
        self.assertFalse(case.call_log.exists())

    def test_text_batch_rejects_missing_misaligned_or_changed_source_before_content(self):
        from dataclasses import replace

        from branespace.data_layer.sqlite.relevance.projections.message_source import (
            SQLiteMessageRelevanceSource,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        case, service, record, prepared = self.prepared_text(texts=("Second selected message",))
        original = SQLiteMessageRelevanceSource.get_many
        for mode in ("missing", "misaligned", "changed_content"):

            def malformed(store, identities, *, mode=mode):
                values = original(store, identities)
                self.assertEqual(len(values), 2)
                if mode == "missing":
                    return (None, *values[1:])
                if mode == "misaligned":
                    return values[::-1]
                return (replace(values[0], content_object_id="sha256:" + "0" * 64), *values[1:])

            with (
                self.subTest(mode=mode),
                patch.object(SQLiteMessageRelevanceSource, "get_many", malformed),
                patch.object(
                    materialization.MessageContentReader,
                    "get_bounded",
                    side_effect=AssertionError("unvalidated body read"),
                ),
                self.assertRaises(
                    (
                        CoreStorageUnavailable,
                        materialization.RelevanceHostProjectionMaintenanceUnavailable,
                    )
                ),
            ):
                service._build_batch(record=record, prepared=prepared)
        self.assertFalse(case.call_log.exists())

    def test_text_source_set_rechecks_archive_restore_and_canonical_exclusions(self):
        from branespace.kernel.domain.agents.sessions.deletion import RESTORED_DELETION_EVENT
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        case, service, record, prepared = self.prepared_text()
        with service._read_storage() as storage:
            changes = materialization._read_batch_changes(service, record, prepared, storage)
            self.assertTrue(materialization._text_message_sources(storage.source, changes))
        for action in ("archive", "restore"):
            workers.SelectedSourcesContract.mutate(case, case.focus, action)
            with (
                service._read_storage() as storage,
                self.assertRaises(materialization.RelevanceHostProjectionMaintenanceUnavailable),
            ):
                materialization._text_message_sources(storage.source, changes)
        with service._read_storage() as storage:
            revision = storage.source.messages.current_revision()[0]
            current = storage.source.messages.list_changes(
                after_revision=revision - 1, through_revision=revision, limit=1
            )
            self.assertTrue(materialization._text_message_sources(storage.source, current))
        # A canonical exclusion without a valid admitted transition is not an
        # empty exclusion set, even when message metadata remains unchanged.
        with case.storage.session() as session, session.transaction():
            session.events.append(
                event_type=RESTORED_DELETION_EVENT,
                source="kernel.storage",
                actor_id="local.node.operator",
                payload={},
            )
        with service._read_storage() as storage, self.assertRaises(CoreStorageUnavailable):
            materialization._text_message_sources(storage.source, current)
        self.assertFalse(case.call_log.exists())

    def test_text_source_batch_keeps_per_message_content_size_bound(self):
        case, service, record, prepared = self.prepared_text(texts=("x" * 32_769,))
        with self.assertRaisesRegex(
            materialization.RelevanceHostProjectionMaintenanceUnavailable,
            "message exceeds embedding bounds",
        ):
            service._build_batch(record=record, prepared=prepared)
        self.assertFalse(case.call_log.exists())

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

                def read(
                    owner,
                    record,
                    prepared,
                    storage,
                    *,
                    _read=original_read,
                    _mode=mode,
                    _attempted=attempted,
                ):
                    store_type = type(storage.source.session.ownership)
                    original_many = store_type.get_owned_many

                    def malformed(store, identities, principal):
                        actual = original_many(store, identities, principal)
                        _attempted.append((tuple(identities), actual))
                        return (
                            ()
                            if _mode == "empty"
                            else actual[:1]
                            if _mode == "short"
                            else actual[::-1]
                        )

                    with patch.object(store_type, "get_owned_many", malformed):
                        return _read(owner, record, prepared, storage)

                with (
                    patch.object(materialization, "_read_batch_changes", read),
                    patch.object(
                        materialization,
                        "materialize_relevance_host_projection_batch",
                        wraps=materialization.materialize_relevance_host_projection_batch,
                    ) as build,
                    patch.object(worker_protocol, "_invoke_presealed_model_embedding") as dispatch,
                ):
                    result = service.run_once()
                self.assertTrue(attempted)
                self.assertTrue(
                    all(
                        len(rows) == 2
                        and set(ids)
                        == {
                            first["record_id"],
                            second["record_id"],
                        }
                        for ids, rows in attempted
                    )
                )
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
