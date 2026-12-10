"""Identity, managed authority and startup storage remain separate decisions."""

import unittest


class AcceptedIdentityStorageAdrTests(unittest.TestCase):
    def test_skill_consumers_require_composed_storage(self):
        from inspect import Parameter, signature
        from pathlib import Path

        from branespace.app.server.features.extensions.plugin_management.skills import (
            AppSkillManagementEndpoint,
        )
        from branespace.app.services.extensions.management.skills import (
            catalog,
            commands,
            provenance,
            run_resources,
        )
        from tests.support.architecture.import_references import imported_module_names

        for operation, field in (
            (AppSkillManagementEndpoint, "storage_provider"),
            (catalog.installed_skills, "storage_provider"),
            (commands.install_skill_package, "storage_provider"),
            (run_resources.RunSkillResources, "record"),
        ):
            self.assertIs(signature(operation).parameters[field].default, Parameter.empty)
        # Run resources receive a provenance callback, not an independent provider.
        self.assertNotIn("storage_provider", signature(run_resources.RunSkillResources).parameters)
        for field in ("storage", "expected_history"):
            self.assertIs(
                signature(provenance.skill_provenance_recorder).parameters[field].default,
                Parameter.empty,
            )
        for module in (catalog, commands, provenance, run_resources):
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), imported)
                self.assertFalse(imported.startswith("branespace.app.runtime.storage"), imported)

    def test_token_usage_reader_requires_composed_repository(self):
        from inspect import Parameter, signature
        from pathlib import Path

        from branespace.app.server.features.models.composition import AppModelTokenUsageReader
        from branespace.app.services.substrate_inspection.statistics import queries
        from tests.support.architecture.import_references import imported_module_names

        self.assertIs(
            signature(AppModelTokenUsageReader).parameters["repository"].default, Parameter.empty
        )
        self.assertIs(
            signature(queries.read_token_usage).parameters["repository"].default, Parameter.empty
        )
        with self.assertRaises(TypeError):
            AppModelTokenUsageReader(repository=None)
        with self.assertRaises(TypeError):
            queries.read_token_usage(None, days=30)
        for imported in imported_module_names(Path(queries.__file__)):
            self.assertFalse(imported.startswith("branespace.data_layer"), imported)
            self.assertFalse(imported.startswith("branespace.app.runtime.storage"), imported)

    def test_response_preferences_require_supplied_storage_without_engine_imports(self):
        from inspect import Parameter, signature
        from pathlib import Path

        from branespace.app.server.features.agents.response_construction_selection import (
            endpoint,
        )
        from branespace.app.services.agents.construction import response_selection
        from tests.support.architecture.import_references import imported_module_names

        for operation in (
            endpoint.AppResponseConstructionSelectionEndpoint,
            response_selection.inspect_response_construction_selection,
            response_selection.replace_response_construction_selection,
        ):
            self.assertIs(
                signature(operation).parameters["storage_provider"].default, Parameter.empty
            )
            required = {
                name: None
                for name, parameter in signature(operation).parameters.items()
                if parameter.default is Parameter.empty
            }
            with self.assertRaises(TypeError):
                operation(**required)
        for module in (endpoint, response_selection):
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), imported)
                self.assertFalse(imported.startswith("branespace.app.runtime.storage"), imported)

    def test_server_identity_and_plugin_composition_require_supplied_storage(self):
        from inspect import Parameter, signature

        from branespace.app.server.features.extensions.plugin_management.composition import (
            AppPluginLifecycleCommand,
            AppPluginListReader,
            AppPluginPreflightReader,
        )
        from branespace.app.server.features.governance.local_access.identity import (
            LocalIdentityReader,
        )
        from branespace.app.server.features.governance.local_access.managed_composition import (
            compose_local_managed_services,
        )
        from branespace.app.server.features.governance.local_access.queue import (
            AppManagedQueueEndpoint,
        )
        from branespace.app.services.agents.runs.managed.queue_origin import prepare_managed_input
        from branespace.app.services.onboarding.runtime_reconciliation import (
            reconcile_ready_profiles,
        )

        for constructor in (
            LocalIdentityReader,
            AppPluginListReader,
            AppPluginLifecycleCommand,
            AppPluginPreflightReader,
            AppManagedQueueEndpoint,
            prepare_managed_input,
        ):
            self.assertIs(
                signature(constructor).parameters["storage_provider"].default, Parameter.empty
            )
            required = {
                name: None
                for name, parameter in signature(constructor).parameters.items()
                if parameter.default is Parameter.empty
            }
            with self.assertRaises(TypeError):
                constructor(**required)
        self.assertIs(
            signature(compose_local_managed_services).parameters["storage_provider"].default,
            Parameter.empty,
        )
        self.assertIs(
            signature(reconcile_ready_profiles).parameters["storage_context"].default,
            Parameter.empty,
        )

    def test_function_tool_configuration_requires_supplied_storage(self):
        from inspect import Parameter, signature
        from pathlib import Path

        from branespace.app.services.agents.sequential_presets import (
            function_tool_dependencies,
            function_tools,
        )
        from tests.support.architecture.import_references import imported_module_names

        service = function_tools.FunctionToolPresetService
        self.assertIs(signature(service).parameters["storage_provider"].default, Parameter.empty)
        with self.assertRaises(TypeError):
            service(home=None, storage_provider=None)
        for module in (function_tools, function_tool_dependencies):
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), imported)
                self.assertFalse(imported.startswith("branespace.app.runtime.storage"), imported)

    def test_debugger_queries_require_storage_and_do_not_select_an_adapter(self):
        from inspect import Parameter, signature
        from pathlib import Path

        from branespace.app.services.agents.debugging import attribution, history, history_facts
        from tests.support.architecture.import_references import imported_module_names

        for operation in (history.recent_profile_runs, history.profile_model_round):
            self.assertIs(
                signature(operation).parameters["storage_provider"].default, Parameter.empty
            )
            required = {
                name: None
                for name, value in signature(operation).parameters.items()
                if value.default is Parameter.empty
            }
            with self.assertRaises(TypeError):
                operation(**required)
        for module in (attribution, history, history_facts):
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), imported)
                self.assertFalse(imported.startswith("branespace.app.runtime.storage"), imported)

    def test_run_inspection_requires_storage_without_selecting_an_implementation(self):
        from importlib import import_module
        from inspect import Parameter, signature
        from pathlib import Path

        from tests.support.architecture.import_references import imported_module_names

        base = "branespace.app.services.agents.runs.core."
        for name, operation in (
            ("inspection", "inspect_agent_run"),
            ("profile_inspection", "inspect_agent_run_by_profile"),
        ):
            module = import_module(base + name)
            command = getattr(module, operation)
            self.assertIs(
                signature(command).parameters["storage_provider"].default, Parameter.empty
            )
            with self.assertRaises(TypeError):
                command(None, "job", storage_provider=None)
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), (name, imported))
                self.assertFalse(
                    imported.startswith("branespace.app.runtime.storage.selection"),
                    (name, imported),
                )

    def test_function_tool_inspection_requires_composed_storage(self):
        from importlib import import_module
        from inspect import Parameter, signature
        from pathlib import Path

        from branespace.app.cli.main.inspection import COMMANDS
        from tests.support.architecture.import_references import imported_module_names

        base = "branespace.app.services.agents.runs.function_tools.inspection."
        for name, operation in (
            ("runs", "inspect_function_tool_run"),
            ("receipts", "read_function_tool_receipts"),
            ("turn_receipts", "read_function_tool_turn_receipts"),
        ):
            module = import_module(base + name)
            command = getattr(module, operation)
            self.assertIs(
                signature(command).parameters["storage_provider"].default, Parameter.empty
            )
            required = {
                p: None
                for p, value in signature(command).parameters.items()
                if value.default is Parameter.empty
            }
            with self.assertRaises(TypeError):
                command(**required)
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.app.runtime.storage.selection"))
                self.assertFalse(imported.startswith("branespace.data_layer"))
        for handler in COMMANDS:
            self.assertIs(signature(handler).parameters["inspector"].default, Parameter.empty)

    def test_sequential_execution_consumes_supplied_persistence_contracts(self):
        from importlib import import_module
        from inspect import Parameter, signature
        from pathlib import Path

        from tests.support.architecture.import_references import imported_module_names

        base = "branespace.app.services.agents.runs.sequential."
        for name in (
            "callbacks.computer.approval.web_presenter",
            "construction.initial.challenge_persistence",
            "construction.session.initialization",
            "construction.session.failure_cleanup",
            "construction.session.recovery",
            "construction.local_http.execution",
            "construction.production.observation",
            "construction.production.command_projection",
            "construction.production.launch_result",
            "construction.operation.source",
            "http.construction.metadata_classification",
            "http.construction.commands",
            "preparation.session.consumption_authority",
            "execution.coordinator.coordinator",
            "execution.coordinator.launch_failure",
            "execution.coordinator.model",
            "execution.coordinator.production_preparation",
            "execution.currentness.durable",
            "execution.currentness.prelaunch",
            "execution.foreground.command_projection",
            "http.commands.metadata_classification",
            "http.owner.live_execution",
            "http.owner.live_inspection",
            "inspection.selected",
            "inspection.events",
            "inspection.selected_facts",
            "inspection.snapshot",
        ):
            module = import_module(base + name)
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), (name, imported))
                self.assertFalse(
                    imported.startswith("branespace.app.runtime.storage.selection"),
                    (name, imported),
                )
        projection = import_module(base + "execution.foreground.command_projection")
        event_reader = import_module(base + "inspection.events")
        for name in (
            "sequential_agent_run_runtime",
            "sequential_response_construction_runtime",
        ):
            module = import_module("branespace.app.cli.sequential." + name)
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), (name, imported))
                self.assertFalse(
                    imported.startswith("branespace.app.runtime.storage.selection"),
                    (name, imported),
                )
        executor = import_module(base + "http.owner.live_execution")
        live_inspection = import_module(base + "http.owner.live_inspection")
        presenter = import_module(base + "callbacks.computer.approval.web_presenter")
        for command, parameter in (
            (projection.project_sequential_execution_start_result, "inspection_reader"),
            (event_reader.SelectedSequentialEventReader, "storage_provider"),
            (event_reader.SelectedSequentialEventReader, "expected_history"),
            (live_inspection.SequentialHttpLiveInspector, "storage_provider"),
            (live_inspection.SequentialHttpLiveInspector, "expected_history"),
            (executor.ProductionSequentialHttpConsumedRunExecutor, "storage_provider"),
            (presenter.SequentialWebComputerOperationApprovalPresenter, "storage_provider"),
            (presenter.SequentialWebComputerOperationApprovalPresenter, "expected_history"),
        ):
            self.assertIs(signature(command).parameters[parameter].default, Parameter.empty)

    def test_exact_authority_services_require_composed_storage_interfaces(self):
        from importlib import import_module
        from inspect import Parameter, signature
        from pathlib import Path

        from branespace.app.cli.commands.agentic import agents
        from tests.support.architecture.import_references import imported_module_names

        for path, kind in (
            ("agents.runs.core", "agent_run"),
            ("models.embedding", "model_embedding"),
            ("models.inference", "model_inference"),
        ):
            owner = import_module("branespace.app.services." + path + ".authority_commands")
            for imported in imported_module_names(Path(owner.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), imported)
                self.assertFalse(
                    imported.startswith("branespace.app.runtime.storage.selection"), imported
                )
            for operation in ("grant", "revoke", "derive"):
                command = getattr(owner, operation + "_" + kind + "_authority")
                parameters = signature(command).parameters
                with self.subTest(command=command.__name__):
                    self.assertIs(parameters["storage_provider"].default, Parameter.empty)
                    with self.assertRaises(TypeError):
                        command()
                    arguments = {
                        name: None for name, p in parameters.items() if p.default is Parameter.empty
                    }
                    if "command_origin" in arguments:
                        arguments["command_origin"] = "local.cli"
                    with self.assertRaises(TypeError):
                        command(**arguments)
        for kind in ("agent_runs", "model_embedding", "model_inference"):
            for operation in ("grant", "revoke"):
                handler = getattr(agents, "run_" + kind + "_authority_" + operation)
                self.assertIs(signature(handler).parameters["command"].default, Parameter.empty)

    def test_memory_authority_requires_storage_and_prepared_runtime(self):
        from inspect import Parameter, signature
        from pathlib import Path

        from branespace.app.cli.commands.agentic import agents
        from branespace.app.services.agents.runs.memory_aware import authority_commands, foreground
        from branespace.app.services.agents.runs.sequential.memory.preparation import authority
        from branespace.app.services.memory.operation_authority import authority_commands as owner
        from tests.support.architecture.import_references import imported_module_names

        for module in (authority_commands, foreground, authority, owner):
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), imported)
                self.assertFalse(
                    imported.startswith("branespace.app.runtime.storage.selection"), imported
                )
        for operation in ("grant", "revoke"):
            handler = getattr(agents, "run_memory_aware_agent_run_authority_" + operation)
            self.assertIs(signature(handler).parameters["command"].default, Parameter.empty)
            for role in ("observe", "recall"):
                for command in (
                    getattr(owner, operation + "_memory_" + role + "_authority"),
                    getattr(
                        authority_commands,
                        operation + "_memory_aware_agent_run_" + role + "_authority",
                    ),
                    getattr(
                        foreground,
                        operation + "_memory_aware_agent_run_" + role + "_authority_in_foreground",
                    ),
                ):
                    with self.subTest(command=command.__name__):
                        self.assertIs(
                            signature(command).parameters["storage_provider"].default,
                            Parameter.empty,
                        )
        for command in (
            owner._grant_prepared_memory_operation_authority,
            owner._revoke_prepared_memory_operation_authority,
            authority._grant_sequential_memory_profile_pair_authority,
        ):
            for parameter in ("runtime_snapshot", "storage_provider"):
                self.assertIs(signature(command).parameters[parameter].default, Parameter.empty)

    def test_profile_authority_requires_storage_from_server_composition(self):
        from inspect import Parameter, signature
        from pathlib import Path
        from types import SimpleNamespace

        from branespace.app.server.features.agents.agent_runs import composition
        from branespace.app.services.agents.runs.core import model_authority
        from branespace.app.services.agents.sessions import AgentSessionService
        from tests.support.architecture.import_references import imported_module_names

        for imported in imported_module_names(Path(model_authority.__file__)):
            self.assertFalse(imported.startswith("branespace.data_layer"), imported)
            self.assertFalse(
                imported.startswith("branespace.app.runtime.storage.selection"), imported
            )
        for command in (
            model_authority.inspect_agent_run_model_authority,
            model_authority.grant_agent_run_model_authority,
            model_authority.revoke_agent_run_model_authority,
            model_authority.require_prepared_agent_run_conversation_history_authority,
            composition.compose_agent_run_metadata_endpoints,
            composition.AppAgentRunModelAuthorityEndpoint,
            composition.AppAgentRunCommand,
        ):
            with self.subTest(command=command.__name__):
                self.assertIs(
                    signature(command).parameters["storage_provider"].default, Parameter.empty
                )
        for constructor, runtime_argument in (
            (composition.AppAgentRunModelAuthorityEndpoint, "runtime_snapshot"),
            (composition.AppAgentRunCommand, "runtime_loading_result"),
        ):
            with self.subTest(constructor=constructor.__name__), self.assertRaises(ValueError):
                constructor(
                    app_home=Path("/unopened/profile-authority-fixture"),
                    plugin_source_roots=(),
                    storage_provider=None,
                    **{runtime_argument: object()},
                )

        self.assertIs(
            signature(composition.compose_agent_run_metadata_endpoints)
            .parameters["sequential_storage_context"]
            .default,
            Parameter.empty,
        )
        with self.assertRaises(ValueError):
            composition.compose_agent_run_metadata_endpoints(
                Path("/unopened/profile-authority-fixture"),
                (),
                object(),
                computer_process_gates=None,
                storage_provider=object(),
                expected_history=None,
                sequential_storage_context=SimpleNamespace(provider=object()),
            )
        with self.assertRaises(ValueError):
            AgentSessionService(
                app_home=Path("/unopened/profile-authority-fixture"),
                plugin_source_roots=(),
                storage_provider=object(),
                execution_storage=SimpleNamespace(provider=object()),
            )

    def test_relevance_source_consumers_require_composed_storage(self):
        from importlib import import_module
        from inspect import Parameter, signature

        from tests.support.architecture.import_references import imported_module_names

        for module, name, parameter in (
            ("relevance.sources.storage", "relevance_source_storage", "provider"),
            (
                "relevance.maintenance.authorization",
                "active_relevance_host_projection_maintenance_grant",
                "storage",
            ),
            (
                "relevance.maintenance.authorization",
                "active_relevance_host_projection_maintenance_scope_for_digest",
                "storage",
            ),
            (
                "relevance.maintenance.authorization",
                "list_active_relevance_host_projection_maintenance_scopes",
                "storage",
            ),
            (
                "relevance.maintenance.authorization",
                "require_relevance_host_projection_maintenance_authorization",
                "storage",
            ),
            ("relevance.runtime.embedding_authority", "require_embedding_grant", "storage"),
            ("relevance.query.focus", "read_completed_relevance_focus", "storage_provider"),
            ("relevance.sources.compatibility", "prove_promoted_source_compatibility", "storage"),
            ("relevance.sources.compatibility", "read_promoted_maintenance_scope", "storage"),
            ("relevance.sources.message_images", "read_message_image", "storage"),
            ("relevance.sources.canonical", "canonical_claims_are_current", "storage_provider"),
            ("relevance.sources.query_access", "RelevanceQuerySourceAccess", "storage_provider"),
            ("feedback.commands", "LocalFeedbackCommands", "storage_provider"),
            (
                "governance.notifications.completions",
                "publish_agent_turn_completion",
                "storage_provider",
            ),
        ):
            with self.subTest(module=module, owner=name):
                owner = getattr(import_module("branespace.app.services." + module), name)
                self.assertIs(signature(owner).parameters[parameter].default, Parameter.empty)

        from pathlib import Path

        query = import_module("branespace.app.services.relevance.query.preparation")
        self.assertNotIn(
            "database_sessions", signature(query.ProductionRelevanceQueryService).parameters
        )
        for name in (
            "relevance.runtime.production",
            "relevance.sources.compatibility",
            "relevance.maintenance.authorization",
            "relevance.runtime.embedding_authority",
        ):
            module = import_module("branespace.app.services." + name)
            for factory in ("SQLiteDatabaseSessionFactory", "database_path"):
                self.assertNotIn(
                    "branespace.data_layer.sqlite.database.manager." + factory,
                    imported_module_names(Path(module.__file__)),
                )

        module = import_module("branespace.app.services.relevance.sources.storage")
        for imported in imported_module_names(Path(module.__file__)):
            self.assertFalse(imported.startswith("branespace.app.runtime.storage.selection"))
            self.assertFalse(imported.startswith("branespace.bootstrap.storage.files"))

    def test_operational_readers_require_composed_storage(self):
        from importlib import import_module
        from inspect import Parameter, signature
        from pathlib import Path

        from tests.support.architecture.import_references import imported_module_names

        root = "branespace.app."
        for path, name, parameter in (
            ("services.operational_failures.storage", "operational_storage", "provider"),
            ("services.operational_failures.commands", "record_observation", "storage_provider"),
            ("services.operational_failures.commands", "read_active_failure", "storage_provider"),
            ("services.operational_failures.commands", "resolve_observation", "storage_provider"),
            (
                "services.operational_failures.fallback",
                "capture_runtime_failure",
                "storage_provider",
            ),
            (
                "services.operational_failures.fallback",
                "report_runtime_loading",
                "storage_provider",
            ),
            (
                "services.operational_failures.fallback",
                "capture_lifecycle_failures",
                "storage_provider",
            ),
            (
                "services.operational_failures.fallback",
                "report_lifecycle_delivery",
                "storage_provider",
            ),
            ("services.operational_failures.recovery", "OperationalRecovery", "storage_provider"),
            ("services.operational_failures.query", "capture_query_failure", "storage_provider"),
            (
                "services.operational_failures.query",
                "reconcile_existing_query_failures",
                "storage_provider",
            ),
            (
                "services.operational_failures.uncertainty",
                "reconcile_existing_tool_failures",
                "storage_provider",
            ),
            (
                "server.features.operational_status.composition",
                "AppOperationalEndpoint",
                "storage_provider",
            ),
        ):
            with self.subTest(owner=name):
                owner = getattr(import_module(root + path), name)
                self.assertIs(signature(owner).parameters[parameter].default, Parameter.empty)
        commands = import_module(root + "services.operational_failures.commands")
        fallback = import_module(root + "services.operational_failures.fallback")
        self.assertNotIn("home", signature(commands.read_active_failure).parameters)
        self.assertNotIn("home", signature(fallback.capture_runtime_failure).parameters)
        for module in (commands, fallback):
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(
                    imported.startswith("branespace.data_layer.sqlite.database.manager")
                )
                self.assertFalse(imported.startswith(root + "runtime.storage.selection"))
                self.assertFalse(imported.startswith("branespace.bootstrap.storage.files"))
        storage = import_module(root + "services.operational_failures.storage")
        self.assertNotIn("home", signature(storage.operational_storage).parameters)
        for imported in imported_module_names(Path(storage.__file__)):
            self.assertFalse(imported.startswith(root + "runtime.storage.selection"))
            self.assertFalse(imported.startswith("branespace.bootstrap.storage.files"))

    def test_capability_invocation_requires_composed_storage(self):
        from importlib import import_module
        from inspect import Parameter, signature
        from pathlib import Path

        from tests.support.architecture.import_references import imported_module_names

        root = "branespace.app.services.governance.capabilities."
        queries = import_module(root + "invocations.queries")
        traces = import_module(root + "invocation_traces.commands")
        for module, names in (
            (
                queries,
                (
                    "invoke_capability_provider",
                    "prepare_capability_provider_invocation",
                    "_prepare_untyped_capability_provider_invocation",
                ),
            ),
            (traces, ("invoke_capability_provider_with_trace",)),
        ):
            for name in names:
                with self.subTest(owner=name):
                    self.assertIs(
                        signature(getattr(module, name)).parameters["storage_provider"].default,
                        Parameter.empty,
                    )
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.app.runtime.storage.selection"))

    def test_direct_computer_commands_require_supplied_storage_ports(self):
        from inspect import Parameter, signature
        from pathlib import Path

        from branespace.app.services.computer_executions.approvals import presenter
        from branespace.app.services.computer_executions.direct import commands, lifecycle, queries
        from branespace.app.services.computer_executions.persistence import (
            challenge_access,
            operations,
            proofs,
        )
        from tests.support.architecture.import_references import imported_module_names

        for module in (
            operations,
            challenge_access,
            proofs,
            commands,
            lifecycle,
            queries,
            presenter,
        ):
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), imported)
                self.assertFalse(
                    imported.startswith("branespace.app.runtime.storage.selection"), imported
                )
        for operation in (
            "prepare_durable_challenge",
            "apply_presenter_decision",
            "read_durable_challenge",
            "access_durable_challenge",
            "invalidate_approved_challenge",
            "classify_http_duplicate",
            "persist_t1",
            "confirm_t1",
            "persist_t2",
            "confirm_t2",
        ):
            self.assertIs(
                signature(getattr(operations, operation)).parameters["storage_provider"].default,
                Parameter.empty,
            )
        self.assertIs(
            signature(commands.DirectSupervisedComputerExecutionService)
            .parameters["storage_provider"]
            .default,
            Parameter.empty,
        )

    def test_memory_job_and_work_services_require_selected_storage_contracts(self):
        from inspect import Parameter, signature
        from pathlib import Path

        from branespace.app.services.memory.revectorizations.execution import (
            acquisition,
            driver,
            terminal_reconciliation,
        )
        from branespace.app.services.memory.revectorizations.operator import (
            cancel,
            foreground,
            queries,
            start,
            target_admission,
        )
        from branespace.app.services.memory.revectorizations.provider import checkpoints
        from branespace.app.services.substrate_inspection.work import queries as work
        from tests.support.architecture.import_references import imported_module_names

        for owner in (
            acquisition,
            driver,
            terminal_reconciliation,
            cancel,
            foreground,
            queries,
            start,
            target_admission,
            checkpoints,
            work,
        ):
            for imported in imported_module_names(Path(owner.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), imported)
                self.assertFalse(
                    imported.startswith("branespace.app.runtime.storage.selection"), imported
                )
        for operation in (
            acquisition._acquire_memory_revectorization_job,
            terminal_reconciliation._reconcile_memory_revectorization_terminal,
            cancel.cancel_memory_revectorization_from_local_operator,
            cancel._cancel_memory_revectorization_from_local_http,
            foreground.start_and_drive_memory_revectorization_from_local_operator,
            foreground.cancel_and_drive_memory_revectorization_from_local_operator,
            queries.get_memory_revectorization_status,
            work.read_background_work,
        ):
            with self.subTest(operation=operation.__name__):
                self.assertIs(
                    signature(operation).parameters["storage_provider"].default, Parameter.empty
                )

    def test_settings_application_services_require_supplied_storage(self):
        from inspect import Parameter, signature
        from pathlib import Path

        from branespace.app.server.features.substrate_inspection.composition import (
            AppSettingRegistryReader,
        )
        from branespace.app.services.substrate_inspection.settings import queries
        from tests.support.architecture.import_references import imported_module_names

        for imported in imported_module_names(Path(queries.__file__)):
            self.assertFalse(imported.startswith("branespace.data_layer"), imported)
            self.assertFalse(
                imported.startswith("branespace.app.runtime.storage.selection"), imported
            )
        for operation in (queries.list_settings, AppSettingRegistryReader):
            self.assertIs(
                signature(operation).parameters["storage_provider"].default, Parameter.empty
            )


if __name__ == "__main__":
    unittest.main()
