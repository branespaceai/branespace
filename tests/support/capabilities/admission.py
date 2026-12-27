from __future__ import annotations

from contextlib import closing
from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.governance.permissions.commands import grant_permission
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.governance.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.permissions.grants import PermissionGrantService
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT
from tests.support.plugins.lifecycle import write_manifest as _write_manifest
from tests.support.substrate.home import initialized_home

INERT_CALLER_SOURCE = (
    "from __future__ import annotations\n\n\ndef register(context):\n    return None\n"
)

PLUGIN_SOURCE_ROOT = CONFORMANCE_PLUGIN_SOURCE_ROOT

PROVIDER_PLUGIN_ID = "ai.branespace.system.provider_probe"
PROVIDER_ID = "ai.branespace.system.provider_probe.default"
CALLER_PLUGIN_ID = "ai.branespace.system.caller_probe"
CAPABILITY_NAME = "system.provider_probe.observe"
PERMISSION_GATE_PROVIDER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe"
PERMISSION_GATE_PROVIDER_ID = "ai.branespace.system.permission_gate_probe.default"
PERMISSION_GATE_CALLER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe_caller"
PERMISSION_GATE_CAPABILITY_NAME = "system.permission_gate_probe.observe"

HIGH_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.high_provider"
HIGH_CALLER_PLUGIN_ID = "ai.branespace.fixture.high_caller"
SECOND_HIGH_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.second_high_provider"
BROWSER_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.browser_provider"
BROKEN_RUNTIME_PLUGIN_ID = "ai.branespace.fixture.broken_runtime"
HIGH_CAPABILITY_NAME = "fixture.high.observe"
BROWSER_CAPABILITY_NAME = "browser.navigate"
HIGH_PROVIDER_ID = "ai.branespace.fixture.high_provider.default"
SECOND_HIGH_PROVIDER_ID = "ai.branespace.fixture.second_high_provider.default"
BROWSER_PROVIDER_ID = "ai.branespace.fixture.browser_provider.default"
RUNTIME_PROBE_PLUGIN_ID = "ai.branespace.system.runtime_probe"
RUNTIME_OBSERVATION_EVENT_TYPE = "kernel.plugin.runtime.observation.recorded"
EXPECTED_PROVIDER_DIAGNOSTIC_LIMIT = 50

LOW_RISK_REASON = "declared low-risk capability allowed."
GRANT_MATCHED_REASON = "explicit grant matched."
HIGH_RISK_REASON = "risk class high requires an explicit grant."

LOW_HANDLERLESS_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.low_handlerless_provider"
LOW_HANDLERLESS_CALLER_PLUGIN_ID = "ai.branespace.fixture.low_handlerless_caller"
LOW_HANDLERLESS_CAPABILITY_NAME = "fixture.low.observe"
LOW_HANDLERLESS_PROVIDER_ID = "ai.branespace.fixture.low_handlerless_provider.default"
RAISING_HANDLER_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.raising_handler_provider"
RAISING_HANDLER_CALLER_PLUGIN_ID = "ai.branespace.fixture.raising_handler_caller"
RAISING_HANDLER_CAPABILITY_NAME = "fixture.raising.observe"
RAISING_HANDLER_PROVIDER_ID = "ai.branespace.fixture.raising_handler_provider.default"


def single_probe_home(root: Path, plugin_id: str) -> Path:
    home = initialized_home(root)
    activate_capability_fixtures(home, PLUGIN_SOURCE_ROOT, (plugin_id,))
    return home


def activate_probe(app_home: Path) -> Path:
    activate_capability_fixtures(
        app_home, PLUGIN_SOURCE_ROOT, (PROVIDER_PLUGIN_ID, CALLER_PLUGIN_ID)
    )
    return app_home


def high_risk_inputs(app_home: Path, *, second_provider: bool = False):
    source = app_home.parent / "plugins"
    providers = {HIGH_PROVIDER_PLUGIN_ID: HIGH_PROVIDER_ID}
    if second_provider:
        providers[SECOND_HIGH_PROVIDER_PLUGIN_ID] = SECOND_HIGH_PROVIDER_ID
    for plugin_id, provider_id in providers.items():
        write_provider_fixture(source, plugin_id, provider_id)
    write_caller_fixture(source)
    activate_capability_fixtures(app_home, source, (*providers, HIGH_CALLER_PLUGIN_ID))
    return dict(
        home=app_home,
        caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
        capability_name=HIGH_CAPABILITY_NAME,
        plugin_source_roots=(source,),
    )


