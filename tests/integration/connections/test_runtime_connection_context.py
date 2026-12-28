from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from threading import Event, Thread

from branespace.app.services.governance.connection_context import (
    ProviderInvocationContext,
    RuntimeConnection,
    RuntimeConnectionResolutionError,
)
from branespace.app.services.governance.connection_context import (
    queries as runtime_connection_queries,
)
from branespace.app.services.governance.connections import (
    create_connection,
    set_global_default_connection,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.secrets import (
    SecretRef,
    SecretValue,
)
from branespace.kernel.ports.substrate.secrets import SecretNotFound, SecretVaultError
from tests.support.connections.fixtures import (
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_PLUGIN_ID,
    PLUGIN_SOURCE_ROOTS,
    active_openai_home,
    initialized_home,
)
from tests.support.substrate.home import sqlite_storage_provider


class RuntimeConnectionContextTests(unittest.TestCase):
    def assert_no_secret_accessor_attributes(self, value) -> None:
        for attribute_name in ("vault", "_vault", "secret_refs", "_secret_refs"):
            with self.subTest(value=type(value).__name__, attribute_name=attribute_name):
                self.assertFalse(hasattr(value, attribute_name))

    def test_invalidation_revokes_bound_model_inference(self) -> None:
        calls: list[object] = []
        with tempfile.TemporaryDirectory() as tmpdir:
            context = openai_context(
                initialized_home(tmpdir),
                bound_model_inference_invoker=lambda payload: calls.append(payload),
            )
            context.invoke_bound_model_inference({"attempt": 1})

            context._invalidate_operation_scope()

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                context.invoke_bound_model_inference({"attempt": 2})

        self.assertEqual(str(error.exception), "bound model inference unavailable")
        self.assertIsNone(error.exception.__cause__)
        self.assertEqual(calls, [{"attempt": 1}])

    def test_provider_host_callbacks_are_thread_affine(self) -> None:
        calls: list[object] = []
        failures: list[BaseException] = []
        with tempfile.TemporaryDirectory() as tmpdir:
            context = openai_context(
                initialized_home(tmpdir),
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
        with active_openai_home() as app_home:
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
            context = openai_context(
                initialized_home(tmpdir), bound_model_inference_invoker=invoke_bound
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
            context = openai_context(app_home, bound_model_inference_invoker=invoke_bound)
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
            context = openai_context(
                initialized_home(tmpdir), bound_model_inference_invoker=invoke_bound
            )

            result = context.invoke_bound_model_inference({"schema_version": 1})
            with self.assertRaises(RuntimeConnectionResolutionError):
                context.invoke_bound_model_inference({"schema_version": 1})

        self.assertEqual(result, {"schema_version": 1})

    def test_provider_context_sanitizes_connection_contract_resolution_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            context = openai_context(app_home)

            with self.assertRaises(RuntimeConnectionResolutionError) as error:
                context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)

        self.assertEqual(str(error.exception), "connection unavailable")
        self.assertIsNone(error.exception.__cause__)

    def test_runtime_connection_distinguishes_missing_secret_requirement_and_value(self) -> None:
        for requirement, expected, reads in (
            ("missing", "secret requirement missing", []),
            ("api_key", "secret value not found", ["env:OPENAI_API_KEY"]),
        ):
            with self.subTest(requirement=requirement), active_openai_home() as app_home:
                create_openai_default_connection(app_home)
                vault = RecordingReadableVault({})
                connection = openai_context(app_home, vault).require_default_connection(
                    OPENAI_CONNECTION_TYPE_ID
                )
                with self.assertRaises(RuntimeConnectionResolutionError) as error:
                    connection.require_secret(requirement)
                self.assertIn(expected, str(error.exception))
                self.assertNotIn("OPENAI_API_KEY", str(error.exception))
                self.assertIsNone(error.exception.__cause__)
                self.assertEqual(vault.read_refs, reads)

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


def openai_context(
    app_home: Path, vault: RecordingReadableVault | None = None, **options
) -> ProviderInvocationContext:
    return ProviderInvocationContext(
        storage_provider=sqlite_storage_provider(app_home),
        app_home=app_home,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        selected_provider_plugin_id=OPENAI_PLUGIN_ID,
        vault=RecordingReadableVault({}) if vault is None else vault,
        **options,
    )
