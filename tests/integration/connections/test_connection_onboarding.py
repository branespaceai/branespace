from __future__ import annotations

import json
import sqlite3
import tempfile
import traceback
import unittest
from collections.abc import Mapping, Sequence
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
    ConnectionCommandError,
    create_connection,
    delete_connection,
    get_connection,
    onboard_connection,
)
from branespace.app.services.governance.connections.lifecycle.onboarding import (
    SecretOnboardingPlan,
    _write_secret_values,
)
from branespace.app.services.governance.connections.lifecycle.secret_cleanup import (
    is_generated_connection_secret_ref_shape,
)
from branespace.app.services.governance.secrets import (
    SecretCommandError,
    SecretStoragePreconditionUnavailable,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DEFAULT_SET_EVENT_TYPE,
    CONNECTION_DELETED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.secrets import (
    SECRET_DELETED_EVENT_TYPE,
    SECRET_STORED_EVENT_TYPE,
    SecretRef,
    SecretValue,
)
from branespace.kernel.ports.substrate.secrets import (
    SecretBackendPreconditionUnavailable,
    SecretBackendUnavailable,
)
from branespace.kernel.services.secrets.service import SecretService
from tests.support.plugins.catalog import PLUGIN_SOURCE_ROOTS
from tests.support.substrate.home import sqlite_storage_provider

OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
RAW_SECRET = "onboard-secret-value"
LOCAL_HTTP_EVENT_ORIGIN = {"surface": "local_http", "authority": "trusted_local_command"}


class ConnectionOnboardingTests(unittest.TestCase):
    def test_vault_precondition_is_not_inferred_after_a_prior_secret_write(self) -> None:
        for completed, generated in ((0, True), (1, True), (1, False)):
            with self.subTest(completed=completed, generated=generated):
                vault = RecordingSecretVault()
                plans = tuple(
                    SecretOnboardingPlan(
                        requirement_name=f"key_{index}",
                        secret_ref=SecretRef.parse(f"os:test.key_{index}"),
                        secret_value=SecretValue(RAW_SECRET),
                        operation="store",
                        event_type=SECRET_STORED_EVENT_TYPE,
                        generated=generated,
                    )
                    for index in range(completed + 1)
                )
                with (
                    patch.object(
                        vault,
                        "store_secret",
                        side_effect=[
                            *([None] * completed),
                            SecretBackendPreconditionUnavailable(RAW_SECRET),
                        ],
                    ) as write,
                    self.assertRaises(SecretCommandError) as caught,
                ):
                    _write_secret_values(SecretService(vault=vault), plans)
                self.assertEqual(write.call_count, completed + 1)
                self.assertEqual(
                    isinstance(caught.exception, SecretStoragePreconditionUnavailable),
                    completed == 0,
                )
                self.assertEqual(
                    vault.revealed_calls(),
                    (("delete", "os:test.key_0", None),) if completed and generated else (),
                )
                self.assert_sanitized_exception(caught.exception, disallowed=(RAW_SECRET,))

    def test_onboard_connection_accepts_local_http_and_records_local_http_origins(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            before_sequence = last_event_sequence(app_home)
            vault = RecordingSecretVault()

            result = onboard_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI HTTP",
                settings={},
                secret_values={"api_key": RAW_SECRET},
                explicit_secret_refs={},
                set_default=True,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                vault=vault,
            )
            events = read_events_after(app_home, before_sequence)

        generated_ref = f"os:{result.connection_id}.api_key"
        self.assertEqual(result.connection_id[:5], "conn_")
        self.assertEqual(vault.revealed_calls(), (("store", generated_ref, RAW_SECRET),))
        self.assertEqual(
            [event.event_type for event in events],
            [
                SECRET_STORED_EVENT_TYPE,
                CONNECTION_CREATED_EVENT_TYPE,
                CONNECTION_DEFAULT_SET_EVENT_TYPE,
            ],
        )
        self.assertEqual(
            [event.payload["origin"] for event in events],
            [LOCAL_HTTP_EVENT_ORIGIN] * 3,
        )

    def test_delete_generated_os_secret_connection_cleans_owned_secret_after_tombstone(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            vault = RecordingSecretVault()

            onboarded = onboard_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI personal",
                settings={"organization_id": "org_123"},
                secret_values={"api_key": RAW_SECRET},
                explicit_secret_refs={},
                set_default=False,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
                actor_id="local-user",
            )
            before_delete_sequence = last_event_sequence(app_home)

            deleted = delete_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_id=onboarded.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
                actor_id="local-user",
            )
            events = read_events_after(app_home, before_delete_sequence)

        generated_ref = f"os:{onboarded.connection_id}.api_key"
        self.assertEqual(deleted.status, "deleted")
        self.assertEqual(vault.revealed_calls()[-1], ("delete", generated_ref, None))
        self.assertEqual(
            [event.event_type for event in events],
            [SECRET_DELETED_EVENT_TYPE, CONNECTION_DELETED_EVENT_TYPE],
        )
        secret_payload = events[0].payload
        self.assertEqual(secret_payload["secret_ref"], generated_ref)
        self.assertEqual(
            secret_payload["connection_binding"],
            {"connection_id": onboarded.connection_id, "requirement_name": "api_key"},
        )

        non_secret_surfaces = (
            repr(deleted),
            repr(events),
            json.dumps([plain_json(event.payload) for event in events], sort_keys=True),
        )
        for surface in non_secret_surfaces:
            self.assertNotIn(RAW_SECRET, surface)

    def test_delete_connection_with_explicit_shared_secret_ref_never_deletes_secret(
        self,
    ) -> None:
        cases = ("os:openai.personal", "env:OPENAI_API_KEY")
        for explicit_ref in cases:
            with self.subTest(explicit_ref=explicit_ref), tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(Path(tmpdir))
                activate_openai_plugin(app_home)
                vault = RecordingSecretVault(existing_refs=(explicit_ref,))

                onboarded = onboard_connection(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    display_name="OpenAI shared",
                    settings={},
                    secret_values={},
                    explicit_secret_refs={"api_key": explicit_ref},
                    set_default=False,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=vault,
                )
                before_delete_sequence = last_event_sequence(app_home)

                deleted = delete_connection(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    connection_id=onboarded.connection_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=vault,
                )
                events = read_events_after(app_home, before_delete_sequence)

                self.assertEqual(deleted.status, "deleted")
                self.assertEqual(vault.revealed_calls(), ())
                self.assertEqual(
                    [event.event_type for event in events],
                    [CONNECTION_DELETED_EVENT_TYPE],
                )

    def test_delete_connection_with_explicit_generated_shaped_ref_without_provenance_keeps_secret(
        self,
    ) -> None:
        connection_id = "conn_0123456789abcdef0123456789abcdef"
        explicit_ref = f"os:{connection_id}.api_key"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            vault = RecordingSecretVault(existing_refs=(explicit_ref,))

            with patch(
                "branespace.app.services.governance.connections.lifecycle.commands.new_connection_id",
                return_value=connection_id,
            ):
                created = create_connection(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    display_name="OpenAI explicit",
                    settings={},
                    secret_refs={"api_key": explicit_ref},
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            before_delete_sequence = last_event_sequence(app_home)

            deleted = delete_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_id=created.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
            )
            events = read_events_after(app_home, before_delete_sequence)

        self.assertEqual(deleted.status, "deleted")
        self.assertEqual(vault.revealed_calls(), ())
        self.assertEqual(
            [event.event_type for event in events],
            [CONNECTION_DELETED_EVENT_TYPE],
        )

    def test_repeated_delete_retries_owned_secret_cleanup_without_secret_event_duplication(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            vault = RecordingSecretVault()

            onboarded = onboard_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI personal",
                settings={},
                secret_values={"api_key": RAW_SECRET},
                explicit_secret_refs={},
                set_default=False,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
            )
            first = delete_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_id=onboarded.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
            )
            before_second_delete_sequence = last_event_sequence(app_home)

            second = delete_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_id=onboarded.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
            )
            events = read_events_after(app_home, before_second_delete_sequence)

        generated_ref = f"os:{onboarded.connection_id}.api_key"
        self.assertFalse(first.already_deleted)
        self.assertTrue(second.already_deleted)
        self.assertEqual(
            [call for call in vault.revealed_calls() if call == ("delete", generated_ref, None)],
            [("delete", generated_ref, None), ("delete", generated_ref, None)],
        )
        self.assertEqual(events, ())

    def test_generated_secret_delete_failure_is_sanitized_after_durable_delete_metadata(
        self,
    ) -> None:
        raw_failure_detail = "vault failed for /private/keychain/sk-leaked"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            onboard_vault = RecordingSecretVault()

            onboarded = onboard_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI personal",
                settings={},
                secret_values={"api_key": RAW_SECRET},
                explicit_secret_refs={},
                set_default=False,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=onboard_vault,
            )
            before_delete_sequence = last_event_sequence(app_home)
            failing_vault = FailingDeleteSecretVault(raw_failure_detail)

            with self.assertRaises(ConnectionCommandError) as context:
                delete_connection(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    connection_id=onboarded.connection_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=failing_vault,
                )

            inspected = get_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_id=onboarded.connection_id,
            )
            events = read_events_after(app_home, before_delete_sequence)

        self.assertEqual(inspected.connection.status, "deleted")
        self.assertEqual(
            tuple(event.event_type for event in events),
            (SECRET_DELETED_EVENT_TYPE, CONNECTION_DELETED_EVENT_TYPE),
        )
        self.assert_sanitized_exception(
            context.exception,
            disallowed=(raw_failure_detail, RAW_SECRET, f"os:{onboarded.connection_id}.api_key"),
        )

    def test_generated_secret_delete_retries_vault_cleanup_for_deleted_connection(
        self,
    ) -> None:
        raw_failure_detail = "vault failed for /private/keychain/sk-leaked"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            onboard_vault = RecordingSecretVault()

            onboarded = onboard_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI personal",
                settings={},
                secret_values={"api_key": RAW_SECRET},
                explicit_secret_refs={},
                set_default=False,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=onboard_vault,
            )
            with self.assertRaises(ConnectionCommandError):
                delete_connection(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    connection_id=onboarded.connection_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=FailingDeleteSecretVault(raw_failure_detail),
                )
            retry_vault = RecordingSecretVault()

            result = delete_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_id=onboarded.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=retry_vault,
            )

        generated_ref = f"os:{onboarded.connection_id}.api_key"
        self.assertTrue(result.already_deleted)
        self.assertIn(("delete", generated_ref, None), retry_vault.revealed_calls())

    def test_generated_secret_delete_metadata_failure_is_sanitized_before_vault_delete(
        self,
    ) -> None:
        raw_failure_detail = "delete metadata failed for sk-delete-metadata"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            vault = RecordingSecretVault()

            onboarded = onboard_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI personal",
                settings={},
                secret_values={"api_key": RAW_SECRET},
                explicit_secret_refs={},
                set_default=False,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
            )
            before_delete_sequence = last_event_sequence(app_home)

            original_append = SQLiteEventStore.append

            def fail_delete_metadata(store, **kwargs):
                if kwargs["event_type"] == SECRET_DELETED_EVENT_TYPE:
                    raise sqlite3.OperationalError(raw_failure_detail)
                return original_append(store, **kwargs)

            with (
                patch.object(SQLiteEventStore, "append", fail_delete_metadata),
                self.assertRaises(ConnectionCommandError) as context,
            ):
                delete_connection(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    connection_id=onboarded.connection_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=vault,
                )

            inspected = get_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_id=onboarded.connection_id,
            )
            events = read_events_after(app_home, before_delete_sequence)

        generated_ref = f"os:{onboarded.connection_id}.api_key"
        self.assertNotIn(("delete", generated_ref, None), vault.revealed_calls())
        self.assertEqual(inspected.connection.status, "active")
        self.assertEqual(events, ())
        self.assert_sanitized_exception(
            context.exception,
            disallowed=(raw_failure_detail, RAW_SECRET, generated_ref),
        )

    def test_generated_connection_secret_ref_shape_only_matches_bound_os_refs(
        self,
    ) -> None:
        connection_id = "conn_0123456789abcdef0123456789abcdef"
        cases = (
            (f"os:{connection_id}.api_key", True),
            (f"os:{connection_id}.api.key", True),
            ("os:openai.personal", False),
            ("env:OPENAI_API_KEY", False),
            ("dotenv:OPENAI_API_KEY", False),
            (f"os:{connection_id}", False),
            (f"os:{connection_id}.", False),
            (f"os:{connection_id}.API_KEY", False),
            (f"os:{connection_id}.api-key", False),
            (f"os:{connection_id}x.api_key", False),
            (f"os:x{connection_id}.api_key", False),
            (f"os:{connection_id}.api_key.extra$", False),
            ("os:not-a-connection.api_key", False),
            ("not-a-ref", False),
        )
        for secret_ref, expected in cases:
            with self.subTest(secret_ref=secret_ref):
                self.assertEqual(
                    is_generated_connection_secret_ref_shape(
                        connection_id=connection_id,
                        secret_ref=secret_ref,
                    ),
                    expected,
                )

    def test_generated_os_secret_onboarding_stores_secret_events_connection_and_default(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            before_sequence = last_event_sequence(app_home)
            vault = RecordingSecretVault()

            result = onboard_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI personal",
                settings={"organization_id": "org_123"},
                secret_values={"api_key": RAW_SECRET},
                explicit_secret_refs={},
                set_default=True,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
                actor_id="local-user",
            )
            events = read_events_after(app_home, before_sequence)

        generated_ref = f"os:{result.connection_id}.api_key"
        self.assertEqual(vault.revealed_calls(), (("store", generated_ref, RAW_SECRET),))
        self.assertEqual(result.event_type, CONNECTION_CREATED_EVENT_TYPE)
        self.assertEqual(result.secret_event_types, (SECRET_STORED_EVENT_TYPE,))
        self.assertTrue(result.default_set)
        self.assertEqual(result.secret_refs, {"api_key": generated_ref})
        self.assertEqual(result.settings, {"organization_id": "org_123"})

        self.assertEqual(
            [event.event_type for event in events],
            [
                SECRET_STORED_EVENT_TYPE,
                CONNECTION_CREATED_EVENT_TYPE,
                CONNECTION_DEFAULT_SET_EVENT_TYPE,
            ],
        )
        secret_payload = events[0].payload
        self.assertEqual(secret_payload["secret_ref"], generated_ref)
        self.assertEqual(
            secret_payload["connection_binding"],
            {"connection_id": result.connection_id, "requirement_name": "api_key"},
        )

        non_secret_surfaces = (
            repr(result),
            repr(events),
            json.dumps([plain_json(event.payload) for event in events], sort_keys=True),
        )
        for surface in non_secret_surfaces:
            self.assertNotIn(RAW_SECRET, surface)

    def test_explicit_existing_env_ref_without_value_creates_connection_without_secret_event(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            before_sequence = last_event_sequence(app_home)
            vault = RecordingSecretVault(existing_refs=("env:OPENAI_API_KEY",))

            result = onboard_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI env",
                settings={},
                secret_values={},
                explicit_secret_refs={"api_key": "env:OPENAI_API_KEY"},
                set_default=False,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
            )
            events = read_events_after(app_home, before_sequence)

        self.assertEqual(vault.revealed_calls(), ())
        self.assertEqual(result.secret_event_types, ())
        self.assertFalse(result.default_set)
        self.assertEqual(result.secret_refs, {"api_key": "env:OPENAI_API_KEY"})
        self.assertEqual([event.event_type for event in events], [CONNECTION_CREATED_EVENT_TYPE])

    def test_explicit_read_only_ref_with_value_rejects_before_mutation(self) -> None:
        cases = ("env:OPENAI_API_KEY", "dotenv:OPENAI_API_KEY")
        for explicit_ref in cases:
            with self.subTest(explicit_ref=explicit_ref), tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(Path(tmpdir))
                activate_openai_plugin(app_home)
                before_sequence = last_event_sequence(app_home)
                vault = RecordingSecretVault(existing_refs=(explicit_ref,))

                with self.assertRaises(SecretCommandError) as context:
                    onboard_connection(
                        storage_provider=sqlite_storage_provider(app_home),
                        home=app_home,
                        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                        display_name="OpenAI read-only",
                        settings={},
                        secret_values={"api_key": RAW_SECRET},
                        explicit_secret_refs={"api_key": explicit_ref},
                        set_default=False,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=vault,
                    )

                self.assertEqual(vault.calls, [])
                self.assertEqual(read_events_after(app_home, before_sequence), ())
                self.assert_sanitized_exception(context.exception, disallowed=(RAW_SECRET,))

    def test_missing_required_secret_and_unknown_requirement_reject_before_mutation(
        self,
    ) -> None:
        cases = (
            "missing_required",
            "unknown_value_requirement",
            "unknown_explicit_ref_requirement",
        )
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(Path(tmpdir))
                activate_openai_plugin(app_home)
                before_sequence = last_event_sequence(app_home)
                vault = RecordingSecretVault()
                secret_values = {}
                explicit_secret_refs = {}
                expected_message = "missing required secret"
                if case == "unknown_value_requirement":
                    secret_values = {"api_key": RAW_SECRET, "extra": "extra-secret"}
                    expected_message = "unknown secret requirement"
                elif case == "unknown_explicit_ref_requirement":
                    explicit_secret_refs = {
                        "api_key": "os:openai.personal",
                        "extra": "os:extra",
                    }
                    expected_message = "unknown secret requirement"

                with self.assertRaisesRegex(ConnectionCommandError, expected_message):
                    onboard_connection(
                        storage_provider=sqlite_storage_provider(app_home),
                        home=app_home,
                        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                        display_name="OpenAI invalid",
                        settings={},
                        secret_values=secret_values,
                        explicit_secret_refs=explicit_secret_refs,
                        set_default=False,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=vault,
                    )

                self.assertEqual(vault.calls, [])
                self.assertEqual(read_events_after(app_home, before_sequence), ())

    def test_raw_shaped_explicit_secret_ref_rejects_before_vault_access(
        self,
    ) -> None:
        raw_ref = "os:sk-live-not-for-output"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            before_sequence = last_event_sequence(app_home)
            vault = RecordingSecretVault()

            with self.assertRaises(ConnectionCommandError) as context:
                onboard_connection(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    display_name="OpenAI invalid",
                    settings={},
                    secret_values={},
                    explicit_secret_refs={"api_key": raw_ref},
                    set_default=False,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=vault,
                )

            self.assertEqual(vault.calls, [])
            self.assertEqual(read_events_after(app_home, before_sequence), ())

        self.assert_sanitized_exception(context.exception, disallowed=(raw_ref,))

    def test_event_failure_after_generated_vault_write_cleans_generated_ref_safely(
        self,
    ) -> None:
        raw_value = "event-failure-onboard-secret"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            before_sequence = last_event_sequence(app_home)
            vault = RecordingSecretVault()

            with (
                patch(
                    "branespace.data_layer.sqlite.substrate.events.store.SQLiteEventStore.append",
                    side_effect=sqlite3.OperationalError(f"append failed with {raw_value}"),
                ),
                self.assertRaises(SecretCommandError) as context,
            ):
                onboard_connection(
                    storage_provider=sqlite_storage_provider(app_home),
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    display_name="OpenAI failure",
                    settings={},
                    secret_values={"api_key": raw_value},
                    explicit_secret_refs={},
                    set_default=True,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=vault,
                )

            self.assertEqual(read_events_after(app_home, before_sequence), ())

        stored_call, cleanup_call = vault.revealed_calls()
        self.assertEqual(stored_call[0], "store")
        self.assertEqual(stored_call[2], raw_value)
        self.assertEqual(cleanup_call, ("delete", stored_call[1], None))
        self.assert_sanitized_exception(context.exception, disallowed=(raw_value,))

    def test_origin_denial_happens_before_home_creation_and_vault_writes(self) -> None:
        cases = (None, "plugin.runtime")
        for command_origin in cases:
            with (
                self.subTest(command_origin=command_origin),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                app_home = Path(tmpdir) / ".branespace"
                vault = RecordingSecretVault()

                with self.assertRaises(SecretCommandError) as context:
                    onboard_connection(
                        storage_provider=sqlite_storage_provider(app_home),
                        home=app_home,
                        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                        display_name="OpenAI denied",
                        settings={},
                        secret_values={"api_key": RAW_SECRET},
                        explicit_secret_refs={},
                        set_default=False,
                        command_origin=command_origin,
                        vault=vault,
                    )

                self.assertFalse(app_home.exists())
                self.assertEqual(vault.calls, [])
                self.assert_sanitized_exception(
                    context.exception,
                    disallowed=(RAW_SECRET, command_origin or ""),
                )

    def assert_sanitized_exception(
        self,
        error: Exception,
        *,
        disallowed: Sequence[str],
    ) -> None:
        self.assertIsNone(error.__cause__)
        formatted = "".join(traceback.format_exception(type(error), error, error.__traceback__))
        surface = "\n".join((str(error), repr(error), formatted))
        for value in disallowed:
            if value:
                self.assertNotIn(value, surface)


class RecordingSecretVault:
    def __init__(self, *, existing_refs: Sequence[str] = ()) -> None:
        self.existing_refs = {SecretRef.parse(secret_ref) for secret_ref in existing_refs}
        self.calls: list[tuple[str, SecretRef, SecretValue | None]] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return secret_ref in self.existing_refs or any(
            call_secret_ref == secret_ref for _, call_secret_ref, _ in self.calls
        )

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


class FailingDeleteSecretVault:
    def __init__(self, raw_failure_detail: str) -> None:
        self.raw_failure_detail = raw_failure_detail

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return True

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raise AssertionError("store_secret should not be called")

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raise AssertionError("update_secret should not be called")

    def delete_secret(self, secret_ref: SecretRef) -> None:
        raise SecretBackendUnavailable(self.raw_failure_detail)


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_selected_core(app_home)
    return app_home


def activate_openai_plugin(app_home: Path) -> None:
    install_plugin(
        home=app_home,
        plugin_id=OPENAI_PLUGIN_ID,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=OPENAI_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=OPENAI_PLUGIN_ID,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def last_event_sequence(app_home: Path) -> int:
    events = read_events(app_home)
    if not events:
        return 0
    return events[-1].sequence


def read_events_after(app_home: Path, sequence: int):
    return tuple(event for event in read_events(app_home) if event.sequence > sequence)


def read_events(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).list_events()


def plain_json(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): plain_json(nested_value) for key, nested_value in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return [plain_json(nested_value) for nested_value in value]
    return value


if __name__ == "__main__":
    unittest.main()
