"""Unmodified first-party Memory installation, activation and selected-store use."""

import asyncio
import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.app.services.memory.management.service import MemoryManagerService
from branespace.app.services.memory.operation_authority.authority_commands import (
    grant_memory_observe_authority,
    grant_memory_recall_authority,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
)
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
)
from branespace.app.services.memory.operation_coordination.active_generation.participant_materialization import (
    _materialize_memory_observe_participant,
    _materialize_memory_recall_participant,
)
from branespace.app.services.memory.operation_invocations.observe_execution import (
    _invoke_memory_observe_participant,
)
from branespace.app.services.memory.operation_invocations.recall_execution import (
    _invoke_memory_recall_participant,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_management import (
    MemoryItemForgetRequest,
    MemoryItemsQueryRequest,
)
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner
from tests.integration.relevance.storage.fixture import (
    MySQLVectorFixture,
    PostgreSQLVectorFixture,
    SQLiteVectorFixture,
    SQLServerVectorFixture,
)
from tests.support.memory.operations import operation_plan_dependencies as dependencies
from tests.support.memory.providers.installed import PLUGIN_ID, PROPOSITION, build_fixture, source
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


class InstalledMemoryContract:
    def initialize_plugin(self):
        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        build_fixture(self)
        self.owner = MemoryCorpusOwner(PLUGIN_ID, "fixture.memory.scope.r" + uuid4().hex)
        self.private = self.home / "data" / "plugins" / PLUGIN_ID / "plugin.sqlite3"
        self.assertFalse(self.private.exists(), "Activation created a second database")

    def materialize(self, kind):
        values = dict(
            provider_id=PLUGIN_ID + "." + kind,
            participant_ordinal=0,
            participant_required=True,
            memory_scope=MemoryScopeProfile(self.owner.memory_scope_id),
            recipient=MemoryRecipientProfile("fixture.memory.recipient.agent.v1"),
            downstream_flow=MemoryDownstreamFlowProfile("fixture.memory.flow.agent_model.v1"),
            policy=MemoryPolicyProfile("agent.memory_policy.persistence_admitted.v1"),
            limits=MemoryLimitsProfile("agent.memory_limits.bounded.v1"),
            dependency_id="fixture.memory.installed." + kind,
        )
        if kind == "observe":
            # This existing test helper derives a retention binding from the
            # admitted runtime. Only its fixture owner constant is substituted.
            with patch.object(dependencies, "PROVIDER_ONE_PLUGIN_ID", PLUGIN_ID):
                values["retention_inference"] = dependencies._retention_dependency_from_runtime(
                    self.mounted.loading_result
                )
            selection = _MemoryObservePrebindingSelection(**values)
            materialize = _materialize_memory_observe_participant
        else:
            selection = _MemoryRecallPrebindingSelection(**values)
            materialize = _materialize_memory_recall_participant
        return materialize(
            home=self.home,
            plugin_source_roots=self.mounted.runtime_inspection.source_roots,
            mounted_runtime=self.mounted,
            caller_plugin_id=source.CALLER_PLUGIN_ID,
            selection=selection,
            operation_nonce=str(uuid4()),
        )

    def grant(self, participant, kind):
        grant = (
            grant_memory_observe_authority if kind == "observe" else grant_memory_recall_authority
        )
        grant(
            storage_provider=self.provider,
            home=self.home,
            caller_plugin_id=source.CALLER_PLUGIN_ID,
            selection=participant.participant.selection,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=self.mounted.runtime_inspection.source_roots,
        )

    def invoke(self, participant, kind):
        arguments = dict(
            app_home=self.home,
            plugin_source_roots=self.mounted.runtime_inspection.source_roots,
            mounted_runtime=self.mounted,
            participant=participant,
            operation_id=participant.operation_nonce,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            vault=None,
            revalidate_outer_flow=lambda: None,
        )
        if kind == "observe":
            envelope = _seal_memory_observe_envelope(
                text_inputs=("Synthetic observation",), causal_exclusion_id=str(uuid4())
            )
            return _invoke_memory_observe_participant(**arguments, envelope=envelope), envelope
        return _invoke_memory_recall_participant(
            **arguments, text_inputs=("Synthetic query",), parent_operation_id=str(uuid4())
        )

    def assert_no_sidecar(self):
        self.assertFalse(self.private.exists())
        self.assertEqual(list(self.private.parent.parent.rglob("*.sqlite3")), [])

    def test_candidate_participant_read_reuses_metadata_and_refreshes_authority(self):
        from threading import Thread

        from branespace.app.services.memory.operation_authority.authority_commands import (
            revoke_memory_observe_authority,
            revoke_memory_recall_authority,
        )
        from branespace.app.services.memory.operation_coordination.plans import participant_read
        from branespace.app.services.memory.operation_coordination.plans.models import (
            MemoryOperationPlanError,
        )
        from branespace.app.services.models.embedding import bindings
        from branespace.data_layer.common.transactions.connections import ConnectionOwner
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        self.initialize_plugin()
        roots = self.mounted.runtime_inspection.source_roots
        active = []
        original_lease = ConnectionOwner.lease

        @contextmanager
        def lease(connection_owner, *args, **kwargs):
            with original_lease(connection_owner, *args, **kwargs) as value:
                active.append(value)
                try:
                    yield value
                finally:
                    active.remove(value)

        self.enterContext(patch.object(ConnectionOwner, "lease", lease))
        for kind, revoke in (
            ("observe", revoke_memory_observe_authority),
            ("recall", revoke_memory_recall_authority),
        ):
            with self.subTest(kind=kind):
                prepared = self.materialize(kind)
                self.grant(prepared, kind)
                calls = []
                original = bindings._resolve_profile_scoped_model_embedding_vector_space

                def resolve(*, calls=calls, original=original, **kwargs):
                    self.assertEqual(active, [])
                    calls.append(True)
                    return original(**kwargs)

                with patch.object(
                    bindings, "_resolve_profile_scoped_model_embedding_vector_space", resolve
                ):
                    owner = participant_read._prepare_memory_participant_read(
                        home=self.home,
                        plugin_source_roots=roots,
                        runtime_snapshot=self.mounted.loading_result,
                        participant=prepared.participant,
                        mounted_runtime=self.mounted,
                    )
                self.assertEqual(calls, [True])
                self.assertEqual(owner.participant.binding, prepared.participant.binding)
                with (
                    patch.object(
                        bindings,
                        "_resolve_profile_scoped_model_embedding_vector_space",
                        side_effect=AssertionError("Metadata callback inside warm read"),
                    ),
                    patch.object(
                        participant_read,
                        "permission_read_session",
                        wraps=participant_read.permission_read_session,
                    ) as reads,
                ):
                    for _ in range(2):
                        with owner.acquire() as (session, state):
                            session.require_coherent_read()
                            self.assertIsNone(state)
                            with self.assertRaises(MemoryOperationPlanError), owner.acquire():
                                pass
                        with self.assertRaises(TransactionScopeError):
                            session.require_coherent_read()
                        self.assertEqual(active, [])
                    self.assertEqual(reads.call_count, 2)
                    rejected = []

                    def cross_thread(*, owner=owner, rejected=rejected):
                        try:
                            with owner.acquire():
                                rejected.append(False)
                        except MemoryOperationPlanError:
                            rejected.append(True)

                    thread = Thread(target=cross_thread)
                    thread.start()
                    thread.join(timeout=5)
                    self.assertFalse(thread.is_alive())
                    self.assertEqual(rejected, [True])
                    self.assertEqual(reads.call_count, 2)
                if kind == "observe":
                    result, _ = self.invoke(prepared, kind)
                    self.assertEqual(result.invocation_state, "succeeded")
                revoke(
                    storage_provider=self.provider,
                    home=self.home,
                    caller_plugin_id=source.CALLER_PLUGIN_ID,
                    selection=prepared.participant.selection,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=roots,
                )
                with (
                    patch.object(
                        bindings,
                        "_resolve_profile_scoped_model_embedding_vector_space",
                        side_effect=AssertionError("Retained metadata was resolved again"),
                    ),
                    owner.acquire() as (_, state),
                ):
                    self.assertEqual(state, "authority_denied")

    def test_installed_plugin_retains_recalls_and_forgets_after_remount(self):
        self.initialize_plugin()
        participant = self.materialize("observe")
        self.grant(participant, "observe")
        result, envelope = self.invoke(participant, "observe")
        self.assertEqual(result.invocation_state, "succeeded", result)
        self.assertEqual(result.response.payload["disposition"], "retained")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            receipt = session.memory_corpus.read_receipt(
                owner=self.owner, observation_id=envelope.observation_id
            )
            self.assertEqual([item.proposition for item in receipt.items], [PROPOSITION])
        self.assert_no_sidecar()
        asyncio.run(self.mounted.stop())
        self.mounted = load_and_mount_plugin_runtime(
            storage_provider=self.provider, home=self.home, plugin_source_roots=(self.source_root,)
        )
        recall = self.materialize("recall")
        self.grant(recall, "recall")
        result = self.invoke(recall, "recall")
        self.assertEqual(result.invocation_state, "succeeded", result)
        self.assertEqual([item["text"] for item in result.response.payload["items"]], [PROPOSITION])
        manager = MemoryManagerService(
            app_home=self.home,
            plugin_source_roots=(self.source_root,),
            mounted_runtime=self.mounted,
            provider_plugin_id=PLUGIN_ID,
        )
        query = MemoryItemsQueryRequest.from_payload({"schema_version": 1, "limit": 25})
        items = manager.query(query).payload["items"]
        self.assertEqual([item["text"] for item in items], [PROPOSITION])
        item = receipt.items[0]
        request = MemoryItemForgetRequest.from_payload(
            {
                "schema_version": 1,
                "action_id": str(uuid4()),
                "memory_id": item.memory_id,
                "memory_scope_id": self.owner.memory_scope_id,
                "expected_revision": item.revision,
            }
        )
        self.assertEqual(manager.forget(request).payload["outcome"], "forgotten")
        self.assertEqual(manager.forget(request).payload["outcome"], "forgotten")
        self.assertEqual(manager.query(query).payload["items"], [])
        recalled = self.invoke(self.materialize("recall"), "recall")
        self.assertEqual(recalled.invocation_state, "succeeded", recalled)
        self.assertEqual(recalled.response.payload["items"], [])
        self.assert_no_sidecar()

    def test_repeated_observation_settles_without_a_second_manager_item(self):
        self.initialize_plugin()
        for disposition in ("retained", "declined"):
            participant = self.materialize("observe")
            self.grant(participant, "observe")
            result, _ = self.invoke(participant, "observe")
            self.assertEqual(result.invocation_state, "succeeded", result)
            self.assertEqual(result.response.payload["disposition"], disposition)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            items = session.memory_corpus.query_items(plugin_id=PLUGIN_ID)
            self.assertEqual([i.proposition for i in items], [PROPOSITION])

    def test_installed_plugin_requires_memory_authority_before_retaining(self):
        self.initialize_plugin()
        participant = self.materialize("observe")
        result, envelope = self.invoke(participant, "observe")
        self.assertEqual(result.invocation_state, "authority_denied")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.memory_corpus.read_receipt(
                    owner=self.owner, observation_id=envelope.observation_id
                )
            )
        self.assert_no_sidecar()


