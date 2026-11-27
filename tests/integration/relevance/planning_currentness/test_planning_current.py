"""Real selected repositories, with fixture work outside the candidate reads."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, suppress
from dataclasses import asdict, replace
from unittest.mock import patch

from branespace.data_layer.common.relevance.planning import read
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest
from branespace.kernel.ports.relevance.planning_current import ProjectionPlanningCurrentRequest
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    CurrentnessFactsContract,
)
from tests.integration.relevance.runtime import test_selected_worker as fixture


class PlanningCurrentnessContract:
    def setUp(self):
        self.case = self.fixture_type("runTest")
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.service, self.authorization = self.case.start()
        authorization = self.authorization
        child = authorization.embedding_preplan.document_embedding_child
        source = authorization.source.source_plugin_id
        self.child_grant = ScopedPermissionGrant(
            caller_plugin_id=child.binding.caller_plugin_id,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=child.authority_scope.schema_id,
            authority_scope_digest=child.authority_scope.digest,
        )
        with self.case.storage.session(readonly=True) as session, session.read_snapshot():
            identity = session.local_identity.read()
            cursor = session.preparation_changes.read().cursor
            record = session.relevance_projections.get_build_for_route(
                authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
            )
        ids = tuple(
            sorted({source, child.binding.caller_plugin_id, child.binding.provider_plugin_id})
        )
        self.request = ProjectionPlanningCurrentRequest(
            history=self.service._storage.history,
            principal=PrincipalScope(identity.principal_id, identity.private_space_id),
            record=record,
            authority=RuntimeAuthorityRequest(
                self.service._storage.history,
                (cursor,),
                ids,
                (authorization.maintenance_authority_scope.grant, self.child_grant),
                include_identity=True,
            ),
            activation_plugin_ids=ids,
            connection_type_id=child.binding.connection_type_id,
        )
        self.provider, self.history = self.case.storage, self.request.history
        # Native proof fixtures do not all carry selected owner/revision pins.
        # Use the same explicit disposable selected-owner fixture as Agent and
        # model Context proofs; never change product eligibility for this test.
        if self.dialect in {"mysql", "oracle", "sqlserver"}:
            from branespace.kernel.domain.substrate.storage import CoreStorageRevision

            native = getattr(self.provider, "native", self.provider)
            if native.expected_revision is None:
                # These vector fixtures initialize revision one without a later
                # provider transition. Match the native restore proof fixtures'
                # explicit initial revision; ordinary admission validates it.
                revision = CoreStorageRevision(
                    self.history.identity,
                    1,
                    "1" * 64,
                    self.history.identity.bootstrap_digest,
                )
                native = replace(native, expected_revision=revision)
                self.provider = (
                    replace(self.provider, native=native)
                    if hasattr(
                        self.provider,
                        "native",
                    )
                    else native
                )
        self.provider = CurrentnessFactsContract.retaining_facts_provider(self)

    def acquire(self, *, expected_fixed=None):
        return self.provider.projection_planning_currentness_facts(
            self.request,
            expected_fixed=expected_fixed,
        )

    def test_closed_text_candidate_preserves_actual_worker_plan_and_source_authority(self):
        from branespace.app.services.relevance.runtime.planner_facts import (
            try_revalidate_text_operation,
        )

        invoker = self.service._worker_invoker
        original, observed, errors = invoker.invoke, [], []

        def invoke(**values):
            request = values["request"]
            try:
                result = try_revalidate_text_operation(
                    invoker._planner,
                    record=values["record"],
                    prepared=values["prepared"],
                    operation=values["operation"],
                    require_exact_target=values["require_exact_target"],
                    items=request.payload.get("items", ()),
                    tombstones=request.payload.get("tombstones", ()),
                )
            except Exception as error:
                errors.append(error)
                raise
            observed.append((request.payload["phase"], result))
            if not result:
                errors.append(
                    AssertionError("Closed planning declined " + request.payload["phase"])
                )
                raise errors[-1]
            return original(**values)

        with patch.object(invoker, "invoke", invoke):
            try:
                self.case.finish(self.service, self.authorization)
            finally:
                if errors:
                    raise errors[0]
        self.assertEqual([phase for phase, _ in observed], ["execute", "execute"])
        # Also exercise the present promoted row through its original native
        # selector and decoder, not only the absent-row first-build case.
        settled = self.acquire()
        self.assertEqual(settled.fixed.promoted, settled.fixed.durable)
        self.assertEqual(settled.fixed.promoted.job_id, self.request.record.job_id)

    def test_operation_material_bundle_preserves_actual_worker_callback_custody(self):
        from branespace.app.services.relevance.maintenance import worker_protocol

        original, captured = worker_protocol.require_material_sources_current, []

        def current(**values):
            if not values["items"]:
                return original(**values)
            storage = values["storage"]
            self.assertIsNotNone(storage.current_operation)
            self.assertIsNotNone(storage.current_operation.request.material)
            captured.append(storage.current_operation.request.material)
            with patch.object(
                type(storage.source.messages),
                "get",
                side_effect=AssertionError("material authority reread individual messages"),
            ):
                return original(**values)

        with patch.object(worker_protocol, "require_material_sources_current", current):
            self.case.finish(self.service, self.authorization)
        self.assertTrue(captured)
        self.assertEqual(len(set(captured)), 1)

    def test_closed_postreceipt_plan_matches_original_after_confirmed_commit(self):
        from branespace.app.services.relevance.runtime.planner_facts import (
            try_revalidate_settled_text,
        )

        planner = self.service._planner
        settle, revalidate = self.service._settle_known_receipt, planner.revalidate_prepared
        observed = []

        def settlement(**values):
            def current(**inputs):
                record = inputs["record"]
                with self.case.storage.session(readonly=True) as session, session.read_snapshot():
                    self.assertEqual(session.relevance_projections.get(record.job_id), record)
                result = try_revalidate_settled_text(
                    planner,
                    record=record,
                    prepared=inputs["prepared"],
                    require_maintenance_authorization=inputs["require_maintenance_authorization"],
                )
                self.assertIsNotNone(result)
                self.assertEqual(result, revalidate(**inputs))
                observed.append(record.checkpoint.settled_operation_kind.value)
                return result

            with patch(
                "branespace.app.services.relevance.runtime.planner_facts.try_revalidate_settled_text",
                side_effect=lambda selected, **inputs: current(**inputs),
            ):
                return settle(**values)

        with patch.object(self.service, "_settle_known_receipt", settlement):
            self.case.finish(self.service, self.authorization)
        self.assertEqual(observed, ["apply", "finalize"])

    @contextmanager
    def _postreceipt_revalidation(self, revalidate):
        settle = self.service._settle_known_receipt

        def settlement(**values):
            # Inject at the actual post-commit fixed read, not its generic fallback.
            with patch(
                "branespace.app.services.relevance.runtime.planner_facts.try_revalidate_settled_text",
                side_effect=lambda selected, **inputs: revalidate(**inputs),
            ):
                return settle(**values)

        with patch.object(self.service, "_settle_known_receipt", settlement):
            yield

    def test_postreceipt_source_growth_keeps_callback_outside_leases_and_settled_receipt(self):
        from branespace.app.services.relevance.runtime.planner_facts import (
            try_revalidate_settled_text,
        )

        planner, resolver = self.service._planner, self.case.resolver
        revalidate, invoke = planner.revalidate_prepared, resolver._invoke_planner
        provider = planner._storage.provider
        phase = type(provider).phase_session
        active, callbacks, observed = [], [], []

        @contextmanager
        def tracked(selected, *args, **kwargs):
            with phase(selected, *args, **kwargs) as owner:
                active.append(owner)
                try:
                    yield owner
                finally:
                    active.pop()

        def provider_callback(*args, **kwargs):
            self.assertEqual(active, [])
            callbacks.append(True)
            return invoke(*args, **kwargs)

        def current(**inputs):
            record = inputs["record"]
            self.case.message(
                self.case.focus, text="Synthetic source appended after receipt commit"
            )
            with patch.object(resolver, "_invoke_planner", provider_callback):
                candidate = try_revalidate_settled_text(
                    planner,
                    record=record,
                    prepared=inputs["prepared"],
                    require_maintenance_authorization=inputs["require_maintenance_authorization"],
                )
                self.assertIsNone(candidate)
                result = revalidate(**inputs)
            observed.append((record, result))
            return result

        with (
            patch.object(type(provider), "phase_session", tracked),
            self._postreceipt_revalidation(current),
        ):
            result = self.service.run_once()
        self.assertEqual(str(result.state), "applied")
        self.assertEqual(callbacks, [True])
        self.assertEqual(len(observed), 1)
        receipt, current = observed[0]
        self.assertGreater(
            current.source_coordinate.corpus_revision, receipt.checkpoint.target_corpus_revision
        )
        with self.case.storage.session(readonly=True) as session, session.read_snapshot():
            settled = session.relevance_projections.get(receipt.job_id)
        self.assertEqual(
            settled.checkpoint.provider_receipt_digest, receipt.checkpoint.provider_receipt_digest
        )
        self.assertEqual(
            settled.checkpoint.target_corpus_revision, current.source_coordinate.corpus_revision
        )

    def test_postreceipt_between_stage_revocation_keeps_receipt_and_denies_before_source(self):
        from branespace.app.services.relevance.maintenance.contracts import (
            RelevanceEmbeddingPermissionNeeded,
        )
        from branespace.app.services.relevance.runtime.planner_facts import (
            try_revalidate_settled_text,
        )

        planner, errors, receipts = self.service._planner, [], []
        provider = planner._storage.provider
        acquire = type(provider).projection_planning_currentness_facts
        revoked = []

        def observed(selected, request, **options):
            value = acquire(selected, request, **options)
            if not revoked:
                with self.case.storage.session() as session, session.transaction() as scope:
                    ScopedPermissionGrantService(
                        grants=session.scoped_permissions,
                        events=session.events,
                        transactions=session,
                    ).revoke_in_current_transaction(
                        scope=scope, **asdict(self.child_grant), actor_id=None
                    )
                revoked.append(True)
            return value

        def current(**inputs):
            receipts.append(inputs["record"])
            with (
                patch.object(type(provider), "projection_planning_currentness_facts", observed),
                patch.object(
                    read, "_acquire_source", side_effect=AssertionError("revoked source counted")
                ) as count,
            ):
                try:
                    return try_revalidate_settled_text(planner, **inputs)
                except Exception as error:
                    errors.append(error)
                    raise
                finally:
                    count.assert_not_called()

        with self._postreceipt_revalidation(current):
            result = self.service.run_once()
        self.assertEqual(str(result.state), "retry")
        self.assertEqual(revoked, [True])
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], RelevanceEmbeddingPermissionNeeded)
        with self.case.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_projections.get(receipts[0].job_id), receipts[0])
        self.assertEqual(self.case.call_log.read_text().splitlines(), ["called"])

    def test_postreceipt_custom_plan_callback_keeps_original_path(self):
        from branespace.app.services.relevance.runtime.planner_facts import (
            try_revalidate_settled_text,
        )

        planner, callbacks, authorizations = self.service._planner, [], []
        revalidate, provider_plan = planner.revalidate_prepared, planner._revalidate_provider_plan
        authorize = self.service._require_authorization

        def custom(**values):
            callbacks.append(True)
            return provider_plan(**values)

        def custom_authorize(scope, *, storage=None):
            authorizations.append(storage is None)
            return authorize(scope, storage=storage)

        def current(**inputs):
            with patch.object(planner, "_revalidate_provider_plan", custom):
                with patch.object(
                    read, "_acquire_fixed", side_effect=AssertionError("custom closed acquisition")
                ):
                    self.assertIsNone(
                        try_revalidate_settled_text(
                            planner,
                            **inputs,
                        )
                    )
                result = revalidate(**inputs)
            inputs["require_maintenance_authorization"] = custom_authorize
            with patch.object(
                read, "_acquire_fixed", side_effect=AssertionError("custom authorizer closed read")
            ):
                self.assertIsNone(try_revalidate_settled_text(planner, **inputs))
            self.assertEqual(result, revalidate(**inputs))
            return result

        with self._postreceipt_revalidation(current):
            self.case.finish(self.service, self.authorization)
        self.assertEqual(callbacks, [True, True])
        self.assertEqual(authorizations, [False, True, False, True])

    def test_oracle_small_material_selector_reuses_warm_native_connections(self):
        if self.dialect != "oracle":
            self.skipTest("Oracle selector binding and pooled transport regression")
        import oracledb

        from branespace.data_layer.oracle.database import statements

        request = self._material_operation()

        def acquire():
            with self.provider.projection_operation_session(
                request,
                readonly=True,
                expected_history=self.history,
            ) as (_session, _scope, current):
                facts = current.read().material
                self.assertIsNotNone(facts[0].ownership)
            self.assertTrue(current.unchanged())

        acquire()  # Cold admission/transport preparation is outside the warm interval.
        parameters, bindings = statements._read_parameters, []

        def observed(connection, values, clobs):
            if isinstance(values, dict) and "wanted" in values:
                bindings.append((len(values["wanted"].encode("utf-8")), clobs))
            return parameters(connection, values, clobs)

        with (
            patch.object(statements, "_read_parameters", observed),
            patch.object(oracledb, "connect", wraps=oracledb.connect) as opened,
        ):
            acquire()
            acquire()
        self.assertEqual(len(bindings), 4)  # Both acquisitions and independent confirmations.
        self.assertTrue(all(size <= 4000 and clobs == () for size, clobs in bindings))
        self.assertEqual(opened.call_count, 0)

    def _material_operation(self):
        from branespace.app.services.relevance.persistence.current_operation import (
            current_operation_request,
        )
        from branespace.kernel.ports.relevance.projection_current import (
            ProjectionTextMaterialRequest,
        )
        from tests.integration.relevance.storage.fixture import reserve_vector_apply

        if self.dialect == "sqlite":
            import sqlite3

            # This adversary needs a committed second writer while the first
            # snapshot remains open; the default test home uses rollback mode.
            with closing(sqlite3.connect(self.case.storage.path)) as connection:
                self.assertEqual(connection.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        with self.case.storage.session() as session, session.transaction():
            record = reserve_vector_apply(session, self.request.record, 1, self.service._now())
            message = session.relevance_messages.focus_page(self.case.focus)[0]
        return replace(
            current_operation_request(record),
            material=ProjectionTextMaterialRequest(
                self.request.principal,
                (message.message_id,),
            ),
        )

    def test_operation_material_confirmation_rejects_independent_ownership_deletion(self):
        from tests.integration.substrate.restore.contracts.test_ownership_observations import (
            OwnershipObservationContract,
        )

        request = self._material_operation()
        committed = []

        def delete():
            with self.case.storage.session() as session, session.transaction():
                OwnershipObservationContract.delete_projection(self, session, self.case.focus)
            committed.append(True)

        with (
            self.assertRaises((CoreStorageUnavailable, ConversationStorageError)),
            self.provider.projection_operation_session(
                request,
                readonly=True,
                expected_history=self.history,
            ) as (_session, _scope, current),
        ):
            before = current.read().material
            self.assertIsNotNone(before[0].ownership)
            with ThreadPoolExecutor(max_workers=1) as executor:
                executor.submit(delete).result(timeout=15)
            # This remains the old native snapshot. It cannot be released
            # as fresh authority after independent confirmation sees deletion.
            self.assertEqual(current.read().material, before)
        self.assertEqual(committed, [True])

    def test_operation_material_confirmation_does_not_pin_mutable_title_metadata(self):
        from importlib import import_module

        request = self._material_operation()

        def rename_projection():
            with self.case.storage.session() as session, session.transaction():
                table = (
                    "[__core__].[conversation_agent_sessions]"
                    if self.dialect == "sqlserver"
                    else ("conversation_agent_sessions")
                )
                bind = (
                    ":conversation_id"
                    if self.dialect in ("sqlite", "oracle")
                    else "%(conversation_id)s"
                )
                sql = f"UPDATE {table} SET title_override='Synthetic changed title' WHERE conversation_id={bind}"
                values = {"conversation_id": self.case.focus}
                if self.dialect in ("sqlite", "postgresql"):
                    session._connection.execute(sql, values).close()
                else:
                    import_module(
                        f"branespace.data_layer.{self.dialect}.database.statements"
                    ).execute(
                        session._connection,
                        sql,
                        values,
                    )

        with self.provider.projection_operation_session(
            request,
            readonly=True,
            expected_history=self.history,
        ) as (_session, _scope, current):
            before = current.read().material
            with ThreadPoolExecutor(max_workers=1) as executor:
                executor.submit(rename_projection).result(timeout=15)
            self.assertEqual(current.read().material, before)
        self.assertTrue(current.unchanged())

    def test_closed_text_revocation_between_stages_denies_before_source_and_worker(self):
        from branespace.app.services.relevance.maintenance.contracts import (
            RelevanceEmbeddingPermissionNeeded,
        )
        from branespace.app.services.relevance.runtime.planner_facts import (
            try_revalidate_text_operation,
        )

        invoker, errors = self.service._worker_invoker, []
        provider = invoker._storage.provider
        acquire = type(provider).projection_planning_currentness_facts
        revoked = False

        def observe(instance, request, **options):
            nonlocal revoked
            facts = acquire(instance, request, **options)
            if instance is provider and not revoked:
                self.assertIsNone(facts.source)
                with self.case.storage.session() as session, session.transaction() as scope:
                    ScopedPermissionGrantService(
                        grants=session.scoped_permissions,
                        events=session.events,
                        transactions=session,
                    ).revoke_in_current_transaction(
                        scope=scope,
                        **asdict(self.child_grant),
                        actor_id=None,
                    )
                revoked = True
            return facts

        def invoke(**values):
            try:
                return try_revalidate_text_operation(
                    invoker._planner,
                    record=values["record"],
                    prepared=values["prepared"],
                    operation=values["operation"],
                    require_exact_target=values["require_exact_target"],
                    items=values["request"].payload.get("items", ()),
                    tombstones=values["request"].payload.get("tombstones", ()),
                )
            except Exception as error:
                errors.append(error)
                raise

        with (
            patch.object(type(provider), "projection_planning_currentness_facts", observe),
            patch.object(invoker, "invoke", invoke),
            patch.object(read, "_acquire_source", wraps=read._acquire_source) as source,
        ):
            self.service.run_once()
        self.assertTrue(revoked)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], RelevanceEmbeddingPermissionNeeded)
        source.assert_not_called()
        self.assertFalse(self.case.call_log.exists())

    def test_fresh_text_source_preserves_append_growth_but_rejects_archive_change_back(self):
        from types import SimpleNamespace

        from branespace.app.services.relevance.maintenance.contracts import (
            RelevanceHostProjectionMaintenanceUnavailable,
        )
        from branespace.app.services.relevance.runtime.planner_facts import (
            _validate_closed_text_source,
        )
        from branespace.kernel.ports.relevance.planning_current import (
            ProjectionPlanningMessageRequest,
        )
        from tests.integration.relevance.custody.test_selected_sources import (
            SelectedSourcesContract,
        )

        with self.case.storage.session(readonly=True) as session, session.read_snapshot():
            revision, _ = session.relevance_messages.current_revision()
            message = session.relevance_messages.focus_page(self.case.focus)[0]
        self.request = replace(
            self.request,
            messages=ProjectionPlanningMessageRequest(
                (message.message_id,),
                revision,
            ),
        )
        first = self.acquire()
        before = self.acquire(expected_fixed=first.fixed)
        operation = SimpleNamespace(target_corpus_revision=revision)
        _validate_closed_text_source(before.source, self.request, operation, True)
        self.case.message(self.case.focus, text="Synthetic append-only source growth")
        changed = self.acquire()
        grown = self.acquire(expected_fixed=changed.fixed)
        _validate_closed_text_source(grown.source, self.request, operation, True)
        self.assertEqual(len(grown.source.growth), 1)
        for mutation in ("archive", "restore"):
            SelectedSourcesContract.mutate(self.case, self.case.focus, mutation)
        changed_back = self.acquire()
        restored = self.acquire(expected_fixed=changed_back.fixed)
        self.assertTrue(dict(restored.source.messages)[message.message_id].eligible)
        with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable):
            _validate_closed_text_source(restored.source, self.request, operation, True)

    def test_warm_fixed_facts_reuse_keeps_source_count_fresh_and_detached(self):
        cold = self.acquire()
        self.assertIsNone(cold.source)
        self.assertEqual(cold.fixed.durable, self.request.record)
        self.assertTrue(
            all(
                value.record.status is ScopedPermissionGrantStatus.ACTIVE
                for value in cold.fixed.authority.scoped_grants
            )
        )
        with patch.object(read, "_acquire_fixed", wraps=read._acquire_fixed) as fixed:
            warm = self.acquire(expected_fixed=cold.fixed)
            self.assertEqual(warm.fixed, cold.fixed)
            self.assertEqual(warm.source.counts, (1,))
            self.assertIsNot(warm.fixed, cold.fixed)
            fixed.assert_not_called()
        # Source content/revision is deliberately outside retained fixed facts.
        self.case.message(self.case.focus, text="A new independently committed source item")
        changed = self.acquire(expected_fixed=cold.fixed)
        # Its observed runtime cursor changes even though permissions did not.
        # Host policy must revalidate the new raw DTO before counting.
        self.assertIsNone(changed.source)
        refreshed = self.acquire(expected_fixed=changed.fixed)
        self.assertEqual(refreshed.source.counts, (2,))
        self.assertGreater(refreshed.source.corpus_revision, warm.source.corpus_revision)
        self.assertFalse(self.case.call_log.exists())

    def test_between_stage_revocation_returns_new_facts_before_counting(self):
        before = self.acquire()
        with self.case.storage.session() as session, session.transaction() as scope:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session,
            ).revoke_in_current_transaction(
                scope=scope,
                **asdict(self.child_grant),
                actor_id=None,
            )
        with patch.object(
            read, "_acquire_source", side_effect=AssertionError("revocation counted source")
        ) as count:
            current = self.acquire(expected_fixed=before.fixed)
        count.assert_not_called()
        self.assertIsNone(current.source)
        self.assertIs(
            current.fixed.authority.scoped_grants[1].record.status,
            ScopedPermissionGrantStatus.REVOKED,
        )
        self.assertFalse(self.case.call_log.exists())

    def test_foreign_expected_selectors_are_rejected_before_native_acquisition(self):
        before = self.acquire()
        foreign = replace(
            before.fixed,
            request=replace(
                self.request,
                principal=PrincipalScope(
                    self.request.principal.private_space_id,
                    self.request.principal.principal_id,
                ),
            ),
        )
        with (
            patch.object(
                type(self.provider),
                "phase_session",
                side_effect=AssertionError("foreign acquired"),
            ) as acquire,
            self.assertRaises(ValueError),
        ):
            self.acquire(expected_fixed=foreign)
        acquire.assert_not_called()

    def test_projection_only_change_invalidates_fixed_facts_without_event_append(self):
        before = self.acquire()
        record = self.request.record
        with self.case.storage.session() as session, session.transaction():
            session.relevance_projections.coalesce_target(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                expected_target_revision=record.checkpoint.target_revision,
                target_corpus_revision=record.checkpoint.target_corpus_revision + 1,
                now="2026-11-01T12:00:00.000Z",
            )
        with patch.object(
            read, "_acquire_source", side_effect=AssertionError("changed projection counted")
        ) as count:
            changed = self.acquire(expected_fixed=before.fixed)
        count.assert_not_called()
        self.assertIsNone(changed.source)
        self.assertEqual(changed.fixed.authority.cursor, before.fixed.authority.cursor)
        self.assertGreater(
            changed.fixed.durable.checkpoint.target_revision,
            before.fixed.durable.checkpoint.target_revision,
        )

    def test_regressed_clock_withholds_facts_and_discards_retained_payload(self):
        before = self.acquire()
        original, clocks = read.read_committed_revision, []

        def capture(*args, **kwargs):
            clock = original(*args, **kwargs)
            clocks.append(clock)
            return clock

        with patch.object(read, "read_committed_revision", capture):
            self.acquire(expected_fixed=before.fixed)
        self.assertEqual(len(clocks), 1)
        self.assertIsNotNone(clocks[0])
        regressed = 0 if type(clocks[0]) is int else (clocks[0][0], *(0 for _ in clocks[0][1:]))
        with (
            patch.object(read, "read_committed_revision", return_value=regressed),
            patch.object(read, "_acquire_source", side_effect=AssertionError("regressed counted")),
            self.assertRaises(TransactionScopeError),
        ):
            self.acquire(expected_fixed=before.fixed)
        with patch.object(read, "_acquire_fixed", wraps=read._acquire_fixed) as fixed:
            self.acquire()
        self.assertEqual(fixed.call_count, 1)

    def test_source_commit_between_clock_and_count_cannot_mix_observation_cuts(self):
        before = self.acquire()
        original = read._acquire_source
        cuts, committed = [], []

        def changed_source(session, request, fixed):
            phase = session.transactions._storage_phase
            self.assertIsNotNone(phase)
            self.assertIsNone(phase.scope)
            with ThreadPoolExecutor(max_workers=1) as independent:
                try:
                    independent.submit(
                        self.case.message,
                        self.case.focus,
                        text="Source commit during the prior read snapshot",
                    ).result(timeout=60)
                except ConversationStorageError:
                    # SQLite's supported DELETE journal prevents a concurrent
                    # writer from committing while this original read is live.
                    if self.dialect != "sqlite":
                        raise
                    committed.append(False)
                else:
                    committed.append(True)
            result = original(session, request, fixed)
            self.assertIs(session.transactions._storage_phase, phase)
            cuts.append(result)
            return result

        old_cut = None
        with (
            patch.object(read, "_acquire_source", changed_source),
            suppress(ConversationStorageError, CoreStorageUnavailable, TransactionScopeError),
        ):
            # An independently changed release witness may withhold the whole result.
            old_cut = self.acquire(expected_fixed=before.fixed)
        self.assertEqual(committed, [self.dialect != "sqlite"])
        self.assertEqual(len(cuts), 1)
        self.assertEqual(cuts[0].counts, (1,))
        if old_cut is not None:
            self.assertEqual(old_cut.fixed, before.fixed)
            self.assertEqual(old_cut.source, cuts[0])
        if self.dialect == "sqlite":
            self.case.message(self.case.focus, text="Source commit after read custody releases")
        current = self.acquire(expected_fixed=before.fixed)
        self.assertIsNone(current.source)
        after = self.acquire(expected_fixed=current.fixed)
        self.assertEqual(after.source.counts, (2,))
        self.assertGreater(after.source.corpus_revision, cuts[0].corpus_revision)


class SQLitePlanningCurrentnessTests(PlanningCurrentnessContract, unittest.TestCase):
    fixture_type = fixture.SQLiteSelectedWorkerTests
    dialect = "sqlite"

    def test_native_cleanup_failure_withholds_result_and_retires_known_fixed_facts(self):
        from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        owner = SQLiteConnectionOwner(self.case.storage.path)
        provider = replace(self.case.storage, connection_owner=owner)
        try:
            before = provider.projection_planning_currentness_facts(self.request)
            self.assertTrue(owner.fact_retention._entries)
            with (
                patch.object(
                    SQLiteUnitOfWork, "retire", side_effect=RuntimeError("synthetic cleanup")
                ),
                self.assertRaises(ConversationStorageError),
            ):
                provider.projection_planning_currentness_facts(
                    self.request,
                    expected_fixed=before.fixed,
                )
            self.assertFalse(owner.fact_retention._entries)
            with self.assertRaises(ConversationStorageError):
                provider.projection_planning_currentness_facts(self.request)
        finally:
            with self.assertRaises(CoreStorageUnavailable):
                owner.close()


class PostgreSQLPlanningCurrentnessTests(PlanningCurrentnessContract, unittest.TestCase):
    fixture_type = fixture.PostgreSQLSelectedWorkerTests
    dialect = "postgresql"


@unittest.skipUnless(fixture.MYSQL_AVAILABLE, fixture.MYSQL_REQUIRED)
class MySQLPlanningCurrentnessTests(PlanningCurrentnessContract, unittest.TestCase):
    fixture_type = fixture.MySQLSelectedWorkerTests
    dialect = "mysql"


@unittest.skipUnless(fixture.ORACLE_AVAILABLE, fixture.ORACLE_REQUIRED)
class OraclePlanningCurrentnessTests(PlanningCurrentnessContract, unittest.TestCase):
    fixture_type = fixture.OracleSelectedWorkerTests
    dialect = "oracle"


@unittest.skipUnless(fixture.SQLSERVER_AVAILABLE, fixture.SQLSERVER_REQUIRED)
class SQLServerPlanningCurrentnessTests(PlanningCurrentnessContract, unittest.TestCase):
    fixture_type = fixture.SQLServerSelectedWorkerTests
    dialect = "sqlserver"
