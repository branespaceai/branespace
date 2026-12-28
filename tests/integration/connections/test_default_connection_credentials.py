from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.governance.connections import (
    DefaultConnectionCredentialError,
    configure_default_connection_credential,
    create_connection,
    list_connections,
    set_global_default_connection,
)
from branespace.app.services.governance.local_access.http_secrets import (
    configure_default_connection_credential_from_local_http,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.ports.substrate.secrets import SecretBackendUnavailable, SecretNotFound
from tests.support.connections.fixtures import OPENAI_CONNECTION_TYPE_ID, active_openai_home
from tests.support.extensions.plugin_activation import connection_manifest_data
from tests.support.plugins.catalog import PLUGIN_SOURCE_ROOTS
from tests.support.substrate.home import initialized_home, sqlite_storage_provider

REQUIREMENT_NAME = "api_key"


class DefaultConnectionCredentialTests(unittest.TestCase):
    def assert_automatic_creation_refused(
        self,
        *,
        plugin_id: str,
        required_settings: list[str],
        required_secrets: dict[str, str],
        reason: str,
    ) -> None:
        connection_type_id = f"{plugin_id}.connection.account"
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "catalog"
            write_connection_plugin(
                plugin_source_root=plugin_source_root,
                plugin_id=plugin_id,
                connection_type_id=connection_type_id,
                required_settings=required_settings,
                required_secrets=required_secrets,
            )
            roots = (plugin_source_root,)
            activate_plugin_contract(
                app_home=app_home,
                plugin_id=plugin_id,
                plugin_source_roots=roots,
            )
            vault = MemorySecretVault()

            with self.assertRaises(DefaultConnectionCredentialError) as context:
                configure_default_connection_credential(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    plugin_source_roots=roots,
                    connection_type_id=connection_type_id,
                    requirement_name=REQUIREMENT_NAME,
                    secret_value="must-not-be-written",
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    vault=vault,
                )

            connections = list_connections(
                storage_provider=sqlite_storage_provider(app_home), home=app_home
            ).connections

        self.assertIn(reason, str(context.exception))
        self.assertEqual(vault.write_calls, [])
        self.assertEqual(connections, ())

    def test_post_vault_metadata_failure_stays_outcome_unknown_and_is_not_retried(
        self,
    ) -> None:
        initial_secret = "initial-post-effect-test-credential"
        rotated_secret = "rotated-post-effect-test-credential"
        replay_secret = "replay-must-not-run-test-credential"
        with active_openai_home() as app_home:
            vault = MemorySecretVault()
            configure_default_connection_credential_from_local_http(
                **credential_args(app_home, vault),
                authority_scope=f"app_home:{app_home}",
                idempotency_key="default-credential-initial-1",
                secret_value=initial_secret,
            )
            connection = list_connections(
                storage_provider=sqlite_storage_provider(app_home), home=app_home
            ).connections[0]
            raw_ref = connection.secret_refs[REQUIREMENT_NAME]
            vault.write_calls.clear()
            kwargs = dict(
                **credential_args(app_home, vault),
                authority_scope=f"app_home:{app_home}",
                idempotency_key="default-credential-uncertain-1",
            )

            with patch(
                "branespace.app.services.governance.secrets.commands._append_secret_lifecycle_event",
                side_effect=sqlite3.OperationalError("metadata write failed"),
            ):
                uncertain = configure_default_connection_credential_from_local_http(
                    **kwargs, secret_value=rotated_secret
                )
            replay = configure_default_connection_credential_from_local_http(
                **kwargs, secret_value=replay_secret
            )
            with closing(connect_database(database_path(app_home))) as connection_db:
                row = connection_db.execute(
                    """
                    SELECT state
                    FROM command_idempotency
                    WHERE command_name = ? AND idempotency_key = ?
                    """,
                    (
                        "kernel.connections.default_credential.configure",
                        "default-credential-uncertain-1",
                    ),
                ).fetchone()

        self.assertEqual(uncertain.result_state, "outcome_unknown")
        self.assertEqual(uncertain.idempotency_record_state, "in_progress")
        self.assertEqual(replay.result_state, "outcome_unknown")
        self.assertEqual(replay.idempotency_state, "duplicate_in_progress")
        self.assertEqual(replay.idempotency_record_state, "in_progress")
        self.assertEqual(vault.write_calls, [("update", raw_ref)])
        self.assertEqual(vault.reveal(raw_ref), rotated_secret)
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row["state"], "in_progress")
        for result in (uncertain, replay):
            surface = repr(result)
            self.assertNotIn(initial_secret, surface)
            self.assertNotIn(rotated_secret, surface)
            self.assertNotIn(replay_secret, surface)

    def assert_no_secret_derivative_fields(self, value: object) -> None:
        forbidden = {
            "secret_value",
            "secret_values",
            "secret_value_hash",
            "secret_value_length",
            "secret_fingerprint",
        }
        if isinstance(value, dict):
            self.assertTrue(forbidden.isdisjoint(value))
            for nested in value.values():
                self.assert_no_secret_derivative_fields(nested)
        elif isinstance(value, list | tuple):
            for nested in value:
                self.assert_no_secret_derivative_fields(nested)


