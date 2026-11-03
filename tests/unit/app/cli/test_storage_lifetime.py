"""CLI selection ownership, consumer ordering and cleanup outcome reporting."""

import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.cli import main as cli
from branespace.app.cli.commands.agentic import agent_tool_consents, computer_executions, memory
from branespace.app.cli.commands.common import channels, plugin_registries
from branespace.app.cli.main import node, plugin_commands
from branespace.app.cli.main.storage import dispatch_with_storage
from branespace.app.cli.storage.lifetime import run_storage_command, runtime_storage_arguments
from branespace.app.runtime.storage import selection
from branespace.app.services.extensions.management.lifecycle.dtos import (
    PluginActivationCommandResult,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.services.extensions.plugins.activation import (
    ACTIVATION_RECORD_SCHEMA_REQUIRED,
)


class CliStorageLifetimeTests(unittest.TestCase):
    def test_owned_command_closes_once_after_consumers_and_keeps_reported_outcome(self):
        phases = []
        selected = SimpleNamespace(close=lambda: phases.append("close"))

        def command(args, *, selected_storage):
            self.assertIs(selected_storage, selected)
            phases.extend(("consumer", "consumer_stopped"))
            return 7

        selector = Mock(return_value=selected)
        self.assertEqual(
            run_storage_command(SimpleNamespace(home=Path("/unused")), command, selector=selector),
            7,
        )
        selector.assert_called_once()
        self.assertEqual(phases, ["consumer", "consumer_stopped", "close"])

    def test_false_valued_injected_selection_is_borrowed(self):
        class Selected:
            close = Mock()

            def __bool__(self):
                return False

        selected, selector = Selected(), Mock(side_effect=AssertionError("selected twice"))
        command = Mock(return_value=0)
        self.assertEqual(
            run_storage_command(
                SimpleNamespace(), command, selector=selector, selected_storage=selected
            ),
            0,
        )
        command.assert_called_once_with(SimpleNamespace(), selected_storage=selected)
        selector.assert_not_called()
        selected.close.assert_not_called()

    def test_cleanup_failure_preserves_primary_exception_without_native_details(self):
        primary = ValueError("operation outcome unknown")
        selected = SimpleNamespace(close=Mock(side_effect=OSError("secret native detail")))
        with self.assertRaises(ValueError) as caught:
            run_storage_command(
                SimpleNamespace(home=Path("/unused")),
                Mock(side_effect=primary),
                selector=lambda _: selected,
            )
        self.assertIs(caught.exception, primary)
        self.assertEqual(primary.__notes__, ["Selected storage cleanup could not be confirmed."])
        selected.close.assert_called_once()

    def test_cleanup_failure_keeps_output_and_reports_only_cleanup_failure(self):
        selected = SimpleNamespace(close=Mock(side_effect=OSError("secret native detail")))
        stdout, stderr = io.StringIO(), io.StringIO()

        def command(args, *, selected_storage):
            print("Result: outcome_unknown; operation_id=fixture")
            return 0

        with redirect_stdout(stdout), redirect_stderr(stderr):
            result = run_storage_command(
                SimpleNamespace(home=Path("/unused")), command, selector=lambda _: selected
            )
        self.assertEqual(result, 1)
        self.assertIn("outcome_unknown", stdout.getvalue())
        self.assertIn("cleanup could not be confirmed", stderr.getvalue())
        self.assertNotIn("secret", stderr.getvalue())
        self.assertNotIn("committed", stderr.getvalue())

    def test_dispatch_closes_before_releasing_runtime_exclusion(self):
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory))
            phases = []

            def close():
                with self.assertRaises(CoreStorageUnavailable), personal_storage_maintenance(home):
                    self.fail("storage closed after maintenance exclusion was released")
                phases.append("close")

            selected = SimpleNamespace(close=close)
            args = SimpleNamespace(home=home, command="channels", func=channels.run)

            def dispatch(args, *, selected_storage):
                self.assertIs(selected_storage, selected)
                phases.append("dispatch")
                return 0

            selector = Mock(return_value=selected)
            self.assertEqual(
                dispatch_with_storage(
                    args, dispatch=dispatch, selector=selector, activation_handler=Mock()
                ),
                0,
            )
            selector.assert_called_once()
            self.assertEqual(phases, ["dispatch", "close"])
            with personal_storage_maintenance(home):
                pass

    def test_recovery_releases_startup_exclusion_but_retains_owner_through_dispatch(self):
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory))
            with personal_storage_runtime(home):
                pass
            selected = SimpleNamespace(close=Mock())
            args = SimpleNamespace(home=home, func=Mock(), oauth_action="recover-tool-use")

            def dispatch(args, *, selected_storage):
                self.assertIs(selected_storage, selected)
                selected.close.assert_not_called()
                with personal_storage_maintenance(home):
                    pass
                return 0

            self.assertEqual(
                dispatch_with_storage(
                    args, dispatch=dispatch, selector=lambda _: selected, activation_handler=Mock()
                ),
                0,
            )
            selected.close.assert_called_once()

    def test_dispatch_injects_selection_into_all_direct_cli_consumers(self):
        selected = object()
        for module, name in (
            (channels, "run"),
            (memory, "run_memory_revectorize_start"),
            (memory, "run_memory_revectorize_cancel"),
            (memory, "run_memory_revectorize_status"),
            (computer_executions, "run_computer_resources_list"),
            (computer_executions, "run_computer_executions_execute"),
            (computer_executions, "run_computer_executions_approve"),
            (computer_executions, "run_computer_executions_show"),
        ):
            with self.subTest(command=name), patch.object(module, name, return_value=0) as command:
                args = SimpleNamespace(func=command)
                self.assertEqual(cli._dispatch(args, selected_storage=selected), 0)
                command.assert_called_once_with(args, selected_storage=selected)

    def test_remembered_consent_borrows_dispatch_selection_without_second_open(self):
        provider = object()
        selected = SimpleNamespace(conversation_storage=lambda: provider, close=Mock())
        service = SimpleNamespace(list=Mock(return_value={"approvals": []}))
        factory = Mock(return_value=service)
        args = SimpleNamespace(
            home=Path("/unused"),
            profile="profile",
            consent_action="list",
            after_id=None,
            func=partial(agent_tool_consents.run_consents, service_factory=factory),
        )
        with (
            patch.object(agent_tool_consents, "select_core_storage") as selector,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(cli._dispatch(args, selected_storage=selected), 0)
        factory.assert_called_once_with(args.home, storage_provider=provider)
        selector.assert_not_called()
        selected.close.assert_not_called()

    def test_computer_runtime_stops_before_standalone_storage_closes(self):
        phases = []

        async def start():
            phases.append("start")

        async def stop():
            phases.append("stop")

        selected = SimpleNamespace(
            conversation_storage=lambda: object(), close=lambda: phases.append("close")
        )
        mounted = SimpleNamespace(start=start, stop=stop, computer_resources=object())
        with (
            patch.object(computer_executions, "select_core_storage", return_value=selected),
            patch.object(
                computer_executions, "load_and_mount_plugin_runtime", return_value=mounted
            ),
            patch.object(computer_executions, "list_mounted_computer_resources", return_value=()),
            patch.object(computer_executions, "_plugin_source_roots", return_value=()),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(
                computer_executions.run_computer_resources_list(
                    SimpleNamespace(home=Path("/unused"))
                ),
                0,
            )
        self.assertEqual(phases, ["start", "stop", "close"])

    def test_invalid_computer_request_never_opens_storage(self):
        with (
            patch.object(computer_executions, "_request_payload_from_args", side_effect=ValueError),
            patch.object(computer_executions, "select_core_storage") as selector,
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(
                computer_executions.run_computer_executions_execute(SimpleNamespace()), 2
            )
        selector.assert_not_called()

    def test_readiness_probe_closes_its_selection(self):
        selected = SimpleNamespace(close=Mock())
        with patch.object(node, "select_core_storage", return_value=selected):
            node.validate_existing_database_before_serve(Path("/unused"))
        selected.close.assert_called_once()

    def test_activation_cleanup_failure_preserves_durable_ack_and_blocks_handoff(self):
        result = PluginActivationCommandResult(
            "plugin",
            "Plugin",
            "1",
            False,
            False,
            True,
            None,
            None,
            failure_code=ACTIVATION_RECORD_SCHEMA_REQUIRED,
        )
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory))
            selected = SimpleNamespace(
                conversation_storage=lambda: object(), close=Mock(side_effect=OSError("secret"))
            )
            with (
                patch.object(selection, "select_core_storage", return_value=selected),
                patch.object(selection, "report_storage_cleanup_failure") as report,
                patch.object(plugin_commands, "activate_plugin", return_value=result),
                patch(
                    "branespace.app.runtime.custody.record_activation.complete_record_activation"
                ) as complete,
            ):
                actual = plugin_commands._activate_with_maintenance(
                    home=home,
                    plugin_id="plugin",
                    plugin_source_roots=(),
                    command_origin="local.cli",
                )
            self.assertIs(actual, result)
            selected.close.assert_called_once()
            report.assert_called_once()
            complete.assert_not_called()

    def test_registry_reconciliation_never_reselects_a_released_owner(self):
        error = plugin_registries.PluginRegistrySourceCommandOutcomeUnknown("outcome is unknown")
        with (
            patch.object(plugin_registries, "list_plugin_registry_sources") as refetch,
            redirect_stderr(io.StringIO()) as stderr,
        ):
            code = plugin_registries._reconcile_outcome_unknown(
                label="Registry command is uncertain",
                error=error,
                home=Path("/unused"),
            )
        self.assertEqual(code, 1)
        self.assertIn("original storage selection", stderr.getvalue())
        refetch.assert_not_called()

    def test_registry_dispatch_uses_selected_configuration_facet(self):
        provider = object()
        selected = SimpleNamespace(plugin_configuration_storage=lambda: provider)
        for function in plugin_registries.STORAGE_COMMANDS:
            with (
                self.subTest(command=function.__name__),
                patch.object(
                    plugin_registries,
                    function.__name__,
                    return_value=0,
                ) as command,
                patch.object(plugin_registries, "STORAGE_COMMANDS", (command,)),
            ):
                args = SimpleNamespace(func=command)
                self.assertEqual(cli._dispatch(args, selected_storage=selected), 0)
                command.assert_called_once_with(args, storage_provider=provider)

    def test_runtime_receives_all_facets_from_the_same_selection(self):
        conversation, statistics, memory = object(), object(), object()
        selected = SimpleNamespace(
            conversation_storage=lambda: conversation,
            native_statistics_repository=lambda: statistics,
            memory_native_vector_layouts=lambda: memory,
        )
        self.assertEqual(
            runtime_storage_arguments(selected),
            {
                "storage_provider": conversation,
                "native_stats_repository": statistics,
                "memory_native_vector_layouts": memory,
            },
        )

    def test_serve_defers_retained_selection_to_server_composition(self):
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory))
            args = SimpleNamespace(home=home, command="serve", shell_url=None, func=cli.run_serve)
            selector = Mock(side_effect=AssertionError("unused dispatcher selection"))
            dispatch = Mock(return_value=0)
            self.assertEqual(
                dispatch_with_storage(
                    args,
                    dispatch=dispatch,
                    selector=selector,
                    activation_handler=Mock(),
                ),
                0,
            )
            dispatch.assert_called_once_with(args, selected_storage=None)
            selector.assert_not_called()