def initialized_permission_gate_home(root: str | Path) -> Path:
    app_home = initialized_home(Path(root))
    plugins = (PERMISSION_GATE_PROVIDER_PLUGIN_ID, PERMISSION_GATE_CALLER_PLUGIN_ID)
    activate_capability_fixtures(app_home, PLUGIN_SOURCE_ROOT, plugins)
    return app_home


def grant_permission_gate(app_home: Path) -> None:
    grant_permission(
        home=app_home,
        caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
        capability_name=PERMISSION_GATE_CAPABILITY_NAME,
        risk_class="high",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def grant_and_revoke_permission_gate(app_home: Path) -> None:
    grant_permission_gate(app_home)
    with closing(connect_database(database_path(app_home))) as connection:
        service = PermissionGrantService(
            grants=SQLitePermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )
        service.revoke(
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            actor_id="revoke-user",
        )


def remove_canonical_grant_projection(
    app_home: Path,
    *,
    caller_plugin_id: str = PERMISSION_GATE_CALLER_PLUGIN_ID,
    capability_name: str = PERMISSION_GATE_CAPABILITY_NAME,
    risk_class: str = "high",
) -> None:
    """Keep the selected schema and canonical grant event, remove only its projected row."""
    grant_permission(
        home=app_home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        risk_class=risk_class,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    with closing(connect_database(database_path(app_home))) as connection, connection:
        deleted = connection.execute(
            "DELETE FROM permission_grants WHERE caller_plugin_id = ? AND capability_name = ? "
            "AND risk_class = ?",
            (caller_plugin_id, capability_name, risk_class),
        )
        if deleted.rowcount != 1:
            raise AssertionError("Expected one projected grant for the permission read fixture.")


def permission_grant_rows(app_home: Path) -> tuple[dict[str, object], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        rows = connection.execute(
            """
            SELECT
                caller_plugin_id,
                capability_name,
                risk_class,
                granted_by,
                granted_at,
                status,
                revoked_by,
                revoked_at
            FROM permission_grants
            ORDER BY caller_plugin_id, capability_name, risk_class
            """
        ).fetchall()
    return tuple(dict(row) for row in rows)


def plugin_lifecycle_rows(app_home: Path) -> tuple[dict[str, object], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        rows = connection.execute(
            """
            SELECT
                plugin_id,
                name,
                version,
                state,
                source_root,
                manifest_path,
                installed_at,
                updated_at
            FROM plugin_lifecycle
            ORDER BY plugin_id
            """
        ).fetchall()
    return tuple(dict(row) for row in rows)


def activate_diagnostic_providers(home: Path, source: Path, count: int) -> tuple[str, ...]:
    plugin_ids = tuple(f"ai.branespace.fixture.many_provider_{i:03d}" for i in range(count))
    provider_ids = tuple(f"{plugin_id}.default" for plugin_id in plugin_ids)
    for plugin_id, provider_id in zip(plugin_ids, provider_ids, strict=True):
        write_provider_fixture(source, plugin_id, provider_id)

    activate_capability_fixtures(home, source, plugin_ids)
    return provider_ids


def activate_capability_fixtures(home: Path, source: Path, plugin_ids: tuple[str, ...]) -> None:
    # Share only the storage selection. Each command still opens its own session.
    with select_core_storage(home) as selected:
        config = selected.plugin_configuration_storage()
        runtime = selected.conversation_storage()
        for plugin_id in plugin_ids:
            args = dict(home=home, plugin_id=plugin_id, command_origin=LOCAL_CLI_COMMAND_ORIGIN)
            install_plugin(**args, plugin_source_roots=(source,), storage_provider=config)
            enable_plugin(**args, storage_provider=config)
            result = activate_plugin(
                **args, plugin_source_roots=(source,), storage_provider=runtime
            )
            if not result.activated:
                raise AssertionError(f"{plugin_id}: {result.failure_code}")


def write_provider_fixture(
    source_root: Path,
    plugin_id: str,
    provider_id: str,
    *,
    capability_name: str = HIGH_CAPABILITY_NAME,
    risk_class: str = "high",
) -> Path:
    module_name = plugin_id.rsplit(".", 1)[-1]
    plugin_dir = source_root / module_name
    plugin_dir.mkdir(parents=True)
    _write_manifest(
        plugin_dir,
        plugin_id=plugin_id,
        entrypoint=f"{module_name}:register",
        provides=[{"name": capability_name, "risk_class": risk_class}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={provider_id!r},",
                f"        capability_name={capability_name!r},",
                f"        risk_class={risk_class!r},",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_caller_fixture(
    source_root: Path,
    *,
    plugin_id: str = HIGH_CALLER_PLUGIN_ID,
    capability_name: str = HIGH_CAPABILITY_NAME,
) -> Path:
    plugin_dir = source_root / plugin_id.rsplit(".", 1)[-1]
    plugin_dir.mkdir(parents=True)
    return write_inert_caller(plugin_dir, plugin_id, capability_name)


def write_inert_caller(plugin_dir: Path, plugin_id: str, capability_name: str) -> Path:
    _write_manifest(
        plugin_dir,
        plugin_id=plugin_id,
        entrypoint=f"{plugin_dir.name}:register",
        provides=[],
        requires=[capability_name],
    )
    (plugin_dir / f"{plugin_dir.name}.py").write_text(INERT_CALLER_SOURCE, encoding="utf-8")
    return plugin_dir / "plugin.json"


def mismatched_provider_home(root: Path, *, with_caller: bool) -> tuple[Path, Path]:
    home = initialized_home(root)
    source = root / "plugins"
    write_provider_fixture(source, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
    write_provider_fixture(
        source,
        BROWSER_PROVIDER_PLUGIN_ID,
        BROWSER_PROVIDER_ID,
        capability_name=BROWSER_CAPABILITY_NAME,
    )
    plugins: tuple[str, ...] = (HIGH_PROVIDER_PLUGIN_ID, BROWSER_PROVIDER_PLUGIN_ID)
    if with_caller:
        write_caller_fixture(source)
        plugins += (HIGH_CALLER_PLUGIN_ID,)
    activate_capability_fixtures(home, source, plugins)
    return home, source


def broken_runtime_home(root: Path) -> tuple[Path, Path]:
    home = initialized_home(root)
    source_root = root / "plugins"
    plugin_dir = source_root / "broken_runtime"
    plugin_dir.mkdir(parents=True)
    _write_manifest(
        plugin_dir,
        plugin_id=BROKEN_RUNTIME_PLUGIN_ID,
        entrypoint="missing_runtime:register",
        provides=[{"name": CAPABILITY_NAME, "risk_class": "low"}],
        requires=[],
    )
    activate_capability_fixtures(home, source_root, (BROKEN_RUNTIME_PLUGIN_ID,))
    return home, source_root


def handlerless_home(root: Path) -> tuple[Path, Path]:
    home = initialized_home(root)
    source = root / "plugins"
    write_provider_fixture(
        source,
        LOW_HANDLERLESS_PROVIDER_PLUGIN_ID,
        LOW_HANDLERLESS_PROVIDER_ID,
        capability_name=LOW_HANDLERLESS_CAPABILITY_NAME,
        risk_class="low",
    )
    write_caller_fixture(
        source,
        plugin_id=LOW_HANDLERLESS_CALLER_PLUGIN_ID,
        capability_name=LOW_HANDLERLESS_CAPABILITY_NAME,
    )
    activate_capability_fixtures(
        home, source, (LOW_HANDLERLESS_PROVIDER_PLUGIN_ID, LOW_HANDLERLESS_CALLER_PLUGIN_ID)
    )
    return home, source


def raising_handler_home(root: Path) -> tuple[Path, Path]:
    home = initialized_home(root)
    source_root = root / "plugins"
    plugin_dir = source_root / "raising_handler_provider"
    module_name = "raising_handler_provider"
    _write_manifest(
        plugin_dir,
        plugin_id=RAISING_HANDLER_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": RAISING_HANDLER_CAPABILITY_NAME, "risk_class": "low"}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def handle(*args, **kwargs):",
                "    raise AssertionError('provider handler must not be invoked')",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={RAISING_HANDLER_PROVIDER_ID!r},",
                f"        capability_name={RAISING_HANDLER_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    write_caller_fixture(
        source_root,
        plugin_id=RAISING_HANDLER_CALLER_PLUGIN_ID,
        capability_name=RAISING_HANDLER_CAPABILITY_NAME,
    )
    activate_capability_fixtures(
        home, source_root, (RAISING_HANDLER_PROVIDER_PLUGIN_ID, RAISING_HANDLER_CALLER_PLUGIN_ID)
    )
    return home, source_root


def event_ids(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.id for event in SQLiteEventStore(connection).list_events())


def event_types(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.event_type for event in SQLiteEventStore(connection).list_events())


def lifecycle_states(app_home: Path) -> tuple[tuple[str, str], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            (record.plugin_id, record.state.value)
            for record in SQLitePluginLifecycleStore(connection).list_records()
        )


def grant_keys(app_home: Path) -> tuple[tuple[str, str, str], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            (
                grant.caller_plugin_id,
                grant.capability_name,
                grant.risk_class.value,
            )
            for grant in SQLitePermissionGrantStore(connection).list_grants()
        )
