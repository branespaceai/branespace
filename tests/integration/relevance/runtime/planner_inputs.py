"""Shared selected-storage checks for inputs owned across maintenance stages."""

import asyncio
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.management.settings.commands import replace_plugin_settings
from branespace.app.services.relevance.maintenance import planning
from branespace.app.services.relevance.maintenance.authorization import (
    observe_maintenance_authorization,
)
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceEmbeddingPermissionNeeded,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionRouteDrifted,
)
from branespace.app.services.relevance.runtime import embedding_plans
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.support.models import embedding_provider as embedding


class PlannerStageInputsContract:
    def test_reconcile_reads_host_inputs_once_and_releases_native_leases_before_providers(self):
        import inspect
        import sys

        from branespace.app.services.relevance.maintenance import runtime
        from branespace.data_layer.transactions.connections import ConnectionOwner

        self.prepare(text_only_source=True)
        authorization = self.authorize()
        self.resolver._embedding_bindings._prepared = None
        service = self.composition.maintenance_runtime.service
        loaded = self.mounted.loading_result
        codes = {
            inspect.unwrap(reference.resolver).__code__: "metadata"
            for reference in loaded.model_provider_option_resolvers
        }
        codes.update(
            {
                inspect.unwrap(facet._handler).__code__: "planner"
                for facet in loaded.relevance_host_projection_planner_runtime_facets
            }
        )
        self.assertEqual(set(codes.values()), {"metadata", "planner"})
        prefix, phase_counts, owners, entries = [], [], set(), []
        original_prefix = runtime._reconcile_host_inputs
        original_phase = type(self.storage).phase_session
        original_lease = ConnectionOwner.lease

        def host_inputs(owner):
            prefix.append(0)
            try:
                return original_prefix(owner)
            finally:
                phase_counts.append(prefix.pop())

        def phase(provider, *args, **kwargs):
            if prefix:
                prefix[-1] += 1
            return original_phase(provider, *args, **kwargs)

        def lease(owner, *args, **kwargs):
            owners.add(owner)
            return original_lease(owner, *args, **kwargs)

        def observe(frame, event, _argument):
            if event == "call" and frame.f_code in codes:
                entries.append((codes[frame.f_code], sum(owner.state().active for owner in owners)))

        self.assertIsNone(sys.getprofile())
        with (
            patch.object(runtime, "_reconcile_host_inputs", host_inputs),
            patch.object(type(self.storage), "phase_session", phase),
            patch.object(ConnectionOwner, "lease", lease),
        ):
            sys.setprofile(observe)
            try:
                result = service.reconcile()
            finally:
                sys.setprofile(None)
        self.assertEqual((result.created, result.unavailable), (1, 0), result)
        self.assertEqual(phase_counts, [1])
        self.assertEqual({kind for kind, _active in entries}, {"metadata", "planner"})
        self.assertTrue(owners)
        self.assertTrue(all(active == 0 for _kind, active in entries), entries)
        route = authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            record = session.relevance_projections.get_build_for_route(route)
        self.assertIsNotNone(record)
        self.assertEqual(record.maintenance_route_digest, route)

    def test_identical_selection_reuses_payloads_with_exact_current_plugin_facts(self):
        from branespace.app.services.relevance.runtime.planner_facts import planner_configuration

        self.prepare()
        authorization = self.authorize()
        with self.resolver._embedding_bindings.scope():
            selected = self.select_preplan(authorization)
            with self.resolver._storage.read() as storage:
                lifecycle_type = type(storage.source.session.lifecycle)
                settings_type = type(storage.source.session.settings)
            original = lifecycle_type.current_activation_facts
            with (
                patch.object(
                    lifecycle_type, "current_activation_facts", autospec=True, side_effect=original
                ) as facts,
                patch.object(
                    settings_type, "_read", side_effect=AssertionError("reloaded settings payload")
                ),
                patch.object(
                    self.resolver._storage, "read", wraps=self.resolver._storage.read
                ) as reads,
                patch.object(
                    self.resolver, "_invoke_planner", side_effect=AssertionError("replanned")
                ),
                patch.object(
                    embedding_plans,
                    "resolve_projection_embedding_binding",
                    side_effect=AssertionError("repeated metadata"),
                ),
            ):
                self.assertEqual(self.select_preplan(authorization), selected)
                self.assertEqual(reads.call_count, 1)
                self.assertEqual(self.select_preplan(authorization), selected)
                self.assertEqual(reads.call_count, 2)
                self.assertTrue(facts.call_args_list)
                expected = {
                    selected.document_embedding_child.binding.provider_plugin_id,
                    authorization.sealed_route.provider.provider_plugin_id,
                }
                self.assertTrue(
                    all(
                        call.kwargs["plugin_ids"] and set(call.kwargs["plugin_ids"]) <= expected
                        for call in facts.call_args_list
                    )
                )
        from concurrent.futures import ThreadPoolExecutor

        with planner_configuration(self.resolver) as observation:
            observation.read_settings(authorization.sealed_route.provider.provider_plugin_id)
            with ThreadPoolExecutor(max_workers=1) as executor:
                result = executor.submit(observation.read_configuration, ("example.foreign",))
                with self.assertRaisesRegex(ValueError, "no longer active"):
                    result.result()
        for read in (
            lambda: observation.read_settings("example.retired"),
            lambda: observation.read_configuration(("example.retired",)),
        ):
            with self.assertRaisesRegex(ValueError, "no longer active"):
                read()
        self.assertFalse(self.call_log.exists())

    def test_catalog_reads_all_declaring_dependencies_and_ignores_ordinary_plugin_churn(self):
        from branespace.app.services.relevance.runtime.planner_facts import planner_configuration
        from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_PLUGIN_ID

        self.prepare()

        def catalog():
            with planner_configuration(self.resolver) as observation:
                lifecycle = observation.session.lifecycle
                with patch.object(
                    lifecycle, "current_activation_facts", wraps=lifecycle.current_activation_facts
                ) as read:
                    first = self.planner.source_catalogs(
                        storage=observation.storage,
                        configuration_reader=observation.read_configuration,
                    )
                    self.assertEqual(
                        first,
                        self.planner.source_catalogs(
                            storage=observation.storage,
                            configuration_reader=observation.read_configuration,
                        ),
                    )
                    self.assertEqual(read.call_count, 1)
                    ids = read.call_args.kwargs["plugin_ids"]
                    self.assertIn(MESSAGE_SOURCE_PLUGIN_ID, ids)
                    self.assertNotIn(embedding.FIXTURE_PROVIDER_PLUGIN_ID, ids)
                    return first

        before = catalog()
        disable_plugin(
            home=self.home,
            plugin_id=embedding.FIXTURE_PROVIDER_PLUGIN_ID,
            command_origin="local.cli",
            storage_provider=self.storage,
        )
        self.assertEqual(catalog(), before)
        disable_plugin(
            home=self.home,
            plugin_id=MESSAGE_SOURCE_PLUGIN_ID,
            command_origin="local.cli",
            storage_provider=self.storage,
        )
        after = catalog()
        self.assertNotEqual(after, before)
        self.assertFalse(
            any(item.source_plugin_id == MESSAGE_SOURCE_PLUGIN_ID for item in after[0])
        )

    def test_projection_only_settings_mutation_refreshes_next_planner_observation(self):
        from uuid import uuid4

        from branespace.app.services.relevance.runtime.planner_facts import planner_configuration

        self.prepare()
        plugin_id = "ai.branespace.relevance.local_vector"
        with planner_configuration(self.resolver) as observation:
            before = observation.read_settings(plugin_id)
        with self.storage.session() as session, session.transaction():
            revision = str(uuid4())
            session.settings.upsert(
                plugin_id=plugin_id,
                plugin_version=before.plugin_version,
                manifest_digest=before.manifest_digest,
                revision=revision,
                settings=before.settings,
            )
        with planner_configuration(self.resolver) as observation:
            self.assertEqual(observation.read_settings(plugin_id).revision, revision)
            self.assertNotEqual(revision, before.revision)

    def test_production_consumers_release_each_observation_before_the_next_boundary(self):
        self.prepare()
        service = self.composition.maintenance_runtime.service
        owners = (
            self.resolver._storage,
            self.planner._storage,
            service._storage,
            service._planner._storage,
            service._worker_invoker._storage,
            service._job_custody._storage,
        )
        provider = self.resolver._storage.provider
        phases, sessions = [], []
        with (
            patch.object(type(provider), "phase_session", wraps=provider.phase_session) as opened,
            self.resolver.planning_scope(),
        ):
            for owner in owners:
                with owner.read() as storage:
                    sessions.append(storage.source.session)
                    phases.append(storage.source.transactions._storage_phase)
                self.assertIsNone(storage.source.transactions._storage_phase)
            self.assertEqual(opened.call_count, len(owners))
        self.assertEqual(len({id(session) for session in sessions}), len(owners))
        self.assertEqual(len({id(phase) for phase in phases}), len(phases))
        self.assertTrue(all(phase._closed for phase in phases))

    def _stage_record(self):
        self.prepare(text_only_source=True)
        authorization = self.authorize()
        result = self.composition.maintenance_runtime.service.reconcile()
        self.assertEqual((result.created, result.unavailable), (1, 0), result)
        route = authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            record = session.relevance_projections.get_build_for_route(route)
        self.assertIsNotNone(record)
        return authorization, record

    def test_stage_preparation_shares_route_model_grant_and_count_observation(self):
        _authorization, record = self._stage_record()
        storage_type = type(self.resolver._storage)
        read, observations = storage_type.read, []

        @contextmanager
        def observed(owner):
            with read(owner) as storage:
                observations.append(storage)
                yield storage

        with (
            self.resolver.planning_scope(),
            patch.object(storage_type, "read", observed),
            patch.object(
                self.resolver, "_invoke_planner", side_effect=AssertionError("planner called")
            ),
            patch.object(
                embedding_plans,
                "resolve_projection_embedding_binding",
                side_effect=AssertionError("model metadata called"),
            ),
        ):
            prepared = self.planner.prepare_for_record(
                record, require_maintenance_authorization=self.require_maintenance
            )
        self.assertEqual(len(observations), 1)
        self.assertEqual(prepared.provider_plan.ranking_descriptor, record.ranking_descriptor)
        self.assertFalse(self.call_log.exists())

    def test_stage_preparation_recounts_growth_without_reopening_its_read(self):
        _authorization, record = self._stage_record()
        self.message(self.focus, text="A newly committed source item")
        storage_type = type(self.resolver._storage)
        read, invoke = storage_type.read, self.resolver._invoke_planner
        active, observations, requests = [], [], []

        @contextmanager
        def observed(owner):
            with read(owner) as storage:
                observations.append(storage)
                active.append(storage)
                try:
                    yield storage
                finally:
                    active.pop()

        def describe(facet, request):
            self.assertFalse(active, "A provider callback inherited a Core read snapshot")
            requests.append(request)
            return invoke(facet, request)

        with (
            self.resolver.planning_scope(),
            patch.object(storage_type, "read", observed),
            patch.object(self.resolver, "_invoke_planner", describe),
        ):
            self.planner.prepare_for_record(
                record, require_maintenance_authorization=self.require_maintenance
            )
        self.assertEqual(len(observations), 1)
        self.assertEqual([r.source_item_upper_bound for r in requests], [2])
        self.assertFalse(self.call_log.exists())

    def test_stage_preparation_checks_revocation_before_source_count(self):
        authorization, record = self._stage_record()
        self._revoke_maintenance(authorization)
        with (
            self.resolver.planning_scope(),
            patch.object(self.resolver, "_source_item_upper_bound") as count,
            patch.object(self.resolver, "_invoke_planner") as invoke,
            self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable),
        ):
            self.planner.prepare_for_record(
                record, require_maintenance_authorization=self.require_maintenance
            )
        count.assert_not_called()
        invoke.assert_not_called()

    def test_cold_stage_preparation_keeps_provider_callbacks_outside_reads(self):
        _authorization, record = self._stage_record()
        self.resolver._embedding_bindings._prepared = None
        storage_type = type(self.resolver._storage)
        read, active, callbacks = storage_type.read, [], []
        invoke, metadata = (
            self.resolver._invoke_planner,
            embedding_plans.resolve_projection_embedding_binding,
        )

        @contextmanager
        def observed(owner):
            with read(owner) as storage:
                active.append(storage)
                try:
                    yield storage
                finally:
                    active.pop()

        def provider(*arguments, **keywords):
            self.assertFalse(active)
            callbacks.append("planner")
            return invoke(*arguments, **keywords)

        def model(**arguments):
            self.assertFalse(active)
            callbacks.append("metadata")
            return metadata(**arguments)

        with (
            self.resolver.planning_scope(),
            patch.object(storage_type, "read", observed),
            patch.object(self.resolver, "_invoke_planner", provider),
            patch.object(embedding_plans, "resolve_projection_embedding_binding", model),
        ):
            self.planner.prepare_for_record(
                record, require_maintenance_authorization=self.require_maintenance
            )
        self.assertIn("planner", callbacks)
        self.assertIn("metadata", callbacks)
        self.assertFalse(self.call_log.exists())

    def test_stage_preparation_refreshes_changed_settings_without_reusing_old_inputs(self):
        _authorization, record = self._stage_record()
        replace_plugin_settings(
            home=self.home,
            plugin_source_roots=(self.catalog,),
            plugin_id=record.authorization.payload["provider_plugin_id"],
            settings=self.settings.settings,
            expected_revision=self.settings.revision,
            command_origin="local.cli",
            storage_provider=self.storage,
        )
        with (
            self.resolver.planning_scope(),
            patch.object(
                self.resolver,
                "_source_item_upper_bound",
                wraps=self.resolver._source_item_upper_bound,
            ) as count,
            patch.object(
                self.resolver, "_invoke_planner", wraps=self.resolver._invoke_planner
            ) as invoke,
        ):
            self.planner.prepare_for_record(
                record, require_maintenance_authorization=self.require_maintenance
            )
        self.assertEqual(count.call_count, 1)
        self.assertGreater(invoke.call_count, 0)
        self.assertFalse(self.call_log.exists())

    def test_stage_preparation_retires_substituted_scope_before_source_count(self):
        _authorization, record = self._stage_record()
        build = planning.build_relevance_host_projection_maintenance_authority_scope

        def changed(**arguments):
            return replace(build(**arguments), embedding_binding_digest="sha256:" + "1" * 64)

        with (
            self.resolver.planning_scope(),
            patch.object(
                planning, "build_relevance_host_projection_maintenance_authority_scope", changed
            ),
            patch.object(self.resolver, "_source_item_upper_bound") as count,
            self.assertRaises(RelevanceHostProjectionRouteDrifted),
        ):
            self.planner.prepare_for_record(
                record, require_maintenance_authorization=self.require_maintenance
            )
        count.assert_not_called()
        self.assertFalse(self.call_log.exists())

    def test_canonical_authorization_uses_successful_read_release_once(self):
        self.prepare()
        authorization = self.authorize()
        with self.resolver.planning_scope():
            self.complete(authorization)
            with (
                patch.object(self, "require_maintenance", wraps=self.require_maintenance) as checks,
                patch.object(
                    self.resolver._storage, "read", wraps=self.resolver._storage.read
                ) as reads,
            ):
                self.complete(authorization)
            self.assertEqual(checks.call_count, 1)
            self.assertIsNotNone(checks.call_args.kwargs["storage"])
            self.assertEqual(reads.call_count, 1)
        with self.resolver._storage.read() as storage:
            receipt = observe_maintenance_authorization(
                authority_scope=authorization.maintenance_authority_scope, storage=storage
            )
            self.assertFalse(storage.read_completed_unchanged())
        self.assertTrue(receipt.confirmed_at_release())
        self.assertFalse(receipt.confirmed_at_release())
        self.assertFalse(self.call_log.exists())

    def test_custom_authorizer_and_foreign_read_keep_release_callback(self):
        self.prepare()
        authorization = self.authorize()
        with self.resolver._storage.read() as storage:
            stale = self.require_maintenance(
                authorization.maintenance_authority_scope, storage=storage
            )
        for result in (None, stale):
            releases = []

            def custom(scope, *, storage=None, result=result, releases=releases):
                self.require_maintenance(scope, storage=storage)
                if storage is None:
                    releases.append(scope)
                return result

            self.planner.complete_authorization_route(
                authorization=authorization, require_maintenance_authorization=custom
            )
            self.assertEqual(releases, [authorization.maintenance_authority_scope])
        self.assertFalse(self.call_log.exists())

    def test_failed_read_cleanup_withholds_authorization_completion(self):
        self.prepare()
        authorization = self.authorize()
        original = self.resolver._storage._phase_session

        @contextmanager
        def failed_cleanup(**values):
            with original(**values) as owner:
                yield owner
            raise RuntimeError("synthetic owner cleanup failure")

        with (
            patch.object(self.resolver._storage, "_phase_session", failed_cleanup),
            self.assertRaisesRegex(RuntimeError, "synthetic owner cleanup"),
            self.resolver._storage.read() as storage,
        ):
            receipt = self.require_maintenance(
                authorization.maintenance_authority_scope, storage=storage
            )
        self.assertFalse(receipt.confirmed_at_release())
        self.assertFalse(storage.read_completed_unchanged())

    def test_metadata_change_during_resolution_cannot_publish_stage_inputs(self):
        self.prepare()
        authorization = self.authorize()
        original = embedding_plans.resolve_projection_embedding_binding

        def changed_configuration(**arguments):
            result = original(**arguments)
            replace_plugin_settings(
                home=self.home,
                plugin_source_roots=(self.catalog,),
                plugin_id=authorization.embedding_preplan.activated_provider.plugin_id,
                settings=self.settings.settings,
                expected_revision=self.settings.revision,
                command_origin="local.cli",
                storage_provider=self.storage,
            )
            return result

        with (
            patch.object(
                embedding_plans, "resolve_projection_embedding_binding", changed_configuration
            ),
            self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable),
            self.resolver.planning_scope(),
        ):
            self.select_preplan(authorization)
        self.assertIsNone(self.resolver._embedding_bindings._prepared)
        self.assertFalse(self.call_log.exists())

    def test_stages_share_pure_plan_but_read_current_source_and_grants(self):
        self.prepare(text_only_source=True)
        authorization = self.authorize()
        with self.resolver.planning_scope():
            selected = self.select_preplan(authorization)
            plan = self.complete(authorization)
        with (
            patch.object(
                embedding_plans,
                "resolve_projection_embedding_binding",
                side_effect=AssertionError("Repeated model metadata"),
            ),
            patch.object(
                self.resolver,
                "_invoke_planner",
                side_effect=AssertionError("Repeated planner"),
            ),
            patch.object(
                self.resolver,
                "_source_item_upper_bound",
                wraps=self.resolver._source_item_upper_bound,
            ) as count,
        ):
            for _ in range(2):
                with self.resolver.planning_scope():
                    self.assertEqual(self.select_preplan(authorization), selected)
                    self.assertEqual(self.complete(authorization), plan)
            self.assertEqual(count.call_count, 2)
        self.assertFalse(self.call_log.exists())

    def test_later_stage_recounts_changed_corpus_before_reusing_ranking(self):
        self.prepare(text_only_source=True)
        authorization = self.authorize()
        with self.resolver.planning_scope():
            self.select_preplan(authorization)
            self.complete(authorization)
        self.message(self.focus, text="Synthetic later-stage source change")
        with (
            patch.object(
                embedding_plans,
                "resolve_projection_embedding_binding",
                side_effect=AssertionError("Source growth repeated unchanged model metadata"),
            ),
            patch.object(
                self.resolver, "_invoke_planner", wraps=self.resolver._invoke_planner
            ) as invoke,
            self.resolver.planning_scope(),
        ):
            current = self.planner.prepare_authorization_route(
                source=authorization.source,
                records=authorization.activated_records,
                generation=authorization.generation,
            )
            self.complete(current)
            self.assertEqual(invoke.call_count, 1)
            self.assertEqual(invoke.call_args.args[1].source_item_upper_bound, 2)
        self.assertFalse(self.call_log.exists())

    def test_stage_inputs_replan_after_selected_settings_change(self):
        self.prepare()
        authorization = self.authorize()
        with self.resolver.planning_scope():
            previous = self.select_preplan(authorization)
        replace_plugin_settings(
            home=self.home,
            plugin_source_roots=(self.catalog,),
            plugin_id=previous.activated_provider.plugin_id,
            settings=self.settings.settings,
            expected_revision=self.settings.revision,
            command_origin="local.cli",
            storage_provider=self.storage,
        )
        with (
            patch.object(
                self.resolver, "_invoke_planner", wraps=self.resolver._invoke_planner
            ) as invoke,
            self.resolver.planning_scope(),
        ):
            current = self.select_preplan(authorization)
            self.assertNotEqual(current.selection_digest, previous.selection_digest)
            self.assertEqual(invoke.call_count, 1)
        self.assertFalse(self.call_log.exists())

    def test_stage_inputs_observe_revoked_model_access(self):
        self.prepare()
        authorization = self.authorize()
        with self.resolver.planning_scope():
            selected = self.select_preplan(authorization)
        authority = selected.document_embedding_child.authority_scope
        with self.storage.session() as session, session.transaction() as transaction:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session,
            ).revoke_in_current_transaction(
                scope=transaction,
                caller_plugin_id=selected.activated_provider.plugin_id,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
                authority_scope_schema_id=authority.schema_id,
                authority_scope_digest=authority.digest,
                actor_id=None,
            )
        with (
            patch.object(embedding_plans, "resolve_projection_embedding_binding") as metadata,
            self.assertRaises(RelevanceEmbeddingPermissionNeeded),
            self.resolver.planning_scope(),
        ):
            self.select_preplan(authorization)
        metadata.assert_not_called()
        self.assertFalse(self.call_log.exists())

    def test_stage_inputs_do_not_survive_provider_disable_or_runtime_stop(self):
        self.prepare()
        authorization = self.authorize()
        with self.resolver.planning_scope():
            self.select_preplan(authorization)
        disable_plugin(
            home=self.home,
            plugin_id=embedding.FIXTURE_PROVIDER_PLUGIN_ID,
            command_origin="local.cli",
            storage_provider=self.storage,
        )
        with (
            self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable),
            self.resolver.planning_scope(),
        ):
            self.select_preplan(authorization)
        asyncio.run(self.mounted.stop())
        with (
            self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable),
            self.resolver.planning_scope(),
        ):
            self.select_preplan(authorization)
        self.assertFalse(self.call_log.exists())

    def test_failed_or_older_stage_cannot_replace_published_inputs(self):
        self.prepare()
        authorization = self.authorize()
        owner = self.resolver._embedding_bindings
        with self.resolver.planning_scope():
            self.select_preplan(authorization)
        original = owner._prepared
        with (
            self.assertRaisesRegex(RuntimeError, "synthetic stage"),
            self.resolver.planning_scope(),
        ):
            self.select_preplan(replace(authorization, generation=authorization.generation + 1))
            raise RuntimeError("synthetic stage failure")
        self.assertIs(owner._prepared, original)
        # Two overlapping observations finish in the reverse order. The older
        # owner's completion must not replace inputs published by the later one.
        with self.resolver.planning_scope():
            self.select_preplan(authorization)
            with self.resolver.planning_scope():
                self.select_preplan(replace(authorization, generation=authorization.generation + 1))
            newer = owner._prepared
            self.assertIsNot(newer, original)
        self.assertIs(owner._prepared, newer)
        self.assertFalse(self.call_log.exists())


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
