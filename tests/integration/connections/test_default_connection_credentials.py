from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.governance.connections import (
    ConnectionQueryError,
    DefaultConnectionCredentialError,
    DefaultConnectionCredentialUnavailable,
    configure_default_connection_credential,
    create_connection,
    inspect_default_connection_credential,
    list_connections,
    set_global_default_connection,
)
from branespace.app.services.governance.local_access.http_secrets import (
    configure_default_connection_credential_from_local_http,
)
from branespace.app.services.governance.local_access.http_setup import setup_request_digest
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import PluginLifecycleReadError
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.command_idempotency import CommandIdempotencyScope
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.ports.substrate.secrets import SecretBackendUnavailable, SecretNotFound
from tests.support.plugins.catalog import PLUGIN_SOURCE_ROOTS
from tests.support.substrate.home import sqlite_storage_provider

OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
REQUIREMENT_NAME = "api_key"


class DefaultConnectionCredentialTests(unittest.TestCase):
    def test_create_inspect_and_rotate_keep_secret_refs_out_of_results(self) -> None:
        first_secret = "first-test-credential"
        second_secret = "second-test-credential"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_plugin_contract(
                app_home=app_home,
                plugin_id=OPENAI_PLUGIN_ID,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )
            vault = MemorySecretVault()

            before = inspect_default_connection_credential(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                requirement_name=REQUIREMENT_NAME,
                vault=vault,
            )
            created = configure_default_connection_credential(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                requirement_name=REQUIREMENT_NAME,
                secret_value=first_secret,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                vault=vault,
            )
            after_create = inspect_default_connection_credential(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                requirement_name=REQUIREMENT_NAME,
                vault=vault,
            )
            rotated = configure_default_connection_credential(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                requirement_name=REQUIREMENT_NAME,
                secret_value=second_secret,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                vault=vault,
            )
            connections = list_connections(
                storage_provider=sqlite_storage_provider(app_home), home=app_home
            ).connections

        self.assertFalse(before.configured)
        self.assertTrue(created.configured)
        self.assertEqual(created.operation, "created")
        self.assertTrue(after_create.configured)
        self.assertEqual(rotated.operation, "rotated")
        self.assertEqual(len(connections), 1)
        self.assertEqual(connections[0].display_name, "OpenAI")
        generated_ref = connections[0].secret_refs[REQUIREMENT_NAME]
        self.assertEqual(
            vault.write_calls,
            [("store", generated_ref), ("update", generated_ref)],
        )
        self.assertEqual(vault.reveal(generated_ref), second_secret)
        for result in (before, created, after_create, rotated):
            surface = repr(result)
            self.assertNotIn("secret_ref", surface)
            self.assertNotIn(generated_ref, surface)
            self.assertNotIn(first_secret, surface)
            self.assertNotIn(second_secret, surface)

    def test_configured_requires_the_bound_secret_to_exist_without_reading_it(self) -> None:
        missing_ref = "os:openai.missing"
        restored_secret = "restored-test-credential"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_plugin_contract(
                app_home=app_home,
                plugin_id=OPENAI_PLUGIN_ID,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )
            vault = MemorySecretVault()
            connection = create_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI missing credential",
                settings={},
                secret_refs={REQUIREMENT_NAME: missing_ref},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            set_global_default_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                connection_id=connection.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            before = inspect_default_connection_credential(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                requirement_name=REQUIREMENT_NAME,
                vault=vault,
            )
            restored = configure_default_connection_credential(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                requirement_name=REQUIREMENT_NAME,
                secret_value=restored_secret,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                vault=vault,
            )
            after = inspect_default_connection_credential(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                requirement_name=REQUIREMENT_NAME,
                vault=vault,
            )

        self.assertFalse(before.configured)
        self.assertEqual(vault.read_calls, 0)
        self.assertEqual(restored.operation, "created")
        self.assertTrue(after.configured)
        self.assertEqual(vault.write_calls, [("store", missing_ref)])

    def test_status_reports_backend_unavailability_without_misclassifying_configuration(
        self,
    ) -> None:
        raw_secret = "backend-unavailable-test-credential"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_plugin_contract(
                app_home=app_home,
                plugin_id=OPENAI_PLUGIN_ID,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )
            vault = MemorySecretVault()
            configure_default_connection_credential(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                requirement_name=REQUIREMENT_NAME,
                secret_value=raw_secret,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                vault=vault,
            )
            writes_before_unavailability = tuple(vault.write_calls)
            vault.has_secret_unavailable = True

            with self.assertRaises(DefaultConnectionCredentialUnavailable) as status_context:
                inspect_default_connection_credential(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    requirement_name=REQUIREMENT_NAME,
                    vault=vault,
                )
            with self.assertRaises(DefaultConnectionCredentialUnavailable) as configure_context:
                configure_default_connection_credential(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    requirement_name=REQUIREMENT_NAME,
                    secret_value="must-not-be-written",
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    vault=vault,
                )

        self.assertEqual(
            str(status_context.exception),
            "default connection credential status is unavailable.",
        )
        self.assertEqual(
            str(configure_context.exception),
            "default connection credential service is unavailable.",
        )
        for context in (status_context, configure_context):
            self.assertNotIn(raw_secret, str(context.exception))
            self.assertNotIn("must-not-be-written", str(context.exception))
            self.assertNotIn("private backend detail", str(context.exception))
            self.assertNotIn("os:", str(context.exception))
        self.assertEqual(tuple(vault.write_calls), writes_before_unavailability)

    def test_connection_query_failures_are_typed_and_sanitized_as_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_plugin_contract(
                app_home=app_home,
                plugin_id=OPENAI_PLUGIN_ID,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )
            vault = MemorySecretVault()
            with patch(
                "branespace.app.services.governance.connections.lifecycle.default_credentials."
                "resolve_global_default_connection_in_session",
                side_effect=ConnectionQueryError("private database detail"),
            ):
                with self.assertRaises(DefaultConnectionCredentialUnavailable) as status_context:
                    inspect_default_connection_credential(
                        storage_provider=sqlite_storage_provider(app_home),
                        home=app_home,
                        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                        requirement_name=REQUIREMENT_NAME,
                        vault=vault,
                    )
                with self.assertRaises(DefaultConnectionCredentialUnavailable) as configure_context:
                    configure_default_connection_credential(
                        storage_provider=sqlite_storage_provider(app_home),
                        home=app_home,
                        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                        requirement_name=REQUIREMENT_NAME,
                        secret_value="query-failure-private-sentinel",
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                        vault=vault,
                    )

        self.assertEqual(
            str(status_context.exception),
            "default connection credential service is unavailable.",
        )
        self.assertEqual(
            str(configure_context.exception),
            "default connection credential service is unavailable.",
        )
        for context in (status_context, configure_context):
            self.assertNotIn("private database detail", str(context.exception))
            self.assertNotIn("query-failure-private-sentinel", str(context.exception))
        self.assertEqual(vault.write_calls, [])

    def test_read_only_default_secret_ref_is_inspectable_but_not_rotated(self) -> None:
        for namespace in ("env", "dotenv"):
            with self.subTest(namespace=namespace), tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(Path(tmpdir))
                activate_plugin_contract(
                    app_home=app_home,
                    plugin_id=OPENAI_PLUGIN_ID,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                )
                raw_ref = f"{namespace}:OPENAI_API_KEY"
                vault = MemorySecretVault({raw_ref: "existing-test-credential"})
                connection = create_connection(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    display_name="OpenAI environment",
                    settings={},
                    secret_refs={REQUIREMENT_NAME: raw_ref},
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                set_global_default_connection(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    connection_id=connection.connection_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

                status = inspect_default_connection_credential(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    requirement_name=REQUIREMENT_NAME,
                    vault=vault,
                )
                with self.assertRaises(DefaultConnectionCredentialError) as context:
                    configure_default_connection_credential(
                        storage_provider=sqlite_storage_provider(app_home),
                        home=app_home,
                        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                        requirement_name=REQUIREMENT_NAME,
                        secret_value="replacement-test-credential",
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                        vault=vault,
                    )

                self.assertTrue(status.configured)
                self.assertEqual(vault.write_calls, [])
                self.assertNotIn(raw_ref, str(context.exception))
                self.assertNotIn("replacement-test-credential", str(context.exception))

    def test_automatic_creation_fails_closed_when_non_secret_settings_are_required(self) -> None:
        plugin_id = "ai.branespace.fixture.required_settings"
        connection_type_id = f"{plugin_id}.connection.account"
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "catalog"
            write_required_settings_plugin(
                plugin_source_root=plugin_source_root,
                plugin_id=plugin_id,
                connection_type_id=connection_type_id,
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

        self.assertIn("explicit non-secret settings", str(context.exception))
        self.assertEqual(vault.write_calls, [])
        self.assertEqual(connections, ())

    def test_local_http_idempotency_does_not_repeat_the_vault_effect(self) -> None:
        first_secret = "idempotent-first-test-credential"
        second_secret = "idempotent-second-test-credential"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_plugin_contract(
                app_home=app_home,
                plugin_id=OPENAI_PLUGIN_ID,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )
            vault = MemorySecretVault()
            authority_scope = f"app_home:{app_home}"
            kwargs = {
                "home": app_home,
                "storage_provider": sqlite_storage_provider(app_home),
                "authority_scope": authority_scope,
                "idempotency_key": "default-credential-create-1",
                "plugin_source_roots": PLUGIN_SOURCE_ROOTS,
                "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                "requirement_name": REQUIREMENT_NAME,
                "secret_value": first_secret,
                "vault": vault,
            }

            first = configure_default_connection_credential_from_local_http(**kwargs)
            duplicate = configure_default_connection_credential_from_local_http(
                **{**kwargs, "secret_value": second_secret}
            )
            with closing(connect_database(database_path(app_home))) as connection:
                row = connection.execute(
                    """
                    SELECT *
                    FROM command_idempotency
                    WHERE command_name = ? AND idempotency_key = ?
                    """,
                    (
                        "kernel.connections.default_credential.configure",
                        "default-credential-create-1",
                    ),
                ).fetchone()
                events = SQLiteEventStore(connection).list_events()

        self.assertEqual(first.result_state, "completed")
        self.assertEqual(duplicate.result_state, "outcome_unknown")
        self.assertEqual(duplicate.idempotency_state, "duplicate_completed")
        self.assertIsNotNone(first.default_credential)
        self.assertIsNone(duplicate.default_credential)
        self.assertEqual(len(vault.write_calls), 1)
        self.assertIsNotNone(row)
        assert row is not None
        persisted = dict(row)
        scope = CommandIdempotencyScope(
            command_name="kernel.connections.default_credential.configure",
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            authority_scope=authority_scope,
        )
        structural_payload = {
            "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
            "requirement_name": REQUIREMENT_NAME,
        }
        self.assertEqual(
            persisted["request_digest"],
            setup_request_digest(scope=scope, payload=structural_payload),
        )
        for secret in (first_secret, second_secret):
            secret_derived_digest = setup_request_digest(
                scope=scope,
                payload={**structural_payload, "secret_value": secret},
            )
            surfaces = (
                repr(first),
                repr(duplicate),
                json.dumps(persisted, sort_keys=True),
                repr(events),
            )
            for surface in surfaces:
                self.assertNotIn(secret, surface)
                self.assertNotIn(secret_derived_digest, surface)
        self.assert_no_secret_derivative_fields(persisted)
        for event in events:
            self.assert_no_secret_derivative_fields(event.payload)

    def test_invalid_selectors_are_rejected_before_idempotency_reservation(self) -> None:
        selector_sentinels = (
            ("private.selector.sentinel", REQUIREMENT_NAME),
            (OPENAI_CONNECTION_TYPE_ID, "private_requirement_sentinel"),
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_plugin_contract(
                app_home=app_home,
                plugin_id=OPENAI_PLUGIN_ID,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )
            vault = MemorySecretVault()

            for index, (connection_type_id, requirement_name) in enumerate(selector_sentinels):
                with self.subTest(
                    connection_type_id=connection_type_id,
                    requirement_name=requirement_name,
                ):
                    with self.assertRaises(DefaultConnectionCredentialError) as context:
                        configure_default_connection_credential_from_local_http(
                            storage_provider=sqlite_storage_provider(app_home),
                            home=app_home,
                            authority_scope=f"app_home:{app_home}",
                            idempotency_key=f"invalid-selector-{index}",
                            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                            connection_type_id=connection_type_id,
                            requirement_name=requirement_name,
                            secret_value="request-body-private-sentinel",
                            vault=vault,
                        )
                    self.assertNotIn(connection_type_id, str(context.exception))
                    self.assertNotIn(requirement_name, str(context.exception))
                    self.assertNotIn(
                        "request-body-private-sentinel",
                        str(context.exception),
                    )

            with closing(connect_database(database_path(app_home))) as connection:
                record_count = connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM command_idempotency
                    WHERE command_name = ?
                    """,
                    ("kernel.connections.default_credential.configure",),
                ).fetchone()[0]

        self.assertEqual(record_count, 0)
        self.assertEqual(vault.write_calls, [])

    def test_activation_contract_read_failure_is_unavailable_before_reservation(self) -> None:
        raw_secret = "activation-read-private-sentinel"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_plugin_contract(
                app_home=app_home,
                plugin_id=OPENAI_PLUGIN_ID,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )
            vault = MemorySecretVault()

            with (
                patch(
                    "branespace.data_layer.sqlite.extensions.plugins.store."
                    "SQLitePluginLifecycleStore.current_activation_facts",
                    side_effect=PluginLifecycleReadError("private lifecycle detail"),
                ),
                self.assertRaises(DefaultConnectionCredentialUnavailable) as context,
            ):
                configure_default_connection_credential_from_local_http(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    authority_scope=f"app_home:{app_home}",
                    idempotency_key="activation-read-unavailable-1",
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    requirement_name=REQUIREMENT_NAME,
                    secret_value=raw_secret,
                    vault=vault,
                )
            with closing(connect_database(database_path(app_home))) as connection:
                record_count = connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM command_idempotency
                    WHERE command_name = ?
                    """,
                    ("kernel.connections.default_credential.configure",),
                ).fetchone()[0]

        self.assertEqual(
            str(context.exception),
            "default connection credential service is unavailable.",
        )
        self.assertNotIn(raw_secret, str(context.exception))
        self.assertNotIn("private lifecycle detail", str(context.exception))
        self.assertEqual(record_count, 0)
        self.assertEqual(vault.write_calls, [])

    def test_post_vault_metadata_failure_stays_outcome_unknown_and_is_not_retried(
        self,
    ) -> None:
        initial_secret = "initial-post-effect-test-credential"
        rotated_secret = "rotated-post-effect-test-credential"
        replay_secret = "replay-must-not-run-test-credential"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_plugin_contract(
                app_home=app_home,
                plugin_id=OPENAI_PLUGIN_ID,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )
            vault = MemorySecretVault()
            configure_default_connection_credential_from_local_http(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="default-credential-initial-1",
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                requirement_name=REQUIREMENT_NAME,
                secret_value=initial_secret,
                vault=vault,
            )
            connection = list_connections(
                storage_provider=sqlite_storage_provider(app_home), home=app_home
            ).connections[0]
            raw_ref = connection.secret_refs[REQUIREMENT_NAME]
            vault.write_calls.clear()
            kwargs = {
                "home": app_home,
                "storage_provider": sqlite_storage_provider(app_home),
                "authority_scope": f"app_home:{app_home}",
                "idempotency_key": "default-credential-uncertain-1",
                "plugin_source_roots": PLUGIN_SOURCE_ROOTS,
                "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                "requirement_name": REQUIREMENT_NAME,
                "vault": vault,
            }

            with patch(
                "branespace.app.services.governance.secrets.commands._append_secret_lifecycle_event",
                side_effect=sqlite3.OperationalError("metadata write failed"),
            ):
                uncertain = configure_default_connection_credential_from_local_http(
                    **{**kwargs, "secret_value": rotated_secret}
                )
            replay = configure_default_connection_credential_from_local_http(
                **{**kwargs, "secret_value": replay_secret}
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


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_selected_core(app_home)
    return app_home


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


def write_required_settings_plugin(
    *,
    plugin_source_root: Path,
    plugin_id: str,
    connection_type_id: str,
) -> None:
    plugin_directory = plugin_source_root / "required-settings"
    plugin_directory.mkdir(parents=True)
    manifest = {
        "id": plugin_id,
        "name": "Required Settings Fixture",
        "version": "0.1.0",
        "type": "provider",
        "entrypoints": {},
        "capabilities": {"provides": [], "requires": []},
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
        "connection_types": [
            {
                "id": connection_type_id,
                "display_name": "Required Settings",
                "aliases": [],
                "settings_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"endpoint": {"type": "string"}},
                    "required": ["endpoint"],
                },
                "secret_requirements": {
                    REQUIREMENT_NAME: {
                        "kind": "api_key",
                        "required": True,
                        "display_name": "API key",
                    }
                },
                "advertised_roles": ["web.search"],
                "default_recommended": True,
            }
        ],
    }
    (plugin_directory / "plugin.json").write_text(
        json.dumps(manifest, sort_keys=True),
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
