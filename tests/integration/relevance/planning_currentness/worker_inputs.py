"""Selected storage inputs for worker planning and verification."""

import asyncio
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceEmbeddingPermissionNeeded,
    RelevanceHostProjectionMaintenanceUnavailable,
)
from branespace.app.services.relevance.runtime import embedding_plans
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService


class WorkerCurrentInputsContract:
    """Actual worker acquisition and planner currentness share one live observation."""

    def _promoted_selection_inputs(self):
        service, authorization = self.start()
        self.finish(service, authorization)
        self.message(self.focus, text="Synthetic append after completed projection")
        (source,), records = self.planner.source_catalogs()
        current = self.planner.prepare_authorization_route(
            source=source, records=records.get(source.source_plugin_id, ()), generation=None
        )
        route = current.source_coordinate.maintenance_route_digest(current.sealed_route)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            promoted = session.relevance_projections.get_promoted_for_route(route)
        self.assertIsNotNone(promoted)
        return dict(
            sealed_route=current.sealed_route,
            source_coordinate=current.source_coordinate,
            generation=current.generation,
            reuse_record=promoted,
        )

    def test_promoted_selection_retains_only_the_unchanged_current_recipe(self):
        from branespace.app.services.relevance.runtime.planner_facts import planner_configuration
        from branespace.app.services.relevance.runtime.projection_compatibility import (
            can_retain_current_selection,
        )

        inputs = self._promoted_selection_inputs()
        with self.resolver.planning_scope():
            selected = self.resolver._select_embedding(**inputs)
            with (
                planner_configuration(self.resolver) as observation,
                patch.object(self.resolver, "_invoke_planner", side_effect=AssertionError("I/O")),
                patch.object(
                    embedding_plans,
                    "resolve_projection_embedding_binding",
                    side_effect=AssertionError("metadata inside snapshot"),
                ),
            ):
                self.assertIs(
                    self.resolver._select_embedding(**inputs, configuration=observation), selected
                )
                for changes in (
                    dict(generation=inputs["generation"] + 1),
                    dict(reuse_source_proof=object()),
                    dict(source_coordinate=replace(inputs["source_coordinate"], corpus_revision=0)),
                ):
                    with self.subTest(changes=tuple(changes)):
                        self.assertIsNone(
                            self.resolver._select_embedding(
                                **(inputs | changes), configuration=observation
                            )
                        )
                self.assertIs(
                    self.resolver._select_embedding(**inputs, configuration=observation), selected
                )
            criteria = {key: value for key, value in inputs.items() if key != "generation"}
            criteria["reuse_source_proof"] = None
            for changed in (
                replace(selected, target=replace(selected.target, model_id="synthetic.other")),
                replace(
                    selected,
                    binding=replace(
                        selected.binding, caller_activated_manifest_digest="sha256:" + "f" * 64
                    ),
                ),
                replace(
                    selected,
                    compatible_promoted_generation=(
                        inputs["reuse_record"].as_promoted_base_generation()
                    ),
                ),
            ):
                self.assertFalse(can_retain_current_selection(selected=changed, **criteria))
            criteria["source_coordinate"] = replace(
                inputs["source_coordinate"], privacy_scope_digest="sha256:" + "f" * 64
            )
            self.assertFalse(can_retain_current_selection(selected=selected, **criteria))
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_promoted_selection_observes_revocation_before_reusing_recipe(self):
        from branespace.app.services.relevance.runtime.planner_facts import planner_configuration

        inputs = self._promoted_selection_inputs()
        with self.resolver.planning_scope():
            selected = self.resolver._select_embedding(**inputs)
            authority = selected.authority_scope
            with self.storage.session() as session, session.transaction() as transaction:
                ScopedPermissionGrantService(
                    grants=session.scoped_permissions,
                    events=session.events,
                    transactions=session,
                ).revoke_in_current_transaction(
                    scope=transaction,
                    caller_plugin_id=selected.facts.activated_provider.plugin_id,
                    capability_name=MODEL_EMBED_CAPABILITY_NAME,
                    risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
                    authority_scope_schema_id=authority.schema_id,
                    authority_scope_digest=authority.digest,
                    actor_id=None,
                )
            with (
                self.assertRaises(RelevanceEmbeddingPermissionNeeded),
                planner_configuration(self.resolver) as observation,
                patch.object(self.resolver, "_invoke_planner", side_effect=AssertionError("I/O")),
            ):
                self.resolver._select_embedding(**inputs, configuration=observation)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_promoted_selection_cannot_survive_mounted_runtime_retirement(self):
        from branespace.app.services.relevance.runtime.planner_facts import planner_configuration

        inputs = self._promoted_selection_inputs()
        source = self.planner.source_catalogs()[0][0]
        with self.resolver.planning_scope():
            self.resolver._select_embedding(**inputs)
            asyncio.run(self.mounted.stop())
            with (
                self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable),
                planner_configuration(self.resolver) as observation,
                patch.object(self.resolver, "_invoke_planner", side_effect=AssertionError("I/O")),
            ):
                self.resolver.resolve_embedding_preplan(
                    source=source,
                    **inputs,
                    configuration=observation,
                )
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def prepared_operation(self):
        _service, authorization = self.start()
        route = authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            record = session.relevance_projections.get_build_for_route(route)
        prepared = self.planner.prepare_for_record(
            record, require_maintenance_authorization=self.require_maintenance
        )
        return record, prepared

    def revalidate_operation(self, record, prepared):
        return self.planner.revalidate_prepared(
            record=record,
            prepared=prepared,
            require_maintenance_authorization=self.require_maintenance,
        )

    def test_revalidation_checks_the_exact_plan_without_selecting_it_again(self):
        record, prepared = self.prepared_operation()
        with (
            self.resolver._embedding_bindings.scope(),
            patch.object(
                self.planner,
                "_resolve_embedding_preplan",
                side_effect=AssertionError("currentness must not reconstruct its input plan"),
            ),
        ):
            # The first check resolves cold model metadata; the next uses the
            # attempt's retained metadata. Both must validate the same target.
            current = self.revalidate_operation(record, prepared)
            self.assertEqual(current.provider_plan, prepared.provider_plan)
            self.message(self.focus, text="Synthetic message arriving after plan preparation")
            current = self.revalidate_operation(record, prepared)
            self.assertGreater(
                current.source_coordinate.corpus_revision,
                prepared.source_coordinate.corpus_revision,
            )
            self.assertEqual(current.provider_plan, prepared.provider_plan)
        self.assertFalse(self.call_log.exists(), "revalidation performed an embedding")

    def test_worker_currentness_owns_one_shared_observation_and_release_check(self):
        service, _authorization = self.start()
        invoker = service._worker_invoker
        current = invoker._require_operation_current
        storage_type = type(self.resolver._storage)
        read = storage_type.read
        read_operation = storage_type.read_operation
        observations = []

        def verify(**values):
            acquired = []

            @contextmanager
            def observe(storage):
                with read(storage) as selected:
                    acquired.append(selected)
                    yield selected

            @contextmanager
            def observe_operation(storage, request):
                with read_operation(storage, request) as selected:
                    acquired.append(selected)
                    yield selected

            with (
                patch.object(storage_type, "read", observe),
                patch.object(storage_type, "read_operation", observe_operation),
            ):
                result = current(**values)
            observations.append(len(acquired))
            return result

        with patch.object(invoker, "_require_operation_current", verify):
            result = service.run_once()
        self.assertEqual(str(result.state), "applied", result)
        self.assertTrue(observations)
        self.assertEqual(
            set(observations),
            {1},
            "One coherent input observation independently confirms the grant at release.",
        )
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_shared_currentness_withholds_result_if_counting_is_overtaken_by_revocation(self):
        record, prepared = self.prepared_operation()
        authorize = self.require_maintenance
        cardinality = self.resolver._source_item_upper_bound
        counted, revoked = False, False

        def count(**values):
            nonlocal counted
            result = cardinality(**values)
            counted = True
            return result

        def authorize_release(authority, *, storage=None):
            nonlocal revoked
            if storage is None and counted and not revoked:
                self.revoke(prepared)
                revoked = True
            return authorize(authority, storage=storage)

        with self.resolver._embedding_bindings.scope():
            self.revalidate_operation(record, prepared)
            with (
                patch.object(self, "require_maintenance", authorize_release),
                patch.object(self.resolver, "_source_item_upper_bound", count),
                self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable),
            ):
                self.revalidate_operation(record, prepared)
            self.assertTrue(counted and revoked)
        self.assertFalse(self.call_log.exists())

    def test_coordination_admission_does_not_reclassify_started_or_unknown_work(self):
        from branespace.app.services.relevance.maintenance.custody import _ProjectionAdmissionBusy
        from branespace.kernel.ports.substrate.transactions import (
            TransactionAdmissionBusy,
            TransactionError,
            TransactionOutcomeUnknownError,
        )

        service, _ = self.start()
        for error in (
            TransactionAdmissionBusy("already entered"),
            TransactionOutcomeUnknownError("unknown"),
        ):
            with self.subTest(error=type(error).__name__):
                with (
                    self.assertRaises(TransactionError) as caught,
                    service._write_projection() as selected,
                ):
                    job = selected.jobs.create_job_in_current_transaction(
                        scope=selected.scope,
                        job_type="synthetic.admission.body",
                        payload={},
                        actor_id=None,
                    )
                    raise error
                self.assertNotIsInstance(caught.exception, _ProjectionAdmissionBusy)
                if type(error) is TransactionOutcomeUnknownError:
                    self.assertIs(caught.exception, error)
                with self.storage.session(readonly=True) as session, session.read_snapshot():
                    self.assertIsNone(session.runtime.get_job(job.id))
        self.assertFalse(self.call_log.exists())

    def test_currentness_replans_changed_cardinality_outside_the_host_observation(self):
        record, prepared = self.prepared_operation()
        storage_type = type(self.resolver._storage)
        read = storage_type.read
        invoke = self.resolver._invoke_planner
        active, requests = [], []

        @contextmanager
        def observe(storage):
            with read(storage) as selected:
                active.append(selected)
                try:
                    yield selected
                finally:
                    active.pop()

        def outside_observation(facet, request):
            self.assertFalse(active, "provider planner ran inside the host observation")
            requests.append(request)
            return invoke(facet, request)

        with self.resolver._embedding_bindings.scope():
            self.revalidate_operation(record, prepared)
            self.message(self.focus, text="Synthetic new message changes the ranking request")
            with (
                patch.object(storage_type, "read", observe),
                patch.object(self.resolver, "_invoke_planner", outside_observation),
            ):
                current = self.revalidate_operation(record, prepared)
            self.assertEqual(len(requests), 1)
            self.assertEqual(
                requests[0].source_item_upper_bound, 2 * len(prepared.source.semantic_facets)
            )
            self.assertEqual(current.provider_plan, prepared.provider_plan)
        self.assertFalse(self.call_log.exists())