class SelectedActualPluginTests(InstalledMemoryContract, SQLiteVectorFixture, unittest.TestCase):
    def test_cold_participant_capture_joins_host_to_both_metadata_read_phases(self):
        from branespace.app.services.memory.operation_coordination.plans.participant_read import (
            _prepare_memory_participant_read,
        )
        from branespace.app.services.models.provider_options.storage import (
            _PublishedModelCurrentness,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        self.initialize_plugin()
        prepared = self.materialize("observe")
        self.grant(prepared, "observe")
        original = _PublishedModelCurrentness.require_in_session
        sessions = []

        def require_current(currentness, session):
            self.assertIsNotNone(session)
            session.require_coherent_read()
            sessions.append(session)
            return original(currentness, session)

        with patch.object(_PublishedModelCurrentness, "require_in_session", require_current):
            owner = _prepare_memory_participant_read(
                home=self.home,
                plugin_source_roots=self.mounted.runtime_inspection.source_roots,
                runtime_snapshot=self.mounted.loading_result,
                participant=prepared.participant,
                mounted_runtime=self.mounted,
            )
        self.assertIsNotNone(owner.embedding)
        self.assertEqual(len(sessions), 2)
        self.assertIsNot(sessions[0], sessions[1])
        for session in sessions:
            with self.assertRaises(TransactionScopeError):
                session.require_coherent_read()

    def test_owned_currentness_rejects_host_substitution_before_database_acquisition(self):
        from branespace.app.services.memory.operation_coordination.plans import participant_read
        from branespace.app.services.memory.operation_invocations import observe_context_values

        self.initialize_plugin()
        prepared = self.materialize("observe")
        self.grant(prepared, "observe")
        roots = self.mounted.runtime_inspection.source_roots
        owner = participant_read._prepare_memory_participant_read(
            home=self.home,
            plugin_source_roots=roots,
            runtime_snapshot=self.mounted.loading_result,
            participant=prepared.participant,
            mounted_runtime=self.mounted,
        )
        with patch.object(participant_read, "permission_read_session") as reads:
            for home, supplied_roots in ((self.home / "other", roots), (self.home, ())):
                result = observe_context_values._inspect_current_participant(
                    app_home=home,
                    plugin_source_roots=supplied_roots,
                    mounted_runtime=self.mounted,
                    participant=prepared.participant,
                    input_owner=owner,
                )
                self.assertIs(
                    result.state, observe_context_values._CurrentMemoryObserveState.UNAVAILABLE
                )
            reads.assert_not_called()

    def test_candidate_recall_ignores_an_unrelated_retention_provider_change(self):
        from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
        from branespace.app.services.memory.operation_coordination.plans.participant_read import (
            _prepare_memory_participant_read,
        )

        self.initialize_plugin()
        observed = self.materialize("observe")
        self.grant(observed, "observe")
        result, _ = self.invoke(observed, "observe")
        self.assertEqual(result.invocation_state, "succeeded")
        prepared = self.materialize("recall")
        self.grant(prepared, "recall")
        owner = _prepare_memory_participant_read(
            home=self.home,
            plugin_source_roots=self.mounted.runtime_inspection.source_roots,
            runtime_snapshot=self.mounted.loading_result,
            participant=prepared.participant,
            mounted_runtime=self.mounted,
        )
        disable_plugin(
            storage_provider=self.provider,
            home=self.home,
            plugin_id=source.MODEL_PROVIDER_PLUGIN_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        with owner.acquire() as (_, state):
            self.assertIsNone(state)

    def test_candidate_definition_is_invocation_local_and_rejects_settings_republication(self):
        from branespace.app.services.extensions.management.settings import replace_plugin_settings
        from branespace.app.services.memory.operation_coordination.plans import (
            participant_facts,
            participant_read,
        )
        from branespace.app.services.memory.operation_coordination.plans.models import (
            MemoryOperationPlanError,
        )
        from branespace.app.services.models.embedding import bindings
        from branespace.app.services.models.embedding.binding_evidence import (
            ModelEmbeddingBindingError,
        )

        self.initialize_plugin()
        prepared = self.materialize("observe")
        self.grant(prepared, "observe")
        roots = self.mounted.runtime_inspection.source_roots
        with patch.object(
            bindings,
            "_resolve_profile_scoped_model_embedding_vector_space",
            wraps=bindings._resolve_profile_scoped_model_embedding_vector_space,
        ) as definitions:
            owners = tuple(
                participant_read._prepare_memory_participant_read(
                    home=self.home,
                    plugin_source_roots=roots,
                    runtime_snapshot=self.mounted.loading_result,
                    participant=prepared.participant,
                    mounted_runtime=self.mounted,
                )
                for _ in range(2)
            )
        self.assertEqual(definitions.call_count, 2)
        self.assertIsNot(owners[0].embedding, owners[1].embedding)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            original = session.settings.get(plugin_id=PLUGIN_ID)
        replace_plugin_settings(
            storage_provider=self.provider,
            home=self.home,
            plugin_source_roots=roots,
            plugin_id=PLUGIN_ID,
            settings=original.settings,
            expected_revision=original.revision,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            runtime_snapshot=self.mounted.loading_result,
        )
        with patch.object(
            bindings,
            "_resolve_profile_scoped_model_embedding_vector_space",
            side_effect=AssertionError("Stale definition cannot be silently rebuilt"),
        ) as rebuild:
            for owner in owners:
                # Supplied facts must reject repeatedly without publishing a new cursor.
                observation = owner.embedding._route._metadata_observation
                cursor = observation.cursor
                for _ in range(2):
                    with (
                        self.assertRaises((ModelEmbeddingBindingError, MemoryOperationPlanError)),
                        owner.acquire(),
                    ):
                        pass
                    self.assertEqual(observation.cursor, cursor)
                # A full read additionally retires the definition permanently.
                with (
                    patch.object(participant_facts, "_participant_request", return_value=None),
                    self.assertRaises((ModelEmbeddingBindingError, MemoryOperationPlanError)),
                    owner.acquire(),
                ):
                    pass
                self.assertTrue(observation.invalid)
        rebuild.assert_not_called()
        self.assertEqual(self.provider.connection_owner.state().active, 0)

    def test_model_free_currentness_acquires_authority_in_one_selected_phase(self):
        from dataclasses import replace

        from branespace.app.services.extensions.runtime import ModelProviderOptionsResolverReference
        from branespace.app.services.memory.operation_contracts.bindings import (
            MemoryDependencyProfile,
        )
        from branespace.app.services.memory.operation_coordination.plans import currentness
        from branespace.app.services.memory.operation_coordination.plans.preparation import (
            prepare_memory_recall_participant,
        )
        from branespace.app.services.memory.operation_invocations import recall_context

        self.initialize_plugin()
        original = self.materialize("recall").participant
        roots = self.mounted.runtime_inspection.source_roots
        participant = prepare_memory_recall_participant(
            home=self.home,
            plugin_source_roots=roots,
            runtime_snapshot=self.mounted.loading_result,
            caller_plugin_id=source.CALLER_PLUGIN_ID,
            selection=replace(
                original.selection,
                dependency=MemoryDependencyProfile.for_recall(
                    "fixture.memory.dependencies.no_model.v1", original.provider_activation
                ),
            ),
        )
        grant_memory_recall_authority(
            storage_provider=self.provider,
            home=self.home,
            caller_plugin_id=source.CALLER_PLUGIN_ID,
            selection=participant.selection,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=roots,
        )
        with (
            patch.object(
                currentness, "permission_read_session", wraps=currentness.permission_read_session
            ) as phases,
            patch.object(
                ModelProviderOptionsResolverReference, "resolve", side_effect=AssertionError
            ) as resolver,
        ):
            current = recall_context._inspect_current_participant(
                app_home=self.home,
                plugin_source_roots=roots,
                mounted_runtime=self.mounted,
                participant=participant,
            )
        self.assertEqual(current.state, recall_context._CurrentMemoryRecallState.READY)
        self.assertEqual(current.participant.binding, participant.binding)
        self.assertEqual(phases.call_count, 1)
        resolver.assert_not_called()
        self.assertEqual(self.provider.connection_owner.state().active, 0)

    def test_metadata_callback_revocation_is_read_in_the_after_phase(self):
        from branespace.app.services.memory.operation_authority.authority_commands import (
            revoke_memory_observe_authority,
        )
        from branespace.app.services.models.provider_options import queries as model_options

        self.initialize_plugin()
        participant = self.materialize("observe")
        self.grant(participant, "observe")
        original = model_options._query_selected_model_provider_options
        revoked = []

        def resolve(**values):
            callback = values.get("resolver_callable") or values["selected"].resolver.resolve

            def invoke(query, context):
                self.assertEqual(self.provider.connection_owner.state().active, 0)
                result = callback(query, context)
                if not revoked:
                    revoked.append(True)
                    revoke_memory_observe_authority(
                        storage_provider=self.mounted.loading_result._publication_metadata.storage_provider,
                        home=self.home,
                        caller_plugin_id=source.CALLER_PLUGIN_ID,
                        selection=participant.participant.selection,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        plugin_source_roots=self.mounted.runtime_inspection.source_roots,
                    )
                return result

            return original(**{**values, "resolver_callable": invoke})

        with patch.object(model_options, "_query_selected_model_provider_options", resolve):
            result, envelope = self.invoke(participant, "observe")
        self.assertEqual(revoked, [True])
        self.assertEqual(result.invocation_state, "authority_denied")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.memory_corpus.read_receipt(
                    owner=self.owner,
                    observation_id=envelope.observation_id,
                )
            )

    def test_observe_currentness_reads_authority_once_per_outer_callback_side(self):
        from branespace.app.services.memory.operation_authority import authority_checks
        from branespace.app.services.memory.operation_invocations.observe_context import (
            _MemoryObserveContextController,
        )
        from branespace.app.services.models.provider_options import queries as model_options

        self.initialize_plugin()
        participant = self.materialize("observe")
        self.grant(participant, "observe")
        original = _MemoryObserveContextController._revalidate_current_operation
        authority = authority_checks._MemoryAuthorityRead
        original_resolve = model_options._query_selected_model_provider_options
        boundaries, resolver_leases, joined = [], [], []
        original_joined = _MemoryObserveContextController._acquire_embedding_inputs

        def resolve(**values):
            callback = values.get("resolver_callable") or values["selected"].resolver.resolve

            def invoke(query, context):
                resolver_leases.append(self.provider.connection_owner.state().active)
                return callback(query, context)

            return original_resolve(**{**values, "resolver_callable": invoke})

        with (
            patch.object(
                authority_checks,
                "_read_scoped_permission_grant_snapshot",
                wraps=authority_checks._read_scoped_permission_grant_snapshot,
            ) as reads,
            patch.object(
                authority, "acquire", autospec=True, side_effect=authority.acquire
            ) as full,
            patch.object(
                authority, "acquire_facts", autospec=True, side_effect=authority.acquire_facts
            ) as facts,
        ):

            def acquisitions():
                return reads.call_count + full.call_count + facts.call_count

            def require_current(controller, *args, **kwargs):
                before = acquisitions()
                result = original(controller, *args, **kwargs)
                if result is None:
                    boundaries.append(
                        (
                            kwargs.get("_defer_final_read", False),
                            acquisitions() - before,
                        )
                    )
                return result

            @contextmanager
            def joined_read(controller):
                before = acquisitions()
                with original_joined(controller) as value:
                    yield value
                joined.append(acquisitions() - before)

            with (
                patch.object(
                    _MemoryObserveContextController, "_acquire_embedding_inputs", joined_read
                ),
                patch.object(
                    _MemoryObserveContextController,
                    "_revalidate_current_operation",
                    require_current,
                ),
                patch.object(model_options, "_query_selected_model_provider_options", resolve),
            ):
                result, _ = self.invoke(participant, "observe")
        self.assertEqual(result.invocation_state, "succeeded")
        self.assertTrue(boundaries)
        self.assertEqual(set(boundaries), {(False, 2), (True, 1)})
        self.assertEqual(joined, [1] * sum(deferred for deferred, _ in boundaries))
        self.assertTrue(joined)
        self.assertTrue(resolver_leases)
        self.assertEqual(set(resolver_leases), {0})

    def test_database_facet_preparation_acquires_provider_identity_once(self):
        from branespace.app.services.memory.operation_databases import database_facets
        from branespace.app.services.memory.provider_databases import queries

        self.initialize_plugin()
        participant = self.materialize("observe").participant
        with patch.object(
            queries,
            "_resolve_current_memory_provider_database_evidence",
            wraps=queries._resolve_current_memory_provider_database_evidence,
        ) as acquire:
            prepared = database_facets._prepare_memory_observe_database_facet(
                home=self.home,
                plugin_source_roots=self.mounted.runtime_inspection.source_roots,
                mounted_runtime=self.mounted,
                participant=participant,
            )
        self.assertEqual(acquire.call_count, 1)
        self.assertIsNotNone(acquire.call_args.kwargs["storage_session"])
        self.assertEqual(
            prepared._provider_database.binding.provider_id, participant.binding.provider_id
        )

    def test_database_facet_entry_derives_current_participant_once(self):
        from branespace.app.services.memory.operation_databases import database_facets

        self.initialize_plugin()
        participant = self.materialize("observe")
        self.grant(participant, "observe")
        operation = database_facets._MemoryOperationDatabaseFacetOperation
        original_enter = operation.__enter__
        entry_reads = []
        with patch.object(
            database_facets,
            "_revalidate_database_facet_participant",
            wraps=database_facets._revalidate_database_facet_participant,
        ) as current:

            def enter(owner):
                before = current.call_count
                result = original_enter(owner)
                entry_reads.append(current.call_count - before)
                return result

            with patch.object(operation, "__enter__", enter):
                result, _ = self.invoke(participant, "observe")
        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(entry_reads, [1])
        # Each actual database callback still has its own currentness check;
        # construction does not replace the check after a possibly waiting fence.
        self.assertEqual(current.call_count, 4)

    def test_database_facet_joins_configuration_and_grant_to_model_read_phases(self):
        from branespace.app.services.governance.permissions import storage as permissions
        from branespace.app.services.memory.operation_authority import authority_checks
        from branespace.app.services.memory.operation_databases import database_facets
        from branespace.app.services.models.provider_options import storage

        self.initialize_plugin()
        participant = self.materialize("observe")
        self.grant(participant, "observe")
        prepared = database_facets._prepare_memory_observe_database_facet(
            home=self.home,
            plugin_source_roots=self.mounted.runtime_inspection.source_roots,
            mounted_runtime=self.mounted,
            participant=participant.participant,
        )
        with (
            patch.object(
                storage, "permission_read_session", wraps=storage.permission_read_session
            ) as phases,
            patch.object(
                permissions, "permission_read_session", side_effect=AssertionError
            ) as independent_configuration,
            patch.object(
                authority_checks,
                "_read_scoped_permission_grant_snapshot",
                side_effect=AssertionError,
            ) as independent_grant,
        ):
            current = database_facets._revalidate_database_facet_participant(prepared)
        self.assertEqual(current.binding, participant.participant.binding)
        # The metadata resolver keeps distinct before/after phases. Pure
        # configuration and grant consumers do not add their own acquisitions.
        self.assertEqual(phases.call_count, 2)
        independent_configuration.assert_not_called()
        independent_grant.assert_not_called()

    def test_authority_acquired_before_failed_phase_exit_cannot_authorize_dispatch(self):
        from branespace.app.services.memory.operation_authority import authority_checks
        from branespace.app.services.memory.operation_coordination.plans import (
            participant_facts,
            participant_read,
        )
        from branespace.kernel.ports.governance.permissions import PermissionGrantReadError

        self.initialize_plugin()
        participant = self.materialize("observe")
        self.grant(participant, "observe")
        original_read = participant_read.permission_read_session
        original_acquire = authority_checks._MemoryAuthorityRead.acquire
        acquired, failed, inspected = [], [], []
        original_inspect = authority_checks._MemoryAuthorityRead.inspect

        def inspect_authority(observation, participant):
            result = original_inspect(observation, participant)
            inspected.append(result)
            return result

        def acquire(observation, session):
            result = original_acquire(observation, session)
            acquired.append(True)
            return result

        @contextmanager
        def read(*args, **kwargs):
            with original_read(*args, **kwargs) as session:
                yield session
            if acquired:
                failed.append(True)
                raise PermissionGrantReadError("Synthetic phase completion failure.")

        with (
            # Only the full read lends a live session whose exit can fail after inspection.
            patch.object(participant_facts, "_participant_request", return_value=None),
            patch.object(participant_read, "permission_read_session", read),
            patch.object(authority_checks._MemoryAuthorityRead, "acquire", acquire),
            patch.object(
                authority_checks._MemoryAuthorityRead,
                "inspect",
                side_effect=inspect_authority,
                autospec=True,
            ) as inspect,
        ):
            result, envelope = self.invoke(participant, "observe")
        self.assertTrue(acquired)
        self.assertTrue(failed)
        inspect.assert_called_once()
        self.assertEqual(
            inspected, [authority_checks._MemoryOperationAuthorityInspectionState.READY]
        )
        self.assertEqual(result.invocation_state, "unavailable")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.memory_corpus.read_receipt(
                    owner=self.owner, observation_id=envelope.observation_id
                )
            )

    def test_desired_embedding_settings_use_one_current_phase(self):
        from branespace.app.services.memory.operation_coordination.plans import settings

        self.initialize_plugin()
        participant = self.materialize("observe").participant
        runtime = self.mounted.loading_result
        with patch.object(
            settings, "permission_read_session", wraps=settings.permission_read_session
        ) as read_phase:
            settings._revalidate_desired_embedding_settings(
                home=self.home,
                plugin_source_roots=self.mounted.runtime_inspection.source_roots,
                runtime_snapshot=runtime,
                owner_activation=participant.provider_activation,
                dependency=participant.selection.dependency,
            )
        # One coherent read supplies both schema and settings, with the actual
        # runtime's provider/history. A second helper checkout is not a boundary.
        read_phase.assert_called_once_with(
            self.home,
            runtime._publication_metadata.storage_provider,
            expected_history=runtime._publication_metadata.history,
        )


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "PostgreSQL fixture not configured"
)
class PostgreSQLInstalledMemoryTests(
    InstalledMemoryContract, PostgreSQLVectorFixture, unittest.TestCase
):
    def setUp(self):
        from tests.integration.relevance.storage.fixture import select_initialized_native_provider

        super().setUp()
        self.provider = select_initialized_native_provider(
            self, self.provider, engine="postgresql", identity=self.identity
        )


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleInstalledMemoryTests(InstalledMemoryContract, unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path

        from tests.integration.relevance.storage.fixture import select_initialized_native_provider
        from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture

        native = OracleRestoreFixture()
        self.addCleanup(native.doCleanups)
        native.setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.provider = select_initialized_native_provider(
            self, native.provider(), engine="oracle", identity=native.identity
        )


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLInstalledMemoryTests(InstalledMemoryContract, MySQLVectorFixture, unittest.TestCase):
    def setUp(self):
        from tests.integration.relevance.storage.fixture import select_initialized_native_provider

        super().setUp()
        self.provider = select_initialized_native_provider(
            self, self.provider, engine="mysql", identity=self.native.identity
        )


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerInstalledMemoryTests(
    InstalledMemoryContract, SQLServerVectorFixture, unittest.TestCase
):
    def setUp(self):
        from tests.integration.relevance.storage.fixture import select_initialized_native_provider
        from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

        super().setUp()
        # Let home initialization establish its own private Windows ACL rather
        # than adopting TemporaryDirectory's inherited parent permissions.
        self.home = self.home / "home"
        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)
        self.provider = select_initialized_native_provider(
            self, self.provider, engine="sqlserver", identity=self.native.identity
        )
