from __future__ import annotations

import io
import unittest
from contextlib import closing
from json import dumps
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


class LocalCliTestCase(unittest.TestCase):
    def install_enable_activate(
        self,
        app_home: Path,
        plugin_id: str,
        plugin_source_root: Path,
    ) -> None:
        install_code, install_stdout, install_stderr = self.run_cli(
            [
                "plugins",
                "install",
                plugin_id,
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
            ]
        )
        self.assertEqual(install_code, 0, install_stdout + install_stderr)
        self.assertEqual(install_stderr, "")

        enable_code, enable_stdout, enable_stderr = self.run_cli(
            [
                "plugins",
                "enable",
                plugin_id,
                "--home",
                str(app_home),
            ]
        )
        self.assertEqual(enable_code, 0, enable_stdout + enable_stderr)
        self.assertEqual(enable_stderr, "")

        activate_code, activate_stdout, activate_stderr = self.run_cli(
            [
                "plugins",
                "activate",
                plugin_id,
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
            ]
        )
        self.assertEqual(activate_code, 0, activate_stdout + activate_stderr)
        self.assertEqual(activate_stderr, "")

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
    with closing(connect_database(database_path(app_home))) as connection:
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