class CapabilityCliStorageTests(unittest.TestCase):
    def test_shell_controls_do_not_open_unavailable_storage_and_keep_control_checks(self):
        from branespace.app.cli.commands.common import web_shell

        home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "unready"
        home.mkdir()
        for command in ("status", "shutdown"):
            for state in ("ok", "denied"):
                stdout, stderr = io.StringIO(), io.StringIO()
                with (
                    self.subTest(command=command, state=state),
                    patch.object(
                        cli, "select_core_storage", side_effect=AssertionError("selected")
                    ),
                    patch(
                        "branespace.bootstrap.storage.runtime.personal_storage_runtime",
                        side_effect=CoreStorageUnavailable("unavailable"),
                    ),
                    patch.object(
                        web_shell,
                        "request_installed_runtime_control",
                        return_value=SimpleNamespace(state=state, shell_origin="https://localhost"),
                    ) as control,
                    redirect_stdout(stdout),
                    redirect_stderr(stderr),
                ):
                    result = cli.main(["shell", command, "--home", str(home)])
                self.assertEqual(result, 0 if state == "ok" else 1)
                control.assert_called_once()
                self.assertEqual(control.call_args.args[0], home.resolve())

    def test_pure_onboarding_plan_keeps_runtime_exclusion_without_selecting_storage(self):
        from contextlib import nullcontext

        from branespace.app.cli.commands.common import onboarding

        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        args = SimpleNamespace(home=home, command="onboarding", func=onboarding.run_onboarding_plan)
        selector, dispatch = Mock(side_effect=AssertionError("selected")), Mock(return_value=0)
        with patch(
            "branespace.bootstrap.storage.runtime.personal_storage_runtime",
            return_value=nullcontext(),
        ) as runtime:
            self.assertEqual(
                dispatch_with_storage(
                    args, dispatch=dispatch, selector=selector, activation_handler=Mock()
                ),
                0,
            )
        runtime.assert_called_once_with(home.resolve())
        selector.assert_not_called()
        dispatch.assert_called_once_with(args, selected_storage=None)

    def test_dispatch_injects_existing_owner_into_remaining_cli_groups(self):
        from branespace.app.cli.commands.agentic import (
            agents,
            artifacts,
            model_embedding_presets,
        )
        from branespace.app.cli.commands.common import (
            managed_contexts,
            managed_nodes,
            onboarding,
            spatial,
        )
        from branespace.app.cli.sequential import sequential_agent_run_presets

        provider, statistics = object(), object()
        selected = SimpleNamespace(
            conversation_storage=lambda: provider, native_statistics_repository=lambda: statistics
        )
        groups = (
            (
                agents,
                (
                    *(
                        f"run_agent_run_presets_{name}"
                        for name in (
                            "list",
                            "show",
                            "create",
                            "replace",
                            "delete",
                            "set_default",
                            "clear_default",
                        )
                    ),
                ),
            ),
            (
                model_embedding_presets,
                tuple(
                    f"run_model_embedding_presets_{name}"
                    for name in (
                        "list",
                        "show",
                        "create",
                        "replace",
                        "delete",
                        "set_default",
                        "clear_default",
                    )
                ),
            ),
            (
                sequential_agent_run_presets,
                ("run_list", "run_show", "run_delete", "run_set_default", "run_clear_default"),
            ),
            (artifacts, ("run_artifact_import",)),
            (onboarding, ("run_onboarding_status",)),
            (managed_contexts, ("run_managed_context",)),
            (managed_nodes, ("run_managed_node",)),
        )
        for module, names in groups:
            for name in names:
                with (
                    self.subTest(command=name),
                    patch.object(module, name, return_value=0) as command,
                ):
                    args = SimpleNamespace(func=command)
                    self.assertEqual(cli._dispatch(args, selected_storage=selected), 0)
                    command.assert_called_once_with(args, storage_provider=provider)
        for name in (
            "run_agent_runs_invoke",
            "run_model_provider_options_list",
            "run_model_provider_account_catalog_list",
        ):
            with self.subTest(command=name), patch.object(agents, name, return_value=0) as command:
                args = SimpleNamespace(func=command)
                self.assertEqual(cli._dispatch(args, selected_storage=selected), 0)
                command.assert_called_once_with(
                    args, storage_provider=provider, native_stats_repository=statistics
                )
        with patch.object(spatial, "run_spatial_neighborhood", return_value=0) as command:
            args = SimpleNamespace(func=command)
            self.assertEqual(cli._dispatch(args, selected_storage=selected), 0)
            command.assert_called_once_with(args, selected_storage=selected)

    def test_dispatch_injects_exact_provider_into_every_capability_storage_command(self):
        from branespace.app.cli.commands.agentic import capabilities

        provider = object()
        selected = SimpleNamespace(conversation_storage=lambda: provider)
        for function in capabilities.STORAGE_COMMANDS:
            with (
                self.subTest(command=function.__name__),
                patch.object(capabilities, function.__name__, return_value=0) as command,
                patch.object(capabilities, "STORAGE_COMMANDS", (command,)),
            ):
                args = SimpleNamespace(func=command)
                self.assertEqual(cli._dispatch(args, selected_storage=selected), 0)
                command.assert_called_once_with(args, storage_provider=provider)

    def test_real_cli_inspections_use_one_owner_and_match_standalone_results(self):
        from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner

        directory = self.enterContext(tempfile.TemporaryDirectory())
        home = Path(directory) / "home"
        selection.initialize_selected_core(home)
        commands = (
            ["permission-grants", "list"],
            ["agent-runs", "presets", "list"],
            ["agent-runs", "sequential-presets", "list"],
            ["model-embedding", "presets", "list"],
            ["onboarding", "status"],
            ["managed", "inspect"],
            ["model-provider-options", "list", "--provider-id", "example.model"],
            ["model-provider-account-catalog", "list", "--provider-id", "example.model"],
            [
                "agent-runs",
                "invoke",
                "--agent-provider-id",
                "example.agent",
                "--model-provider-id",
                "example.model",
                "--model-id",
                "example",
                "--goal-text",
                "inspect composition",
            ],
            ["capability-bindings", "inspect", "--capability-name", "example.inspect"],
            [
                "capability-admissions",
                "inspect",
                "--caller-plugin-id",
                "example.caller",
                "--capability-name",
                "example.inspect",
            ],
        )
        original_init = SQLiteConnectionOwner.__init__
        original_close = selection.SelectedCoreStorage.close
        for command in commands:
            arguments = [*command, "--home", str(home)]
            owners, closed = [], []
            expected_code = int(
                command[0].startswith("model-provider-") or command[:2] == ["agent-runs", "invoke"]
            )

            def created(owner, *args, _owners=owners, **kwargs):
                original_init(owner, *args, **kwargs)
                _owners.append(owner)

            def close(selected, _closed=closed):
                _closed.append(selected)
                original_close(selected)

            def run(action, _expected_code=expected_code):
                stdout, stderr = io.StringIO(), io.StringIO()
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    result = action()
                self.assertEqual(result, _expected_code, stderr.getvalue())
                self.assertEqual(stderr.getvalue(), "")
                return stdout.getvalue()

            with (
                self.subTest(command=command[0]),
                patch.object(SQLiteConnectionOwner, "__init__", created),
                patch.object(selection.SelectedCoreStorage, "close", close),
            ):
                dispatched = run(partial(cli.main, arguments))
                self.assertEqual(len(owners), 1)
                self.assertEqual(len(closed), 1)
                self.assertEqual(owners[0].state().owned, 0)
                owners.clear()
                closed.clear()
                args = cli.parse_args(arguments)
                standalone = run(partial(args.func, args))
                self.assertEqual(standalone, dispatched)
                self.assertEqual(len(owners), 1)
                self.assertEqual(len(closed), 1)
                self.assertEqual(owners[0].state().owned, 0)
