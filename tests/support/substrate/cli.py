from __future__ import annotations

import io
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import closing, contextmanager
from json import dumps, loads
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.main import main
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    load_migrations,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.governance.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import PermissionGrantRecord, RiskClass
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.services.permissions.grants import PermissionGrantService
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

PERMISSION_GATE_PROVIDER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe"
PERMISSION_GATE_PROVIDER_ID = "ai.branespace.system.permission_gate_probe.default"
PERMISSION_GATE_CALLER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe_caller"
PERMISSION_GATE_CAPABILITY_NAME = "system.permission_gate_probe.observe"
CLI_BINDING_CAPABILITY_NAME = "context.composer"
CLI_BINDING_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.cli_context_composer"
CLI_BINDING_PROVIDER_ID = "ai.branespace.fixture.cli_context_composer.default"
CLI_BINDING_AUDITOR_CAPABILITY_NAME = "context.auditor"


def expected_migration_status_line() -> str:
    migrations = load_migrations()
    return f"migrations: pass ({len(migrations)} applied, latest {migrations[-1].version})"


def permission_change_args(
    home: Path, action: str, caller: str, capability: str, risk: str, *options: str
) -> list[str]:
    return [
        "permission-grants",
        action,
        "--home",
        str(home),
        "--caller-plugin-id",
        caller,
        "--capability-name",
        capability,
        "--risk-class",
        risk,
        *options,
    ]


def probe_args(command: str, action: str, home: Path, source: Path) -> list[str]:
    return [
        command,
        action,
        "--home",
        str(home),
        "--caller-plugin-id",
        "ai.branespace.system.caller_probe",
        "--capability-name",
        "system.provider_probe.observe",
        "--plugin-source-root",
        str(source),
    ]


def plugin_source_args(
    action: str, home: Path, source: Path, plugin_id: str | None = None
) -> list[str]:
    target = [] if plugin_id is None else [plugin_id]
    return ["plugins", action, *target, "--home", str(home), "--plugin-source-root", str(source)]