class MemorySecretVault:
    def __init__(self, initial: dict[str, str] | None = None) -> None:
        self._values = {
            raw_ref: SecretValue(raw_value) for raw_ref, raw_value in (initial or {}).items()
        }
        self.write_calls: list[tuple[str, str]] = []
        self.read_calls = 0
        self.has_secret_unavailable = False

    def has_secret(self, secret_ref: SecretRef) -> bool:
        if self.has_secret_unavailable:
            raise SecretBackendUnavailable("private backend detail")
        return str(secret_ref) in self._values

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self.read_calls += 1
        try:
            return self._values[str(secret_ref)]
        except KeyError:
            raise SecretNotFound("secret not found") from None

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raw_ref = str(secret_ref)
        self._values[raw_ref] = secret_value
        self.write_calls.append(("store", raw_ref))

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raw_ref = str(secret_ref)
        if raw_ref not in self._values:
            raise SecretNotFound("secret not found")
        self._values[raw_ref] = secret_value
        self.write_calls.append(("update", raw_ref))

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self._values.pop(str(secret_ref), None)

    def reveal(self, raw_ref: str) -> str:
        return self._values[raw_ref].reveal()


def credential_args(
    home: Path,
    vault: MemorySecretVault,
    *,
    connection_type_id: str = OPENAI_CONNECTION_TYPE_ID,
    requirement_name: str = REQUIREMENT_NAME,
):
    return dict(
        storage_provider=sqlite_storage_provider(home),
        home=home,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        connection_type_id=connection_type_id,
        requirement_name=requirement_name,
        vault=vault,
    )


def configure_openai(home: Path, vault: MemorySecretVault, value: str):
    return configure_default_connection_credential(
        **credential_args(home, vault),
        secret_value=value,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
    )


def set_default_ref(home: Path, display_name: str, raw_ref: str) -> None:
    connection = create_connection(
        storage_provider=sqlite_storage_provider(home),
        home=home,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        display_name=display_name,
        settings={},
        secret_refs={REQUIREMENT_NAME: raw_ref},
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    set_global_default_connection(
        storage_provider=sqlite_storage_provider(home),
        home=home,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        connection_id=connection.connection_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def reservation_count(home: Path) -> int:
    with closing(connect_database(database_path(home))) as connection:
        return connection.execute(
            "SELECT COUNT(*) FROM command_idempotency WHERE command_name = ?",
            ("kernel.connections.default_credential.configure",),
        ).fetchone()[0]


def activate_plugin_contract(
    *,
    app_home: Path,
    plugin_id: str,
    plugin_source_roots: tuple[Path, ...],
) -> None:
    install_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=plugin_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def write_connection_plugin(
    *,
    plugin_source_root: Path,
    plugin_id: str,
    connection_type_id: str,
    required_settings: list[str],
    required_secrets: dict[str, str],
) -> None:
    plugin_directory = plugin_source_root / "required-settings"
    plugin_directory.mkdir(parents=True)
    manifest = connection_manifest_data(
        plugin_id,
        name="Required Settings Fixture",
        connection_types=[
            {
                "id": connection_type_id,
                "display_name": "Required Settings",
                "aliases": [],
                "settings_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"endpoint": {"type": "string"}},
                    "required": required_settings,
                },
                "secret_requirements": {
                    name: {"kind": "api_key", "required": True, "display_name": label}
                    for name, label in required_secrets.items()
                },
                "advertised_roles": ["web.search"],
                "default_recommended": True,
            }
        ],
    )
    (plugin_directory / "plugin.json").write_text(
        json.dumps(manifest, sort_keys=True),
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
