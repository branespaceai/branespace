from __future__ import annotations

import tempfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.secrets import (
    SecretRef,
    SecretValue,
)
from branespace.surfaces.http.features.governance.connections.contracts import (
    ConnectionRecordProjection,
)
from tests.support.plugins.catalog import PLUGIN_SOURCE_ROOTS
from tests.support.substrate.home import initialized_home as _pooled_initialized_home

OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
RAW_SECRET = "local-http-generated-delete-secret"
LOCAL_HTTP_EVENT_ORIGIN = {"surface": "local_http", "authority": "trusted_local_command"}


def initialized_home(tmpdir: str | Path) -> Path:
    from tests.support.substrate import home as substrate_home

    if (
        ensure_home is substrate_home._ORIGINAL_ENSURE_HOME
        and initialize_selected_core is substrate_home._ORIGINAL_INITIALIZE_SELECTED_CORE
    ):
        return _pooled_initialized_home(Path(tmpdir))
    app_home = ensure_home(Path(tmpdir) / ".branespace")
    initialize_selected_core(app_home)
    return app_home


def read_events(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).list_events()


def read_events_after(app_home: Path, sequence: int) -> tuple[object, ...]:
    return tuple(event for event in read_events(app_home) if event.sequence > sequence)


def last_event_sequence(app_home: Path) -> int:
    events = read_events(app_home)
    if not events:
        return 0
    return max(event.sequence for event in events)


def closed_object_schema(properties: dict[str, object]) -> dict[str, object]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": [],
    }


def activate_openai_plugin(app_home: Path) -> None:
    args = dict(home=app_home, plugin_id=OPENAI_PLUGIN_ID, command_origin=LOCAL_CLI_COMMAND_ORIGIN)
    with select_core_storage(app_home) as selected:
        config = selected.plugin_configuration_storage()
        install_plugin(**args, plugin_source_roots=PLUGIN_SOURCE_ROOTS, storage_provider=config)
        enable_plugin(**args, storage_provider=config)
        result = activate_plugin(
            **args,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            storage_provider=selected.conversation_storage(),
        )
        if not result.activated:
            raise AssertionError(f"{OPENAI_PLUGIN_ID}: {result.failure_code}")


@contextmanager
def active_openai_home() -> Iterator[Path]:
    with tempfile.TemporaryDirectory() as tmpdir:
        home = initialized_home(tmpdir)
        activate_openai_plugin(home)
        yield home


class RecordingSecretVault:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str | None]] = []

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("store", str(secret_ref), secret_value.reveal()))

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("update", str(secret_ref), secret_value.reveal()))

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self.calls.append(("delete", str(secret_ref), None))

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return any(call[1] == str(secret_ref) for call in self.calls)

    def revealed_calls(self) -> tuple[tuple[str, str, str | None], ...]:
        return tuple(self.calls)


def connection_record_projection(
    *,
    settings: dict[str, object],
    secret_refs: dict[str, str],
) -> ConnectionRecordProjection:
    return ConnectionRecordProjection(
        connection_id="conn_0123456789abcdef0123456789abcdef",
        display_name="OpenAI",
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        declaring_plugin_id="ai.branespace.provider.openai",
        connection_type_digest="sha256:" + "0" * 64,
        status="active",
        settings=settings,
        secret_refs=secret_refs,
        created_at="2026-07-03T00:00:00Z",
        updated_at="2026-07-03T00:00:00Z",
        disabled_at=None,
        deleted_at=None,
    )


def connection_rows(app_home: Path) -> tuple[dict[str, object], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        rows = connection.execute(
            """
            SELECT connection_id, display_name, status
            FROM connections
            ORDER BY created_at, connection_id
            """
        ).fetchall()
    return tuple(dict(row) for row in rows)