class LocalCliTestCase(unittest.TestCase):
    def assert_cli_success(self, args: list[str]) -> str:
        code, stdout, stderr = self.run_cli(args)
        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        return stdout

    def init_cli_home(self, home: Path) -> None:
        self.assert_cli_success(["init", "--home", str(home)])

    @contextmanager
    def initialized_cli_home(self) -> Iterator[Path]:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir) / ".branespace"
            self.init_cli_home(home)
            yield home

    def assert_padded_caller_rejected(self, command: str, action: str) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    command,
                    action,
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    " padded ",
                    "--capability-name",
                    "system.provider_probe.observe",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("caller_plugin_id must not be empty or padded.", stderr)
            self.assertFalse(app_home.exists())

    def create_cli_text(self, home: Path, text: str):
        code, stdout, stderr = self.run_cli(
            [
                "conversations",
                "create-text-message",
                "--home",
                str(home),
                "--plugin-source-root",
                str(PROJECT_ROOT / "plugins"),
                "--text",
                text,
            ]
        )
        self.assertEqual(code, 0, stdout + stderr)
        return loads(stdout)

    def append_cli_text(self, home: Path, conversation_id: str, text: str) -> None:
        self.assert_cli_success(
            [
                "conversations",
                "append-text-message",
                conversation_id,
                "--home",
                str(home),
                "--plugin-source-root",
                str(PROJECT_ROOT / "plugins"),
                "--text",
                text,
            ]
        )

    def install_enable_activate(
        self, app_home: Path, plugin_id: str, plugin_source_root: Path
    ) -> None:
        target = [plugin_id, "--home", str(app_home)]
        source = ["--plugin-source-root", str(plugin_source_root)]
        self.assert_cli_success(["plugins", "install", *target, *source])
        self.assert_cli_success(["plugins", "enable", *target])
        self.assert_cli_success(["plugins", "activate", *target, *source])

    def install_probe_plugins(self, home: Path, source: Path) -> None:
        self.install_enable_activate(home, "ai.branespace.system.provider_probe", source)
        self.install_enable_activate(home, "ai.branespace.system.caller_probe", source)

    def install_enable_activate_permission_gate_plugins(
        self,
        app_home: Path,
        plugin_source_root: Path,
    ) -> None:
        self.install_enable_activate(
            app_home,
            PERMISSION_GATE_PROVIDER_PLUGIN_ID,
            plugin_source_root,
        )
        self.install_enable_activate(
            app_home,
            PERMISSION_GATE_CALLER_PLUGIN_ID,
            plugin_source_root,
        )

    def run_cli(self, args: list[str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()

        with patch("sys.stdout", stdout), patch("sys.stderr", stderr):
            try:
                code = main(args)
            except SystemExit as exc:
                code = int(exc.code)

        return code, stdout.getvalue(), stderr.getvalue()


def assert_preset_help(case: LocalCliTestCase, family: str) -> None:
    output = case.assert_cli_success([family, "presets", "--help"])
    for command in ("list", "show", "create", "replace", "delete", "set-default", "clear-default"):
        case.assertIn(command, output)


def assert_preset_lifecycle(
    case: LocalCliTestCase,
    family: str,
    *,
    display_name: str,
    create: list[str],
    replace: list[str],
    list_presets,
    get_preset,
    matches_event,
) -> None:
    from tests.support.substrate.home import initialized_home

    with tempfile.TemporaryDirectory() as tmpdir:
        home = initialized_home(tmpdir)

        def args(*command: str) -> list[str]:
            return [family, "presets", *command, "--home", str(home)]

        def success(*command: str) -> str:
            return case.assert_cli_success(args(*command))

        case.assertIn(f'display_name: "{display_name}"', success("create", *create))
        created = list_presets(home=home).presets[0]
        case.assertIn("returned_count: 1", success("list"))
        preset_id = created.preset_id
        success("replace", preset_id, "--expected-revision", created.revision, *replace)
        replaced = get_preset(home=home, preset_id=preset_id)
        code, _, stderr = case.run_cli(
            args("set-default", preset_id, "--expected-revision", created.revision)
        )
        case.assertEqual(code, 1)
        case.assertIn("revision changed", stderr)
        current = (preset_id, "--expected-revision", replaced.revision)
        case.assertIn("changed: yes", success("set-default", *current))
        default = list_presets(home=home).default
        assert default is not None
        cleared = success(
            "clear-default",
            "--expected-preset-id",
            default.preset_id,
            "--expected-preset-revision",
            default.preset_revision,
        )
        case.assertIn("default: none", cleared)
        case.assertIn('status: "deleted"', success("delete", *current))
        case.assertIn('status: "deleted"', success("show", preset_id))

        with closing(connect_database(database_path(home))) as connection:
            origins = {
                event.payload["command_origin"]
                for event in SQLiteEventStore(connection).list_events()
                if matches_event(event)
            }
        case.assertEqual(origins, {"local.cli"})


def lifecycle_records_and_event_types(
    app_home: Path,
) -> tuple[tuple[PluginLifecycleRecord, ...], tuple[str, ...]]:
    with closing(connect_database(database_path(app_home))) as connection:
        records = SQLitePluginLifecycleStore(connection).list_records()
        event_types = tuple(
            event.event_type
            for event in SQLiteEventStore(connection).list_events()
            if event.source == "kernel.plugins"
        )
    return records, event_types


def permission_grants_and_event_types(
    app_home: Path,
) -> tuple[tuple[PermissionGrantRecord, ...], tuple[str, ...]]:
    with closing(connect_database(database_path(app_home))) as connection:
        grants = SQLitePermissionGrantStore(connection).list_grants()
        event_types = tuple(
            event.event_type for event in SQLiteEventStore(connection).list_events()
        )
    return grants, event_types


def write_cli_low_risk_handlerless_fixture(source_root: Path) -> tuple[str, str, str, str]:
    provider_plugin_id = "ai.branespace.fixture.cli_handlerless_provider"
    caller_plugin_id = "ai.branespace.fixture.cli_handlerless_caller"
    capability_name = "fixture.cli_handlerless.observe"
    provider_id = "ai.branespace.fixture.cli_handlerless_provider.default"

    provider_dir = source_root / "cli-handlerless-provider"
    write_manifest(
        provider_dir / "plugin.json",
        plugin_id=provider_plugin_id,
        name="CLI Handlerless Provider",
        provides=(capability_name,),
        entrypoints={"python": "provider_runtime:register"},
    )
    (provider_dir / "provider_runtime.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={provider_id!r},",
                f"        capability_name={capability_name!r},",
                "        risk_class='low',",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )

    caller_dir = source_root / "cli-handlerless-caller"
    write_manifest(
        caller_dir / "plugin.json",
        plugin_id=caller_plugin_id,
        name="CLI Handlerless Caller",
        requires=(capability_name,),
        entrypoints={"python": "caller_runtime:register"},
    )
    (caller_dir / "caller_runtime.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    return None",
                "",
            )
        ),
        encoding="utf-8",
    )

    return provider_plugin_id, caller_plugin_id, capability_name, provider_id


