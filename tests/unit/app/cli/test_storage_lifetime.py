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
from branespace.app.cli.commands.agentic import computer_executions
from branespace.app.cli.commands.common import plugin_registries
from branespace.app.cli.main import node
from branespace.app.cli.main.storage import dispatch_with_storage
from branespace.app.cli.storage.lifetime import run_storage_command
from branespace.app.runtime.storage import selection
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class CliStorageLifetimeTests(unittest.TestCase):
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
