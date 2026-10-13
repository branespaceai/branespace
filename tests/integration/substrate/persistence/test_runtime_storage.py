"""Real plugin activation, registration and failure reporting on selected storage."""

import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Event
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.agents.runs.managed.runtime_contracts import (
    ManagedRuntimeContractsUnavailable,
    load_managed_runtime_contracts,
    require_managed_runtime_contracts_current,
)
from branespace.app.services.extensions.management.lifecycle import commands
from branespace.app.services.extensions.management.lifecycle.commands import (
    PluginActivationCommandError,
    PluginLifecycleExpectedIdentity,
    PluginLifecycleIdentityConflict,
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.lifecycle.queries import preflight_plugins
from branespace.app.services.extensions.runtime.loading.runtime_loading import (
    load_plugin_runtime_providers,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.extensions.plugins.active_generation_fences import (
    acquire_memory_active_generation_shared_scope_fence,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    applied_plugin_migrations,
    connect_plugin_database,
    plugin_database_path,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_MIGRATION_FAILED_EVENT_TYPE,
    PLUGIN_MIGRATION_SUCCEEDED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.operational_failures import OBSERVED
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.integration.substrate.persistence import test_conversation_storage as base
from tests.support.extensions.http_plugins import write_manifest
from tests.support.plugins.catalog import CORE_PLUGIN_SOURCE_ROOT, PLUGIN_SOURCE_ROOTS

ENGINE_PLUGIN_ID = "ai.branespace.core.agentic_engine"
MODEL_PLUGIN_ID = "ai.branespace.provider.openai"
FIXTURE_PLUGIN_ID = "ai.branespace.fixture.runtime"


class RuntimeStorageContract:
    def test_move_count_is_scoped_and_preserves_transaction_rollback(self):
        with self.provider.session() as session, session.transaction():
            job = session.runtime.create_job(job_type="fixture.run", payload={})
            first = session.runtime.create_run(job_id=job.id)
            second = session.runtime.create_run(job_id=job.id)
            self.assertEqual(session.runtime.count_moves_for_run(run_id=first.id), 0)
            for _ in range(3):
                session.runtime.create_move(run_id=first.id, move_type="fixture.move", payload={})
            session.runtime.create_move(run_id=second.id, move_type="fixture.move", payload={})
        with (
            self.provider.session() as session,
            self.assertRaisesRegex(RuntimeError, "rollback fixture"),
            session.transaction(),
        ):
            session.runtime.create_move(run_id=first.id, move_type="fixture.move", payload={})
            self.assertEqual(session.runtime.count_moves_for_run(run_id=first.id), 4)
            raise RuntimeError("rollback fixture")
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.count_moves_for_run(run_id=first.id), 3)
            self.assertEqual(session.runtime.count_moves_for_run(run_id=second.id), 1)
            self.assertEqual(len(session.runtime.read_moves_for_run(run_id=first.id, limit=1)), 1)
            with self.assertRaises(ValueError):
                session.runtime.count_moves_for_run(run_id="")

    def test_invocation_job_read_is_exact_typed_ordered_and_bounded(self):
        with self.provider.session() as session, session.transaction():
            matching = tuple(
                session.runtime.create_job(job_type="fixture.run", payload={"invocation_id": "37"})
                for _ in range(3)
            )
            for kind, value in (
                ("fixture.other", "37"),
                ("fixture.run", 37),
                ("fixture.run", "037"),
            ):
                session.runtime.create_job(job_type=kind, payload={"invocation_id": value})
        expected = tuple(sorted(matching, key=lambda job: (job.created_at, job.id)))
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            for limit in (1, 2, 10):
                self.assertEqual(
                    session.runtime.read_jobs_for_invocation(
                        job_type="fixture.run", invocation_id="37", limit=limit
                    ),
                    expected[:limit],
                )
            for limit in (0, True, 257):
                with self.subTest(limit=limit), self.assertRaises(ValueError):
                    session.runtime.read_jobs_for_invocation(
                        job_type="fixture.run", invocation_id="37", limit=limit
                    )

    def test_runtime_settings_are_readable_through_application_inspection(self):
        from branespace.app.services.substrate_inspection.settings.queries import list_settings
        from branespace.kernel.domain.governance.agent_run_policy import AgentRunPolicy

        policy = AgentRunPolicy(maximum_model_rounds=7)
        with self.provider.runtime_session() as session, session.transaction() as scope:
            session.agent_run_policy.replace_policy(
                expected_revision=None, policy=policy, scope=scope
            )
        result = list_settings(
            home=self.home,
            scope_type="capability_policy",
            scope_id="agent.run",
            storage_provider=self.reopen(),
        )
        self.assertIsNone(result.database_error)
        self.assertEqual(
            [(item.key, item.value) for item in result.settings], [("execution.v1", policy.value())]
        )

    def test_runtime_registry_source_lifecycle_and_failed_projection_are_atomic(self):
        from branespace.app.services.extensions.registry_sources import (
            delete_plugin_registry_source,
            list_plugin_registry_sources,
        )
        from branespace.kernel.services.extensions.plugin_registry_sources import (
            PluginRegistrySourceService,
        )
        from tests.integration.extensions.registry_sources.test_registry_source_persistence import (
            CREATED_AT,
            SOURCE_ID,
            source_document,
        )

        with self.provider.runtime_session() as session:
            service = PluginRegistrySourceService(
                sources=session.registry_sources, events=session.events, transactions=session
            )
            arguments = dict(
                source_id=SOURCE_ID,
                document=source_document(),
                timestamp=CREATED_AT,
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
            before = session.events.list_events()
            with (
                patch.object(
                    session.registry_sources, "_insert_trusted_keys", side_effect=LookupError
                ),
                self.assertRaises(LookupError),
            ):
                service.create(**arguments)
            self.assertEqual(session.events.list_events(), before)
            self.assertIsNone(session.registry_sources.get(SOURCE_ID))
            created = service.create(**arguments).record
        listed = list_plugin_registry_sources(home=self.home, storage_provider=self.reopen())
        self.assertEqual([source.source_id for source in listed.sources], [SOURCE_ID])
        delete_plugin_registry_source(
            home=self.home,
            source_id=SOURCE_ID,
            expected_revision=created.revision,
            command_origin="local.cli",
            storage_provider=self.reopen(),
        )
        self.assertEqual(
            list_plugin_registry_sources(home=self.home, storage_provider=self.reopen()).sources,
            (),
        )

    def test_runtime_configuration_participants_cannot_join_another_session(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        for name in ("settings_registry", "registry_sources"):
            for boundary in ("read_snapshot", "transaction"):
                for replace_during in (False, True):
                    with (
                        self.subTest(name=name, boundary=boundary, during=replace_during),
                        self.provider.runtime_session() as owner,
                        self.provider.runtime_session() as foreign,
                    ):
                        participant = getattr(foreign, name)
                        if not replace_during:
                            setattr(owner, name, participant)
                        with self.assertRaises(TransactionScopeError), getattr(owner, boundary)():
                            if replace_during:
                                setattr(owner, name, participant)
                            else:
                                self.fail("foreign participant entered the session boundary")

    def test_runtime_history_mismatch_is_rejected_before_plugin_registration(self):
        from dataclasses import replace
        from uuid import uuid4

        from branespace.kernel.domain.substrate.storage import (
            CoreHistoryAdmission,
        )
        from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError

        root = self.fixture()
        self.assertTrue(self.activate(FIXTURE_PLUGIN_ID, (root,)).activated)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(None)
        other_identity = replace(
            history.identity,
            store_id=str(uuid4()),
            history_id=str(uuid4()),
            initialization_id=str(uuid4()),
        )
        foreign = CoreHistoryAdmission(other_identity, other_identity.history_id)
        with patch(
            "branespace.app.services.extensions.runtime.loading.runtime_loading.load_runtime_contribution"
        ) as registration:
            with self.assertRaises(PluginConfigurationStorageError):
                load_plugin_runtime_providers(
                    home=self.home,
                    plugin_source_roots=(root,),
                    storage_provider=self.provider,
                    expected_history=foreign,
                )
            registration.assert_not_called()

    def test_onboarding_expansion_and_ephemeral_load_retain_selected_storage(self):
        import asyncio

        from branespace.app.services.extensions.runtime import (
            expand_mounted_onboarding_runtime,
            load_ephemeral_onboarding_runtime,
            mount_plugin_runtime,
        )

        root = self.fixture()
        manifest = root / "fixture" / "plugin.json"
        document = json.loads(manifest.read_text())
        document["id"] = MODEL_PLUGIN_ID
        manifest.write_text(json.dumps(document))
        initial = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(root,), storage_provider=self.provider
        )
        mounted = mount_plugin_runtime(home=self.home, loading_result=initial, source_roots=(root,))
        try:
            self.assertTrue(self.activate(MODEL_PLUGIN_ID, (root,)).activated)
            expanded = expand_mounted_onboarding_runtime(
                home=self.home,
                plugin_source_roots=(root,),
                mounted_runtime=mounted,
                required_plugin_ids=(MODEL_PLUGIN_ID,),
            )
            self.assertTrue(expanded.changed)
            self.assertEqual(expanded.loaded_plugin_ids, (MODEL_PLUGIN_ID,))
            publication = expanded.loading_result._publication_metadata
            self.assertIs(publication.storage_provider, self.provider)
            self.assertEqual(publication.history, initial._publication_metadata.history)
            repeated = expand_mounted_onboarding_runtime(
                home=self.home,
                plugin_source_roots=(root,),
                mounted_runtime=mounted,
                required_plugin_ids=(MODEL_PLUGIN_ID,),
            )
            self.assertFalse(repeated.changed)
            self.assertIs(repeated.loading_result, expanded.loading_result)
            ephemeral = load_ephemeral_onboarding_runtime(
                home=self.home,
                plugin_source_roots=(root,),
                required_plugin_ids=(MODEL_PLUGIN_ID,),
                storage_provider=self.provider,
            )
            self.assertEqual(ephemeral.loaded_plugin_ids, (MODEL_PLUGIN_ID,))
            self.assertIs(
                ephemeral.loading_result._publication_metadata.storage_provider, self.provider
            )
        finally:
            asyncio.run(mounted.stop())

    def test_onboarding_expansion_rejects_runtime_without_storage_publication(self):
        import asyncio

        from branespace.app.services.extensions.runtime import (
            OnboardingRuntimeExpansionError,
            PluginRuntimeLoadingResult,
            expand_mounted_onboarding_runtime,
            mount_plugin_runtime,
        )

        mounted = mount_plugin_runtime(
            home=self.home, loading_result=PluginRuntimeLoadingResult.empty(), source_roots=()
        )
        try:
            with patch(
                "branespace.app.services.extensions.runtime.mounted.onboarding_expansion."
                "load_plugin_runtime_providers"
            ) as loader:
                with self.assertRaises(OnboardingRuntimeExpansionError):
                    expand_mounted_onboarding_runtime(
                        home=self.home,
                        plugin_source_roots=(),
                        mounted_runtime=mounted,
                        required_plugin_ids=(MODEL_PLUGIN_ID,),
                    )
                loader.assert_not_called()
        finally:
            asyncio.run(mounted.stop())

    def test_capability_effect_trace_and_revocation_use_composed_storage(self):
        from branespace.app.services.governance.capabilities.invocation_traces import (
            invoke_capability_provider_with_trace,
        )
        from branespace.app.services.governance.capabilities.invocations import (
            invoke_prepared_capability_provider,
            prepare_capability_provider_invocation,
        )
        from branespace.app.services.governance.permissions.commands import (
            grant_permission,
            revoke_permission,
        )
        from tests.support.capabilities.invocation import (
            CAPTURING_CALLER_PLUGIN_ID,
            CAPTURING_CAPABILITY_NAME,
            CAPTURING_PROVIDER_ID,
            CAPTURING_PROVIDER_PLUGIN_ID,
            write_capturing_caller_fixture,
            write_capturing_provider_fixture,
        )

        root = self.home / "sources"
        write_capturing_provider_fixture(root, risk_class="high")
        write_capturing_caller_fixture(root)
        for plugin in (CAPTURING_PROVIDER_PLUGIN_ID, CAPTURING_CALLER_PLUGIN_ID):
            self.assertTrue(self.activate(plugin, (root,)).activated)
        calls = self.home / "provider-calls.log"
        arguments = dict(
            home=self.home,
            storage_provider=self.provider,
            caller_plugin_id=CAPTURING_CALLER_PLUGIN_ID,
            capability_name=CAPTURING_CAPABILITY_NAME,
            command_origin="local.cli",
        )
        invocation = dict(
            **arguments,
            plugin_source_roots=(root,),
            provider_id=CAPTURING_PROVIDER_ID,
            payload={"call_log_path": str(calls), "nested": {"items": [1]}},
        )
        denied = invoke_capability_provider_with_trace(**invocation)
        self.assertEqual(denied.invocation_result.invocation_state, "admission_denied")
        self.assertFalse(calls.exists())
        grant_permission(**arguments, risk_class="high")
        succeeded = invoke_capability_provider_with_trace(**invocation)
        self.assertEqual(succeeded.invocation_result.invocation_state, "succeeded")
        self.assertEqual(succeeded.trace_state, "recorded")
        self.assertEqual(calls.read_text(), "called\n")
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            traces = session.events.list_events_by_type(
                event_types=("kernel.capability.invocation.traced",)
            )
        self.assertEqual(
            {event.id for event in traces}, {denied.trace_event_id, succeeded.trace_event_id}
        )
        prepared = prepare_capability_provider_invocation(**invocation)
        self.assertIs(prepared._storage_provider, self.provider)
        revoke_permission(**arguments, risk_class="high")
        rejected = invoke_prepared_capability_provider(prepared)
        self.assertEqual(rejected.invocation_state, "admission_denied")
        self.assertEqual(calls.read_text(), "called\n")

    def activate(self, plugin_id, roots):
        args = dict(
            home=self.home,
            plugin_id=plugin_id,
            plugin_source_roots=roots,
            command_origin="local.cli",
            storage_provider=self.provider,
        )
        install_plugin(**args)
        enable_plugin(**args)
        return activate_plugin(**args)

    def registered_contracts(self):
        roots = (CORE_PLUGIN_SOURCE_ROOT, Path(os.environ["BRANESPACE_TEST_ENGINE_ROOT"]))
        for plugin_id in (ENGINE_PLUGIN_ID, MODEL_PLUGIN_ID):
            self.assertTrue(self.activate(plugin_id, roots).activated)
        return load_managed_runtime_contracts(
            home=self.home,
            storage_provider=self.provider,
            plugin_source_roots=roots,
            agent_provider_id=f"{ENGINE_PLUGIN_ID}.agent_run",
            model_provider_id=f"{MODEL_PLUGIN_ID}.default",
            model_id="gpt-5.6",
        )

    @unittest.skipUnless(
        os.environ.get("BRANESPACE_TEST_ENGINE_ROOT"),
        "standalone Engine/model source root was not explicitly supplied",
    )
    def test_real_managed_registration_discards_handlers_and_rechecks_publication(self):
        contracts = self.registered_contracts()
        self.assertFalse(hasattr(contracts.facts, "agent_handler"))
        self.assertFalse(hasattr(contracts.facts, "model_handler"))
        with self.provider.session() as session, session.transaction() as scope:
            self.assertIs(
                require_managed_runtime_contracts_current(session, scope, contracts),
                contracts.facts,
            )
        disable_plugin(
            home=self.home,
            plugin_id=MODEL_PLUGIN_ID,
            command_origin="local.cli",
            storage_provider=self.provider,
        )
        with (
            self.provider.session() as session,
            session.transaction() as scope,
            self.assertRaises(ManagedRuntimeContractsUnavailable),
        ):
            require_managed_runtime_contracts_current(session, scope, contracts)

    @unittest.skipUnless(
        os.environ.get("BRANESPACE_TEST_ENGINE_ROOT"),
        "standalone Engine/model source root was not explicitly supplied",
    )
    def test_registration_from_another_namespace_cannot_authorize_current_session(self):
        from branespace.app.runtime.storage.selection import select_core_storage

        contracts = self.registered_contracts()
        other_home = self.home / "foreign-store"
        initialize_selected_core(other_home)
        other = select_core_storage(other_home).conversation_storage()
        with (
            other.session() as session,
            session.transaction() as scope,
            self.assertRaises(ManagedRuntimeContractsUnavailable),
        ):
            require_managed_runtime_contracts_current(session, scope, contracts)

    def test_real_model_plugin_activation_and_registration_use_selected_facts(self):
        for plugin in ("ai.branespace.provider.openai",):
            result = self.activate(plugin, PLUGIN_SOURCE_ROOTS)
            self.assertTrue(result.activated, result)
        loaded = load_plugin_runtime_providers(
            home=self.home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            included_plugin_ids=("ai.branespace.provider.openai",),
            storage_provider=self.provider,
        )
        result = next(
            item
            for item in loaded.plugin_results
            if item.plugin_id == "ai.branespace.provider.openai"
        )
        self.assertEqual(result.state, "loaded", result)
        self.assertGreater(len(loaded.provider_handlers), 0)
        self.assertGreater(len(loaded.model_inference_authorities), 0)
        self.assertIsNotNone(loaded._publication_metadata)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                loaded._publication_metadata.cursor.store_id,
                session.preparation_changes.read().cursor.store_id,
            )
            self.assertGreater(
                len(
                    session.events.list_events_by_type(
                        event_types=(PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,)
                    )
                ),
                0,
            )

    def fixture(self, *, migrations=False, fail=False):
        root = self.home / "sources"
        manifest = root / "fixture" / "plugin.json"
        write_manifest(
            manifest,
            plugin_id="ai.branespace.fixture.runtime",
            name="Runtime",
            entrypoints={"python": "runtime_fixture:register"},
        )
        document = json.loads(manifest.read_text())
        document["runtime_artifacts"] = ["runtime_fixture.py"]
        (manifest.parent / "runtime_fixture.py").write_text(
            "def register(context):\n    raise ValueError('synthetic private detail')\n"
            if fail
            else "def register(context):\n    pass\n"
        )
        if migrations:
            document["migrations"] = ["001.sql"]
            (manifest.parent / "001.sql").write_text("CREATE TABLE test(value TEXT);")
        manifest.write_text(json.dumps(document))
        return root

    def test_actual_failed_registration_persists_operational_failure_in_selected_namespace(self):
        root = self.fixture(fail=True)
        self.assertTrue(self.activate("ai.branespace.fixture.runtime", (root,)).activated)
        loaded = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(root,), storage_provider=self.provider
        )
        self.assertEqual(loaded.plugin_results[0].state, "failed_entrypoint")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            session.operational_failures.require_ready()
            events = session.events.list_events_by_type(event_types=(OBSERVED,))
            self.assertEqual(len(events), 1)
            self.assertNotIn("synthetic private detail", repr(events))

    def migration_command(self):
        root = self.fixture(migrations=True)
        args = dict(
            home=self.home,
            plugin_id="ai.branespace.fixture.runtime",
            plugin_source_roots=(root,),
            command_origin="local.cli",
            storage_provider=self.provider,
        )
        install_plugin(**args)
        enable_plugin(**args)
        return args

    def migration_events(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(
                event_types=(
                    PLUGIN_MIGRATION_SUCCEEDED_EVENT_TYPE,
                    PLUGIN_MIGRATION_FAILED_EVENT_TYPE,
                    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                )
            )

    def private_migrations(self):
        with closing(
            connect_plugin_database(plugin_database_path(self.home, plugin_id=FIXTURE_PLUGIN_ID))
        ) as connection:
            return applied_plugin_migrations(connection)

    def test_private_migration_preflight_is_inert_and_activation_reconciles_once(self):
        args = self.migration_command()
        preflight = preflight_plugins(
            home=self.home,
            plugin_source_roots=args["plugin_source_roots"],
            storage_provider=self.provider,
        )
        self.assertEqual(preflight.eligible_count, 1)
        self.assertFalse(plugin_database_path(self.home, plugin_id=FIXTURE_PLUGIN_ID).exists())
        self.assertFalse(self.migration_events())
        result = activate_plugin(**args)
        self.assertTrue(result.activated, result)
        self.assertEqual(len(self.private_migrations()), 1)
        events = self.migration_events()
        self.assertEqual(
            [event.event_type for event in events],
            [PLUGIN_MIGRATION_SUCCEEDED_EVENT_TYPE, PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE],
        )
        self.assertEqual(events[0].payload["manifest_digest"], result.manifest_digest)
        self.assertEqual(events[0].payload["applied_count"], 1)
        self.assertTrue(activate_plugin(**args).already_activated)
        self.assertEqual(self.migration_events(), events)

    def test_private_failure_has_no_activation_success_and_explicit_retry_recovers(self):
        args = self.migration_command()
        sql = args["plugin_source_roots"][0] / "fixture" / "001.sql"
        sql.write_text("CREATE TABLE test(value TEXT); INSERT INTO missing_table VALUES ('test');")
        failed = activate_plugin(**args)
        self.assertFalse(failed.activated)
        self.assertEqual(failed.failure_code, "activation_migration_phase_failed")
        self.assertEqual(self.private_migrations(), ())
        self.assertEqual(
            [event.event_type for event in self.migration_events()],
            [PLUGIN_MIGRATION_FAILED_EVENT_TYPE, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE],
        )
        sql.write_text("CREATE TABLE test(value TEXT);")
        self.assertTrue(activate_plugin(**args).activated)
        self.assertEqual(len(self.private_migrations()), 1)

    def test_missing_core_receipt_reconciles_committed_private_migration(self):
        args = self.migration_command()
        with (
            patch.object(
                commands,
                "append_plugin_migration_success_event_if_required",
                side_effect=LookupError("receipt unavailable"),
            ) as append,
            self.assertRaises(LookupError),
        ):
            activate_plugin(**args)
        append.assert_called_once()
        self.assertEqual(len(self.private_migrations()), 1)
        self.assertFalse(self.migration_events())
        self.assertTrue(activate_plugin(**args).activated)
        self.assertEqual(self.migration_events()[0].payload["applied_count"], 0)
        self.assertEqual(len(self.private_migrations()), 1)

    def test_unknown_core_receipt_does_not_repeat_migration_or_activate(self):
        args = self.migration_command()
        original = commands._activation_core_session
        commits = []

        @contextmanager
        def lost_ack(**values):
            with original(**values) as session:
                transaction = session.transaction

                @contextmanager
                def unknown():
                    with transaction() as scope:
                        yield scope
                    commits.append(True)
                    raise TransactionOutcomeUnknownError("synthetic lost acknowledgement")

                if not values.get("readonly"):
                    session.transaction = unknown
                yield session

        with (
            patch.object(commands, "_activation_core_session", lost_ack),
            patch.object(
                commands, "run_plugin_migrations", wraps=commands.run_plugin_migrations
            ) as run,
            self.assertRaises(TransactionOutcomeUnknownError),
        ):
            activate_plugin(**args)
        self.assertEqual(len(commits), 1)
        run.assert_called_once()
        (receipt,) = self.migration_events()
        self.assertEqual(receipt.event_type, PLUGIN_MIGRATION_SUCCEEDED_EVENT_TYPE)
        self.assertTrue(activate_plugin(**args).activated)
        self.assertEqual(len(self.migration_events()), 2)
        self.assertEqual(len(self.private_migrations()), 1)

    def test_current_activation_rechecks_private_migration_checksums(self):
        args = self.migration_command()
        self.assertTrue(activate_plugin(**args).activated)
        before = self.private_migrations()
        (args["plugin_source_roots"][0] / "fixture" / "001.sql").write_text(
            "CREATE TABLE changed(value TEXT);"
        )
        result = activate_plugin(**args)
        self.assertFalse(result.activated)
        self.assertEqual(result.failure_code, "activation_migration_phase_failed")
        self.assertEqual(self.private_migrations(), before)
        self.assertEqual(
            self.migration_events()[-1].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE
        )

    def test_runtime_drift_does_not_repair_missing_private_database(self):
        args = self.migration_command()
        self.assertTrue(activate_plugin(**args).activated)
        private_path = plugin_database_path(self.home, plugin_id=FIXTURE_PLUGIN_ID)
        private_path.unlink()
        (args["plugin_source_roots"][0] / "fixture" / "runtime_fixture.py").write_text(
            "def register(context):\n    pass  # changed\n"
        )
        with patch.object(
            commands, "load_plugin_migrations", wraps=commands.load_plugin_migrations
        ) as read:
            result = activate_plugin(**args)
        self.assertFalse(result.activated)
        self.assertEqual(result.failure_code, "activation_runtime_artifact_drift")
        read.assert_not_called()
        self.assertFalse(private_path.exists())

    def test_stale_expected_identity_has_no_artifact_or_private_migration_effect(self):
        args = self.migration_command()
        with (
            patch.object(commands, "activation_runtime_artifact_phase_result") as stage,
            self.assertRaises(PluginLifecycleIdentityConflict),
        ):
            activate_plugin(
                **args,
                expected_identity=PluginLifecycleExpectedIdentity(None, None, None, None),
            )
        stage.assert_not_called()
        self.assertFalse(plugin_database_path(self.home, plugin_id=FIXTURE_PLUGIN_ID).exists())
        self.assertFalse(self.migration_events())

    def test_disable_during_provider_fence_wait_prevents_private_migration(self):
        args = self.migration_command()
        shared = acquire_memory_active_generation_shared_scope_fence(
            app_home=self.home.resolve(),
            provider_plugin_id=FIXTURE_PLUGIN_ID,
            memory_scope_id="fixture.selected.migration.scope.v1",
        )
        attempted = Event()
        acquire = commands.acquire_memory_active_generation_exclusive_provider_fence

        def wait_for_fence(**values):
            attempted.set()
            return acquire(**values)

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(
                commands,
                "acquire_memory_active_generation_exclusive_provider_fence",
                wait_for_fence,
            ),
            patch.object(
                commands, "load_plugin_migrations", wraps=commands.load_plugin_migrations
            ) as read,
        ):
            future = pool.submit(activate_plugin, **args)
            try:
                self.assertTrue(attempted.wait(5))
                self.assertFalse(future.done())
                disable_plugin(**args)
            finally:
                shared.release()
            with self.assertRaises(PluginActivationCommandError):
                future.result(timeout=10)
        read.assert_not_called()
        self.assertFalse(plugin_database_path(self.home, plugin_id=FIXTURE_PLUGIN_ID).exists())
        (event,) = self.migration_events()
        self.assertEqual(event.event_type, PLUGIN_MIGRATION_FAILED_EVENT_TYPE)

    def test_competing_artifact_activation_before_fence_rechecks_release_history(self):
        args = self.migration_command()
        acquire = commands.acquire_memory_active_generation_exclusive_provider_fence
        competing = []

        def competing_activation(**values):
            (args["plugin_source_roots"][0] / "fixture" / "runtime_fixture.py").write_text(
                "def register(context):\n    pass  # other exact artifact\n"
            )
            with patch.object(
                commands, "acquire_memory_active_generation_exclusive_provider_fence", acquire
            ):
                competing.append(activate_plugin(**args))
            return acquire(**values)

        with (
            patch.object(
                commands,
                "acquire_memory_active_generation_exclusive_provider_fence",
                competing_activation,
            ),
            patch.object(
                commands, "load_plugin_migrations", wraps=commands.load_plugin_migrations
            ) as read,
        ):
            result = activate_plugin(**args)
        self.assertTrue(competing[0].activated)
        self.assertFalse(result.activated)
        self.assertEqual(result.failure_code, "activation_runtime_artifact_drift")
        read.assert_called_once()
        self.assertEqual(len(self.private_migrations()), 1)


class SQLiteRuntimeStorageTests(RuntimeStorageContract, unittest.TestCase):
    reopen = base.SQLiteConversationStorageTests.reopen

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        initialize_selected_core(self.home)
        self.path = database_path(self.home)
        self.provider = base.SQLiteConversationStorageTests.reopen(self)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLRuntimeStorageTests(RuntimeStorageContract, unittest.TestCase):
    setUp = base.PostgreSQLConversationStorageTests.setUp
    reopen = base.PostgreSQLConversationStorageTests.reopen