def write_cli_binding_provider_fixture(source_root: Path) -> Path:
    provider_dir = source_root / "cli-context-composer"
    write_manifest(
        provider_dir / "plugin.json",
        plugin_id=CLI_BINDING_PROVIDER_PLUGIN_ID,
        name="CLI Context Composer",
        provides=(CLI_BINDING_CAPABILITY_NAME,),
        entrypoints={"python": "composer_runtime:register"},
    )
    (provider_dir / "composer_runtime.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={CLI_BINDING_PROVIDER_ID!r},",
                f"        capability_name={CLI_BINDING_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return provider_dir / "plugin.json"


def append_malformed_activation_event(app_home: Path, *, plugin_id: str) -> None:
    # Give the fixture a current reference despite its missing version. Reads validate normally.
    with (
        closing(connect_database(database_path(app_home))) as connection,
        patch(
            "branespace.data_layer.sqlite.extensions.plugins.store.activation_plugin_id",
            return_value=plugin_id,
        ),
    ):
        SQLiteEventStore(connection).append(
            event_type="kernel.plugin.activation.succeeded",
            actor_id=None,
            source="kernel.plugins",
            payload={"plugin_id": plugin_id},
        )


def install_lifecycle_record(
    app_home: Path,
    *,
    plugin_id: str,
    name: str = "Fixture Provider",
    state: PluginLifecycleState = PluginLifecycleState.INSTALLED,
    source_root: str = "/fixture/plugins",
    manifest_path: str = "/fixture/plugins/fixture.provider/plugin.json",
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        store = SQLitePluginLifecycleStore(connection)
        store.install(
            plugin_id=plugin_id,
            name=name,
            version="0.1.0",
            source_root=source_root,
            manifest_path=manifest_path,
        )
        if state is not PluginLifecycleState.INSTALLED:
            store.update_state(plugin_id=plugin_id, state=state)


def grant_permission(
    app_home: Path,
    *,
    caller_plugin_id: str,
    capability_name: str,
    risk_class: RiskClass,
) -> PermissionGrantRecord:
    with closing(connect_database(database_path(app_home))) as connection:
        return PermissionGrantService(
            grants=SQLitePermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            actor_id="system",
        )


def append_cli_capability_trace_event(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).append(
            event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            actor_id="test",
            source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            payload=capability_invocation_trace_payload(
                invocation_id="cli-capability-invocation-1",
                command_name="kernel.capability_invocations.invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id="ai.branespace.fixture.caller",
                capability_name="fixture.search",
                requested_provider_id="fixture.search.default",
                selected_provider_id="fixture.search.default",
                selected_provider_plugin_id="ai.branespace.fixture.search",
                selected_capability_name="fixture.search",
                selected_risk_class="low",
                invocation_state="succeeded",
                invocation_reason="provider handler returned a JSON object.",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            ),
        )


class RecordingSecretVault:
    def __init__(self) -> None:
        self.calls: list[tuple[str, SecretRef, SecretValue | None]] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return any(call_secret_ref == secret_ref for _, call_secret_ref, _ in self.calls)

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("store", secret_ref, secret_value))

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("update", secret_ref, secret_value))

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self.calls.append(("delete", secret_ref, None))

    def revealed_calls(self) -> tuple[tuple[str, str, str | None], ...]:
        return tuple(
            (
                operation,
                str(secret_ref),
                secret_value.reveal() if secret_value is not None else None,
            )
            for operation, secret_ref, secret_value in self.calls
        )


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    name: str | None = None,
    version: str = "0.1.0",
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    brane_types: tuple[str, ...] = (),
    relation_types: tuple[str, ...] = (),
    event_types: tuple[str, ...] = (),
    projections: tuple[str, ...] = (),
    streams: tuple[str, ...] = (),
    entrypoints: dict[str, str] | None = None,
    settings_schema: dict[str, object] | None = None,
    migrations: tuple[str, ...] = (),
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        dumps(
            {
                "id": plugin_id,
                "name": name or plugin_id,
                "version": version,
                "type": "feature",
                "entrypoints": entrypoints or {},
                "capabilities": {
                    "provides": [
                        {
                            "name": name,
                            "risk_class": "low",
                        }
                        for name in provides
                    ],
                    "requires": list(requires),
                },
                "brane_types": list(brane_types),
                "relation_types": list(relation_types),
                "event_types": list(event_types),
                "projections": list(projections),
                "streams": list(streams),
                "migrations": list(migrations),
                "settings_schema": settings_schema if settings_schema is not None else {},
            }
        ),
        encoding="utf-8",
    )


def sqlite_tables(connection) -> set[str]:
    return {
        row["name"]
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
