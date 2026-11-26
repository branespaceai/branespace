from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Thread
from types import MappingProxyType
from unittest.mock import patch

from branespace.app.services.governance.connection_context import (
    ModelProviderOptionsContext,
    ProviderAccountCatalogContext,
    ProviderInvocationContext,
    RuntimeConnection,
    RuntimeConnectionResolutionError,
)
from branespace.app.services.governance.connection_context import (
    queries as runtime_connection_queries,
)
from branespace.app.services.governance.connections import (
    ConnectionQueryError,
    create_connection,
    delete_connection,
    disable_connection,
    set_global_default_connection,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.connections import (
    ConnectionRecord,
    connection_binding_digest,
)
from branespace.kernel.domain.substrate.secrets import (
    SecretRef,
    SecretValue,
)
from branespace.kernel.ports.substrate.secrets import SecretNotFound, SecretVaultError
from tests.support.connections.fixtures import (
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_PLUGIN_ID,
    PLUGIN_SOURCE_ROOTS,
    activate_openai_plugin,
    initialized_home,
)
from tests.support.substrate.home import sqlite_storage_provider


class RuntimeConnectionContextTests(unittest.TestCase):
    def test_selected_provider_is_captured_by_scoped_callbacks_without_local_home(self):
        class FalseyProvider(SQLiteConversationStorageProvider):
            def __bool__(self):
                return False

        with tempfile.TemporaryDirectory() as directory:
            selected_home = initialized_home(directory)
            activate_openai_plugin(selected_home)
            created = create_openai_default_connection(selected_home)
            local_home = Path(directory) / "missing-local-home"
            provider = FalseyProvider(database_path(selected_home))
            vault = RecordingReadableVault({"env:OPENAI_API_KEY": "synthetic-secret"})
            common = dict(
                app_home=local_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                storage_provider=provider,
            )
            context = ProviderInvocationContext(**common, vault=vault)
            with patch.object(FalseyProvider, "session", wraps=provider.session) as reads:
                connection = context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
            reads.assert_called_once_with(readonly=True)
            self.assertEqual(connection.connection_id, created.connection_id)
            self.assertEqual(connection.require_secret("api_key").reveal(), "synthetic-secret")
            self.assertEqual(vault.read_refs, ["env:OPENAI_API_KEY"])
            self.assertFalse(hasattr(context, "storage_provider"))
            self.assertFalse(hasattr(context, "_storage_provider"))
            context._invalidate_operation_scope()
            with self.assertRaises(RuntimeConnectionResolutionError):
                context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
            with self.assertRaises(RuntimeConnectionResolutionError):
                connection.require_secret("api_key")
            options = ModelProviderOptionsContext(
                **common, bound_connection_type_id=OPENAI_CONNECTION_TYPE_ID
            )
            self.assertEqual(dict(options.require_bound_connection_settings()), {})
            options._invalidate_operation_scope()
            self.assertFalse(local_home.exists())

    def test_captured_record_validator_accepts_real_default_query_dto_for_both_contexts(self):
        with tempfile.TemporaryDirectory() as directory:
            home = initialized_home(directory)
            activate_openai_plugin(home)
            created = create_openai_default_connection(home)
            with closing(connect_readonly_database(database_path(home))) as database:
                expected = SQLiteConnectionStore(database).get(created.connection_id)
            self.assertIs(type(expected), ConnectionRecord)
            checks = []

            def exact_record(record):
                self.assertIs(type(record), ConnectionRecord)
                self.assertEqual(record, expected)
                self.assertEqual(
                    connection_binding_digest(record), connection_binding_digest(expected)
                )
                checks.append(record)

            for catalog in (False, True):
                with self.subTest(account_catalog=catalog):
                    vault = RecordingReadableVault({"env:OPENAI_API_KEY": "synthetic-secret"})
                    values = dict(
                        storage_provider=sqlite_storage_provider(home),
                        app_home=home,
                        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                        selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                        vault=vault,
                        connection_record_validator=exact_record,
                    )
                    context = (
                        ProviderAccountCatalogContext(
                            **values,
                            selected_provider_id=OPENAI_PLUGIN_ID + ".fixture",
                            bound_connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                        )
                        if catalog
                        else ProviderInvocationContext(**values)
                    )
                    self.addCleanup(context._invalidate_operation_scope)
                    connection = (
                        context.require_bound_connection()
                        if catalog
                        else context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
                    )
                    self.assertEqual(
                        connection.require_secret("api_key").reveal(), "synthetic-secret"
                    )
                    self.assertEqual(vault.read_refs, ["env:OPENAI_API_KEY"])
                    context._invalidate_operation_scope()
            # Credential release may revalidate more than once; every check
            # must still use the same captured record.
            self.assertGreaterEqual(len(checks), 4)
            self.assertTrue(all(record == expected for record in checks))

    def assert_no_secret_accessor_attributes(self, value) -> None:
        for attribute_name in ("vault", "_vault", "secret_refs", "_secret_refs"):
            with self.subTest(value=type(value).__name__, attribute_name=attribute_name):
                self.assertFalse(hasattr(value, attribute_name))

    def test_provider_context_defaults_to_no_operation_binding_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            context = ProviderInvocationContext(
                storage_provider=sqlite_storage_provider(app_home),
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=RecordingReadableVault({}),
            )

        self.assertIsNone(context.operation_binding_context)

    def test_provider_context_rejects_bound_model_inference_when_unavailable(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            context = ProviderInvocationContext(
                storage_provider=sqlite_storage_provider(app_home),
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=RecordingReadableVault({}),
            )

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                context.invoke_bound_model_inference({"schema_version": 1})

        self.assertEqual(str(error.exception), "bound model inference unavailable")
        self.assertIsNone(error.exception.__cause__)

    def test_provider_context_invokes_bound_model_inference_callback(
        self,
    ) -> None:
        calls: list[dict[str, object]] = []
        payload = {"schema_version": 1, "input": []}

        def invoke_bound(payload_value: object) -> dict[str, object]:
            self.assertIsInstance(payload_value, dict)
            calls.append(payload_value)
            return {"state": "recorded"}

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            context = ProviderInvocationContext(
                storage_provider=sqlite_storage_provider(app_home),
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=RecordingReadableVault({}),
                bound_model_inference_invoker=invoke_bound,
            )

            result = context.invoke_bound_model_inference(payload)

            with self.assertRaises(TypeError):
                context.invoke_bound_model_inference(
                    payload,
                    provider_id="ai.branespace.fixture.other",
                )

        self.assertEqual(result, {"state": "recorded"})
        self.assertEqual(calls, [payload])

    def test_shared_operation_scope_allows_host_callbacks_on_owner_thread(self) -> None:
        bound_calls: list[object] = []
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            create_openai_default_connection(app_home)
            vault = RecordingReadableVault({"env:OPENAI_API_KEY": "runtime-secret"})
            context = ProviderInvocationContext(
                storage_provider=sqlite_storage_provider(app_home),
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=vault,
                bound_model_inference_invoker=lambda payload: (
                    bound_calls.append(payload) or {"state": "recorded"}
                ),
            )

            connection = context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
            secret = connection.require_secret("api_key")
            result = context.invoke_bound_model_inference({"schema_version": 1})

        self.assertEqual(secret.reveal(), "runtime-secret")
        self.assertEqual(result, {"state": "recorded"})
        self.assertEqual(bound_calls, [{"schema_version": 1}])
        self.assertEqual(vault.read_refs, ["env:OPENAI_API_KEY"])

    def test_operation_authority_guard_fences_every_retained_host_callback(self) -> None:
        authorized = [True]
        bound_calls: list[object] = []
        activity_calls: list[object] = []
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            create_openai_default_connection(app_home)
            vault = RecordingReadableVault({"env:OPENAI_API_KEY": "runtime-secret"})
            context = ProviderInvocationContext(
                storage_provider=sqlite_storage_provider(app_home),
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=vault,
                bound_model_inference_invoker=lambda payload: bound_calls.append(payload),
                activity_sink=lambda kind, payload: activity_calls.append((kind, payload)),
                operation_authority_guard=lambda: authorized[0],
            )
            connection = context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
            authorized[0] = False

            for effect in (
                lambda: context.require_default_connection(OPENAI_CONNECTION_TYPE_ID),
                lambda: connection.require_secret("api_key"),
                lambda: context.invoke_bound_model_inference({"attempt": 1}),
                lambda: context.emit_activity("progress", {"value": 1}),
            ):
                with (
                    self.subTest(effect=effect),
                    self.assertRaises(RuntimeConnectionResolutionError),
                ):
                    effect()

        self.assertEqual(vault.read_refs, [])
        self.assertEqual(bound_calls, [])
        self.assertEqual(activity_calls, [])

    def test_operation_authority_guard_exceptions_and_non_booleans_fail_closed(self) -> None:
        def raises() -> bool:
            raise RuntimeError("private authority detail")

        for guard in (raises, lambda: 1):
            with self.subTest(guard=guard), tempfile.TemporaryDirectory() as tmpdir:
                calls: list[object] = []
                context = ProviderInvocationContext(
                    storage_provider=sqlite_storage_provider(initialized_home(tmpdir)),
                    app_home=initialized_home(tmpdir),
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                    vault=RecordingReadableVault({}),
                    bound_model_inference_invoker=lambda payload, current=calls: current.append(
                        payload
                    ),
                    operation_authority_guard=guard,
                )

                with self.assertRaises(RuntimeConnectionResolutionError) as error:
                    context.invoke_bound_model_inference({"attempt": 1})

                self.assertEqual(str(error.exception), "bound model inference unavailable")
                self.assertIsNone(error.exception.__cause__)
                self.assertEqual(calls, [])

    def test_invalidation_revokes_retained_provider_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            create_openai_default_connection(app_home)
            context = openai_context(app_home, RecordingReadableVault({}))

            context._invalidate_operation_scope()

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)

        self.assertEqual(str(error.exception), "connection unavailable")
        self.assertIsNone(error.exception.__cause__)

    def test_invalidation_revokes_retained_runtime_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            create_openai_default_connection(app_home)
            vault = RecordingReadableVault({"env:OPENAI_API_KEY": "runtime-secret"})
            context = openai_context(app_home, vault)
            connection = context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)

            context._invalidate_operation_scope()

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                connection.require_secret("api_key")

        self.assertEqual(str(error.exception), "secret unavailable")
        self.assertIsNone(error.exception.__cause__)
        self.assertEqual(vault.read_refs, [])

    def test_invalidation_revokes_bound_model_inference(self) -> None:
        calls: list[object] = []
        with tempfile.TemporaryDirectory() as tmpdir:
            context = ProviderInvocationContext(
                storage_provider=sqlite_storage_provider(initialized_home(tmpdir)),
                app_home=initialized_home(tmpdir),
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=RecordingReadableVault({}),
                bound_model_inference_invoker=lambda payload: calls.append(payload),
            )
            context.invoke_bound_model_inference({"attempt": 1})

            context._invalidate_operation_scope()

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                context.invoke_bound_model_inference({"attempt": 2})

        self.assertEqual(str(error.exception), "bound model inference unavailable")
        self.assertIsNone(error.exception.__cause__)
        self.assertEqual(calls, [{"attempt": 1}])

    def test_legacy_bound_invoker_invalidation_revokes_entire_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            create_openai_default_connection(app_home)
            context = ProviderInvocationContext(
                storage_provider=sqlite_storage_provider(app_home),
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=RecordingReadableVault({}),
                bound_model_inference_invoker=lambda _payload: None,
            )

            context._invalidate_bound_invoker()

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)

        self.assertEqual(str(error.exception), "connection unavailable")

    def test_provider_host_callbacks_are_thread_affine(self) -> None:
        calls: list[object] = []
        failures: list[BaseException] = []
        with tempfile.TemporaryDirectory() as tmpdir:
            context = ProviderInvocationContext(
                storage_provider=sqlite_storage_provider(initialized_home(tmpdir)),
                app_home=initialized_home(tmpdir),
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=RecordingReadableVault({}),
                bound_model_inference_invoker=lambda payload: calls.append(payload),
            )

            def invoke_from_other_thread() -> None:
                for callback in (
                    lambda: context.require_default_connection(OPENAI_CONNECTION_TYPE_ID),
                    lambda: context.invoke_bound_model_inference({"schema_version": 1}),
                ):
                    try:
                        callback()
                    except BaseException as error:
                        failures.append(error)

            thread = Thread(target=invoke_from_other_thread)
            thread.start()
            thread.join(timeout=2)

        self.assertFalse(thread.is_alive())
        self.assertEqual(
            [str(error) for error in failures],
            ["connection unavailable", "bound model inference unavailable"],
        )
        self.assertTrue(
            all(isinstance(error, RuntimeConnectionResolutionError) for error in failures)
        )
        self.assertTrue(all(error.__cause__ is None for error in failures))
        self.assertEqual(calls, [])

    def test_runtime_connection_secret_resolution_is_thread_affine(self) -> None:
        failures: list[BaseException] = []
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            create_openai_default_connection(app_home)
            vault = RecordingReadableVault({"env:OPENAI_API_KEY": "runtime-secret"})
            connection = openai_context(app_home, vault).require_default_connection(
                OPENAI_CONNECTION_TYPE_ID
            )

            def resolve_from_other_thread() -> None:
                try:
                    connection.require_secret("api_key")
                except BaseException as error:
                    failures.append(error)

            thread = Thread(target=resolve_from_other_thread)
            thread.start()
            thread.join(timeout=2)

        self.assertFalse(thread.is_alive())
        self.assertEqual(len(failures), 1)
        self.assertIsInstance(failures[0], RuntimeConnectionResolutionError)
        self.assertEqual(str(failures[0]), "secret unavailable")
        self.assertIsNone(failures[0].__cause__)
        self.assertEqual(vault.read_refs, [])

    def test_bound_model_inference_callback_may_reenter_without_deadlock(self) -> None:
        context: ProviderInvocationContext

        def invoke_bound(payload: object) -> object:
            if payload == {"depth": 0}:
                return context.invoke_bound_model_inference({"depth": 1})
            return payload

        with tempfile.TemporaryDirectory() as tmpdir:
            context = ProviderInvocationContext(
                storage_provider=sqlite_storage_provider(initialized_home(tmpdir)),
                app_home=initialized_home(tmpdir),
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=RecordingReadableVault({}),
                bound_model_inference_invoker=invoke_bound,
            )

            result = context.invoke_bound_model_inference({"depth": 0})

        self.assertEqual(result, {"depth": 1})

    def test_invalidation_waits_for_callback_running_on_owner_thread(self) -> None:
        callback_started = Event()
        release_callback = Event()
        context_ready = Event()
        invalidation_started = Event()
        invalidation_finished = Event()
        context_holder: list[ProviderInvocationContext] = []
        results: list[object] = []

        def owner_thread_main(app_home: Path) -> None:
            context = ProviderInvocationContext(
                storage_provider=sqlite_storage_provider(app_home),
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=RecordingReadableVault({}),
                bound_model_inference_invoker=invoke_bound,
            )
            context_holder.append(context)
            context_ready.set()
            results.append(context.invoke_bound_model_inference({"schema_version": 1}))

        def invoke_bound(payload: object) -> object:
            callback_started.set()
            self.assertTrue(release_callback.wait(timeout=2))
            return payload

        def invalidate_from_other_thread() -> None:
            invalidation_started.set()
            context_holder[0]._invalidate_operation_scope()
            invalidation_finished.set()

        with tempfile.TemporaryDirectory() as tmpdir:
            owner_thread = Thread(target=owner_thread_main, args=(initialized_home(tmpdir),))
            owner_thread.start()
            self.assertTrue(context_ready.wait(timeout=2))
            self.assertTrue(callback_started.wait(timeout=2))

            invalidator = Thread(target=invalidate_from_other_thread)
            invalidator.start()
            self.assertTrue(invalidation_started.wait(timeout=2))
            self.assertFalse(invalidation_finished.wait(timeout=0.05))
            release_callback.set()
            owner_thread.join(timeout=2)
            invalidator.join(timeout=2)

        self.assertFalse(owner_thread.is_alive())
        self.assertFalse(invalidator.is_alive())
        self.assertTrue(invalidation_finished.is_set())
        self.assertEqual(results, [{"schema_version": 1}])

    def test_invalidation_from_owner_callback_does_not_self_deadlock(self) -> None:
        context: ProviderInvocationContext

        def invoke_bound(payload: object) -> object:
            context._invalidate_operation_scope()
            return payload

        with tempfile.TemporaryDirectory() as tmpdir:
            context = ProviderInvocationContext(
                storage_provider=sqlite_storage_provider(initialized_home(tmpdir)),
                app_home=initialized_home(tmpdir),
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=RecordingReadableVault({}),
                bound_model_inference_invoker=invoke_bound,
            )

            result = context.invoke_bound_model_inference({"schema_version": 1})
            with self.assertRaises(RuntimeConnectionResolutionError):
                context.invoke_bound_model_inference({"schema_version": 1})

        self.assertEqual(result, {"schema_version": 1})

    def test_provider_context_exposes_immutable_operation_binding_context(self) -> None:
        binding_context = ("binding-context",)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            context = ProviderInvocationContext(
                storage_provider=sqlite_storage_provider(app_home),
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=RecordingReadableVault({}),
                operation_binding_context=binding_context,
            )

        self.assertIs(context.operation_binding_context, binding_context)
        with self.assertRaises(AttributeError):
            context.operation_binding_context = None

    def test_provider_context_snapshots_mapping_proxy_backing_state(self) -> None:
        backing = {"identity": "sealed"}
        binding_context = MappingProxyType(backing)
        with tempfile.TemporaryDirectory() as tmpdir:
            context = ProviderInvocationContext(
                storage_provider=sqlite_storage_provider(initialized_home(tmpdir)),
                app_home=initialized_home(tmpdir),
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=RecordingReadableVault({}),
                operation_binding_context=binding_context,
            )

        backing["identity"] = "mutated"
        backing["added"] = "later"

        self.assertEqual(context.operation_binding_context, {"identity": "sealed"})
        self.assertIsNot(context.operation_binding_context, binding_context)

    def test_provider_context_rejects_mutable_operation_binding_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            with self.assertRaises(ValueError):
                ProviderInvocationContext(
                    storage_provider=sqlite_storage_provider(app_home),
                    app_home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                    vault=RecordingReadableVault({}),
                    operation_binding_context={"mutable": []},
                )

    def test_provider_context_rejects_scalar_subclass_binding_context(self) -> None:
        class MutableString(str):
            pass

        binding_context = MutableString("binding-context")
        binding_context.mutable_values = []
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            with self.assertRaises(ValueError):
                ProviderInvocationContext(
                    storage_provider=sqlite_storage_provider(app_home),
                    app_home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                    vault=RecordingReadableVault({}),
                    operation_binding_context=binding_context,
                )

    def test_provider_context_rejects_frozen_binding_context_with_mutable_fields(
        self,
    ) -> None:
        @dataclass(frozen=True)
        class FrozenButMutable:
            values: list[str]

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            with self.assertRaises(ValueError):
                ProviderInvocationContext(
                    storage_provider=sqlite_storage_provider(app_home),
                    app_home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                    vault=RecordingReadableVault({}),
                    operation_binding_context=FrozenButMutable(values=[]),
                )

    def test_provider_context_resolves_own_default_connection_and_secret(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            created = create_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI default",
                settings={},
                secret_refs={"api_key": "env:OPENAI_API_KEY"},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            set_global_default_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                connection_id=created.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            vault = RecordingReadableVault({"env:OPENAI_API_KEY": "runtime-secret"})
            context = ProviderInvocationContext(
                storage_provider=sqlite_storage_provider(app_home),
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=vault,
            )

            connection = context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
            secret = connection.require_secret("api_key")

        self.assert_no_secret_accessor_attributes(context)
        self.assert_no_secret_accessor_attributes(connection)
        self.assertEqual(connection.connection_id, created.connection_id)
        self.assertEqual(connection.connection_type_id, OPENAI_CONNECTION_TYPE_ID)
        self.assertEqual(connection.declaring_plugin_id, OPENAI_PLUGIN_ID)
        self.assertEqual(secret.reveal(), "runtime-secret")
        self.assertEqual(vault.read_refs, ["env:OPENAI_API_KEY"])
        self.assertNotIn("runtime-secret", str(secret))
        self.assertNotIn("runtime-secret", repr(secret))

        context_repr = repr(context)
        self.assertNotIn("OPENAI_API_KEY", context_repr)
        self.assertNotIn("env:", context_repr)
        self.assertNotIn("runtime-secret", context_repr)
        self.assertNotIn("RecordingReadableVault", context_repr)
        connection_repr = repr(connection)
        self.assertNotIn("OPENAI_API_KEY", connection_repr)
        self.assertNotIn("env:", connection_repr)
        self.assertNotIn("runtime-secret", connection_repr)
        self.assertNotIn("RecordingReadableVault", connection_repr)

    def test_provider_context_rejects_connection_type_declared_by_other_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            context = ProviderInvocationContext(
                storage_provider=sqlite_storage_provider(app_home),
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id="ai.branespace.other.provider",
                vault=RecordingReadableVault({}),
            )

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)

        message = str(error.exception)
        self.assertIn("connection type not owned by selected provider plugin", message)
        self.assertNotIn("runtime-secret", message)

    def test_provider_context_sanitizes_connection_contract_resolution_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            context = ProviderInvocationContext(
                storage_provider=sqlite_storage_provider(app_home),
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=RecordingReadableVault({}),
            )

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)

        self.assertEqual(str(error.exception), "connection unavailable")
        self.assertIsNone(error.exception.__cause__)

    def test_provider_context_sanitizes_default_resolution_query_errors(self) -> None:
        def leaky_default_resolution(**_kwargs):
            raise ConnectionQueryError(
                "sqlite leaked OPENAI_API_KEY raw-secret-value /tmp/leaky-branespace.db"
            )

        original_default_resolution = (
            runtime_connection_queries.resolve_global_default_connection_in_session
        )
        runtime_connection_queries.resolve_global_default_connection_in_session = (
            leaky_default_resolution
        )
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                activate_openai_plugin(app_home)
                context = ProviderInvocationContext(
                    storage_provider=sqlite_storage_provider(app_home),
                    app_home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                    vault=RecordingReadableVault({}),
                )

                with self.assertRaises(RuntimeConnectionResolutionError) as error:
                    context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
        finally:
            runtime_connection_queries.resolve_global_default_connection_in_session = (
                original_default_resolution
            )

        message = str(error.exception)
        error_repr = repr(error.exception)
        self.assertIn("connection unavailable", message)
        self.assertIsNone(error.exception.__cause__)
        self.assertNotIn("OPENAI_API_KEY", message)
        self.assertNotIn("raw-secret-value", message)
        self.assertNotIn("leaky-branespace", message)
        self.assertNotIn("OPENAI_API_KEY", error_repr)
        self.assertNotIn("raw-secret-value", error_repr)
        self.assertNotIn("leaky-branespace", error_repr)

    def test_provider_context_rejects_missing_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            context = ProviderInvocationContext(
                storage_provider=sqlite_storage_provider(app_home),
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=RecordingReadableVault({}),
            )

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)

        self.assertIn("default connection missing", str(error.exception))

    def test_provider_context_rejects_disabled_default_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            created = create_openai_default_connection(app_home)
            disable_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_id=created.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            context = openai_context(app_home, RecordingReadableVault({"env:OPENAI_API_KEY": "x"}))

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)

        self.assertIn("default connection unavailable", str(error.exception))

    def test_provider_context_rejects_deleted_default_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            created = create_openai_default_connection(app_home)
            delete_connection(
                storage_provider=sqlite_storage_provider(app_home),
                home=app_home,
                connection_id=created.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            context = openai_context(app_home, RecordingReadableVault({"env:OPENAI_API_KEY": "x"}))

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)

        self.assertIn("default connection unavailable", str(error.exception))

    def test_runtime_connection_rejects_missing_secret_requirement(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            create_openai_default_connection(app_home)
            connection = openai_context(
                app_home, RecordingReadableVault({})
            ).require_default_connection(OPENAI_CONNECTION_TYPE_ID)

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                connection.require_secret("missing")

        self.assertIn("secret requirement missing", str(error.exception))
        self.assertIsNone(error.exception.__cause__)

    def test_runtime_connection_rejects_missing_secret_value_without_leaking_ref(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            create_openai_default_connection(app_home)
            connection = openai_context(
                app_home, RecordingReadableVault({})
            ).require_default_connection(OPENAI_CONNECTION_TYPE_ID)

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                connection.require_secret("api_key")

        message = str(error.exception)
        self.assertIn("secret value not found", message)
        self.assertNotIn("OPENAI_API_KEY", message)
        self.assertIsNone(error.exception.__cause__)

    def test_runtime_connection_sanitizes_leaky_vault_errors(self) -> None:
        connection = runtime_connection_for_test(
            secret_refs={"api_key": "env:OPENAI_API_KEY"},
            vault=LeakyReadableVault(),
        )

        with self.assertRaises(RuntimeConnectionResolutionError) as error:
            connection.require_secret("api_key")

        message = str(error.exception)
        error_repr = repr(error.exception)
        self.assertIn("secret backend unavailable", message)
        self.assertIsNone(error.exception.__cause__)
        self.assertNotIn("OPENAI_API_KEY", message)
        self.assertNotIn("raw-secret-value", message)
        self.assertNotIn("OPENAI_API_KEY", error_repr)
        self.assertNotIn("raw-secret-value", error_repr)

    def test_runtime_connection_sanitizes_malformed_secret_refs(self) -> None:
        connection = runtime_connection_for_test(
            secret_refs={"api_key": "bad ref OPENAI_API_KEY"},
            vault=RecordingReadableVault({}),
        )

        with self.assertRaises(RuntimeConnectionResolutionError) as error:
            connection.require_secret("api_key")

        self.assertIn("secret ref unavailable", str(error.exception))
        self.assertIsNone(error.exception.__cause__)
        self.assertNotIn("OPENAI_API_KEY", str(error.exception))
        self.assertNotIn("OPENAI_API_KEY", repr(error.exception))

    def test_runtime_connection_deep_freezes_settings(self) -> None:
        nested_settings = {"nested": {"items": ["a"]}}
        connection = runtime_connection_for_test(
            settings=nested_settings,
            secret_refs={},
            vault=RecordingReadableVault({}),
        )

        nested_settings["nested"]["items"].append("mutated")

        self.assertEqual(connection.settings, {"nested": {"items": ["a"]}})
        with self.assertRaises(TypeError):
            connection.settings["nested"] = {}
        with self.assertRaises(TypeError):
            connection.settings["nested"]["items"][0] = "blocked"


class RecordingReadableVault:
    def __init__(self, values: dict[str, str]) -> None:
        self._values = dict(values)
        self.read_refs: list[str] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return str(secret_ref) in self._values

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self.read_refs.append(str(secret_ref))
        try:
            return SecretValue(self._values[str(secret_ref)])
        except KeyError:
            raise SecretNotFound("secret ref is not configured") from None

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raise AssertionError("runtime context must not write secrets")

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raise AssertionError("runtime context must not update secrets")

    def delete_secret(self, secret_ref: SecretRef) -> None:
        raise AssertionError("runtime context must not delete secrets")


class LeakyReadableVault(RecordingReadableVault):
    def __init__(self) -> None:
        super().__init__({})

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        raise SecretVaultError(f"backend leaked {secret_ref} raw-secret-value")


def runtime_connection_for_test(
    *,
    settings=None,
    secret_refs: dict[str, str],
    vault: RecordingReadableVault,
) -> RuntimeConnection:
    refs = dict(secret_refs)

    def require_secret_by_name(requirement_name: str) -> SecretValue:
        return runtime_connection_queries._resolve_secret_by_requirement_name(
            secret_refs=refs,
            vault=vault,
            requirement_name=requirement_name,
        )

    return RuntimeConnection(
        connection_id="conn_0123456789abcdef0123456789abcdef",
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        declaring_plugin_id=OPENAI_PLUGIN_ID,
        settings={} if settings is None else settings,
        _require_secret_by_name=require_secret_by_name,
    )


def create_openai_default_connection(app_home: Path):
    created = create_connection(
        storage_provider=sqlite_storage_provider(app_home),
        home=app_home,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        display_name="OpenAI default",
        settings={},
        secret_refs={"api_key": "env:OPENAI_API_KEY"},
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    set_global_default_connection(
        storage_provider=sqlite_storage_provider(app_home),
        home=app_home,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        connection_id=created.connection_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    return created


def openai_context(app_home: Path, vault: RecordingReadableVault) -> ProviderInvocationContext:
    return ProviderInvocationContext(
        storage_provider=sqlite_storage_provider(app_home),
        app_home=app_home,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        selected_provider_plugin_id=OPENAI_PLUGIN_ID,
        vault=vault,
    )
