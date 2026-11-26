from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_provider_handler_membrane,
    invoke_provider_handler,
)
from branespace.app.services.governance.connection_context import (
    ProviderAccountCatalogContext,
    ProviderInvocationContext,
    RuntimeConnectionResolutionError,
)
from branespace.app.services.governance.connection_context import queries as connection_queries
from branespace.app.services.governance.connections.lifecycle.queries import (
    connection_record_result,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.connections import (
    ConnectionRecord,
    connection_binding_digest,
)
from branespace.kernel.domain.substrate.secrets import SecretValue

CALLER_PLUGIN_ID = "ai.example.bound_connection_caller"
CAPABILITY_NAME = "example.bound_connection"
PROVIDER_ID = "ai.example.bound_connection_provider"
PROVIDER_PLUGIN_ID = "ai.example.bound_connection_plugin"
BOUND_CONNECTION_TYPE_ID = "ai.example.bound_connection_plugin.primary.v1"
OTHER_CONNECTION_TYPE_ID = "ai.example.bound_connection_plugin.other.v1"


class BoundProviderConnectionContextTests(unittest.TestCase):
    def test_default_context_remains_unrestricted(self) -> None:
        resolved = SimpleNamespace(connection_type_id=OTHER_CONNECTION_TYPE_ID)
        with tempfile.TemporaryDirectory() as tmpdir:
            context = ProviderInvocationContext(
                app_home=Path(tmpdir),
                plugin_source_roots=(),
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                vault=FailOnAccessVault(),
                bound_connection_type_id=BOUND_CONNECTION_TYPE_ID,
            )
            with patch.object(
                connection_queries,
                "_resolve_default_connection",
                return_value=resolved,
            ) as resolve:
                connection = context.require_default_connection(OTHER_CONNECTION_TYPE_ID)

        self.assertIs(connection, resolved)
        self.assertEqual(resolve.call_args.kwargs["connection_type_id"], OTHER_CONNECTION_TYPE_ID)

    def test_enforced_context_allows_only_the_exact_bound_type(self) -> None:
        resolved = SimpleNamespace(connection_type_id=BOUND_CONNECTION_TYPE_ID)
        with tempfile.TemporaryDirectory() as tmpdir:
            context = ProviderInvocationContext(
                app_home=Path(tmpdir),
                plugin_source_roots=(),
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                vault=FailOnAccessVault(),
                enforce_bound_connection_type=True,
                bound_connection_type_id=BOUND_CONNECTION_TYPE_ID,
            )
            with patch.object(
                connection_queries,
                "_resolve_default_connection",
                return_value=resolved,
            ) as resolve:
                connection = context.require_default_connection(BOUND_CONNECTION_TYPE_ID)

        self.assertIs(connection, resolved)
        resolve.assert_called_once()

    def test_enforced_context_denies_a_different_type_before_resolution(self) -> None:
        vault = FailOnAccessVault()
        with tempfile.TemporaryDirectory() as tmpdir:
            context = ProviderInvocationContext(
                app_home=Path(tmpdir),
                plugin_source_roots=(),
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                vault=vault,
                enforce_bound_connection_type=True,
                bound_connection_type_id=BOUND_CONNECTION_TYPE_ID,
            )
            with (
                patch.object(connection_queries, "_resolve_default_connection") as resolve,
                self.assertRaises(RuntimeConnectionResolutionError) as error,
            ):
                context.require_default_connection(OTHER_CONNECTION_TYPE_ID)

        self.assertEqual(str(error.exception), "connection unavailable")
        self.assertIsNone(error.exception.__cause__)
        resolve.assert_not_called()
        self.assertEqual(vault.accesses, [])

    def test_enforced_none_binding_denies_all_connection_access(self) -> None:
        vault = FailOnAccessVault()
        with tempfile.TemporaryDirectory() as tmpdir:
            context = ProviderInvocationContext(
                app_home=Path(tmpdir),
                plugin_source_roots=(),
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                vault=vault,
                enforce_bound_connection_type=True,
                bound_connection_type_id=None,
            )
            with (
                patch.object(connection_queries, "_resolve_default_connection") as resolve,
                self.assertRaises(RuntimeConnectionResolutionError) as error,
            ):
                context.require_default_connection(BOUND_CONNECTION_TYPE_ID)

        self.assertEqual(str(error.exception), "connection unavailable")
        self.assertIsNone(error.exception.__cause__)
        resolve.assert_not_called()
        self.assertEqual(vault.accesses, [])

    def test_provider_handler_host_propagates_exact_connection_constraint(self) -> None:
        vault = FailOnAccessVault()

        def handle(_request, context):
            context.require_default_connection(OTHER_CONNECTION_TYPE_ID)
            return {"state": "must-not-succeed"}

        with tempfile.TemporaryDirectory() as tmpdir:
            preparation, request = invocation_inputs(Path(tmpdir))
            with patch.object(connection_queries, "_resolve_default_connection") as resolve:
                result = invoke_provider_handler(
                    preparation=preparation,
                    request_envelope=request,
                    handler_ref=ProviderHandlerReference(
                        provider_id=PROVIDER_ID,
                        provider_plugin_id=PROVIDER_PLUGIN_ID,
                        capability_name=CAPABILITY_NAME,
                        handler=handle,
                    ),
                    plugin_source_roots=(),
                    vault=vault,
                    enforce_bound_connection_type=True,
                    bound_connection_type_id=BOUND_CONNECTION_TYPE_ID,
                )

        self.assertEqual(result.invocation_state, "provider_failed")
        self.assertEqual(result.invocation_reason, "provider handler raised an exception.")
        self.assertEqual(result.provider_error_type, "ProviderError")
        self.assertNotIn(OTHER_CONNECTION_TYPE_ID, result.invocation_reason)
        resolve.assert_not_called()
        self.assertEqual(vault.accesses, [])

    def test_provider_handler_host_allows_the_exact_bound_connection_type(self) -> None:
        resolved = SimpleNamespace(connection_type_id=BOUND_CONNECTION_TYPE_ID)

        def handle(_request, context):
            connection = context.require_default_connection(BOUND_CONNECTION_TYPE_ID)
            return {"connection_type_id": connection.connection_type_id}

        with tempfile.TemporaryDirectory() as tmpdir:
            preparation, request = invocation_inputs(Path(tmpdir))
            with patch.object(
                connection_queries,
                "_resolve_default_connection",
                return_value=resolved,
            ) as resolve:
                result = invoke_provider_handler(
                    preparation=preparation,
                    request_envelope=request,
                    handler_ref=ProviderHandlerReference(
                        provider_id=PROVIDER_ID,
                        provider_plugin_id=PROVIDER_PLUGIN_ID,
                        capability_name=CAPABILITY_NAME,
                        handler=handle,
                    ),
                    plugin_source_roots=(),
                    vault=FailOnAccessVault(),
                    enforce_bound_connection_type=True,
                    bound_connection_type_id=BOUND_CONNECTION_TYPE_ID,
                )

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(
            result.response_envelope.data,
            {"connection_type_id": BOUND_CONNECTION_TYPE_ID},
        )
        resolve.assert_called_once()


class CapturedConnectionValidationTests(unittest.TestCase):
    def test_native_custody_preserves_one_owned_guard_and_post_vault_revocation(self):
        from branespace.plugin_api.model_context import (
            ModelContextFacts,
            prepared_native_model_request,
        )

        self.resolve(self.record())
        allowed, calls, released = [True], [], []

        def guard():
            calls.append(allowed[0])
            return allowed[0]

        def read_secret(_):
            allowed[0] = False
            return SecretValue("synthetic-secret")

        def handle(request, context):
            context.consume_prepared_model_request(request.payload)
            connection = context.require_default_connection(BOUND_CONNECTION_TYPE_ID)
            released.append(connection.require_secret("api_key"))
            return {}

        with tempfile.TemporaryDirectory() as directory:
            preparation, request = invocation_inputs(Path(directory))
            preparation.capability_name = "model.infer"
            request = replace(
                request, capability_name="model.infer", selected_capability_name="model.infer"
            )
            native = prepared_native_model_request(
                core_request=request.payload,
                native_request=request.payload,
                facts=ModelContextFacts("fixture", context_window_tokens=1000),
                input_tokens=10,
                kind="estimated",
                method="fixture",
            )
            result = _invoke_provider_handler_membrane(
                preparation=preparation,
                request_envelope=request,
                handler_ref=ProviderHandlerReference(
                    provider_id=PROVIDER_ID,
                    provider_plugin_id=PROVIDER_PLUGIN_ID,
                    capability_name="model.infer",
                    handler=handle,
                ),
                plugin_source_roots=(),
                vault=SimpleNamespace(read_secret=read_secret),
                operation_authority_guard=guard,
                connection_record_validator=connection_queries._ConnectionValidationAuthority(
                    guard,
                    lambda _: None,
                ),
                native_model_request=native,
                provider_exception_is_outcome_unknown=True,
            )
        self.assertEqual(calls, [True, True, True, False])
        self.assertEqual(released, [])
        self.assertEqual(result.invocation_state, "outcome_unknown")

    def test_owned_connection_guard_is_fresh_once_per_release_and_preserves_other_guard(self):
        approved = self.record()
        self.resolve(approved)
        for same_guard in (True, False):
            with self.subTest(same_guard=same_guard):
                checks, outer_checks = [], []

                def guard(checks=checks):
                    checks.append(True)
                    return True

                def outer(outer_checks=outer_checks):
                    outer_checks.append(True)
                    return True

                validator = connection_queries._ConnectionValidationAuthority(guard, lambda _: None)
                vault = SimpleNamespace(read_secret=lambda _: SecretValue("synthetic-secret"))
                context = self.context(validator, vault, guard if same_guard else outer)
                self.addCleanup(context._invalidate_operation_scope)
                connection = context.require_default_connection(BOUND_CONNECTION_TYPE_ID)
                self.assertEqual(connection.require_secret("api_key").reveal(), "synthetic-secret")
                self.assertEqual(len(checks), 3)  # connection, before vault, after vault
                self.assertEqual(len(outer_checks), 0 if same_guard else 2)

    def test_owned_guard_denies_revocation_during_vault_read(self):
        approved = self.record()
        self.resolve(approved)
        allowed, reads = [True], []

        def guard():
            return allowed[0]

        def read(reference):
            reads.append(reference)
            allowed[0] = False
            return SecretValue("synthetic-secret")

        validator = connection_queries._ConnectionValidationAuthority(guard, lambda _: None)
        context = self.context(validator, SimpleNamespace(read_secret=read), guard)
        self.addCleanup(context._invalidate_operation_scope)
        connection = context.require_default_connection(BOUND_CONNECTION_TYPE_ID)
        with self.assertRaisesRegex(RuntimeConnectionResolutionError, "^connection unavailable$"):
            connection.require_secret("api_key")
        self.assertEqual(len(reads), 1)

    def record(self):
        return ConnectionRecord(
            connection_id="conn_" + "a" * 32,
            display_name="Synthetic connection",
            connection_type_id=BOUND_CONNECTION_TYPE_ID,
            declaring_plugin_id=PROVIDER_PLUGIN_ID,
            connection_type_digest="sha256:" + "1" * 64,
            status="active",
            settings={},
            secret_refs={"api_key": "env:SYNTHETIC_A"},
            created_at="2026-09-29T00:00:00Z",
            updated_at="2026-09-29T00:00:00Z",
        )

    def resolve(self, record):
        self.enterContext(
            patch.object(connection_queries, "connection_storage", return_value=MagicMock())
        )
        self.enterContext(
            patch.object(
                connection_queries,
                "resolve_activated_connection_type_in_session",
                return_value=SimpleNamespace(plugin_id=PROVIDER_PLUGIN_ID),
            )
        )
        return self.enterContext(
            patch.object(
                connection_queries,
                "resolve_global_default_connection_in_session",
                return_value=SimpleNamespace(
                    available=True, connection=connection_record_result(record)
                ),
            )
        )

    def context(self, validator, vault, guard=lambda: True):
        return ProviderInvocationContext(
            storage_provider=MagicMock(),
            app_home=Path("/synthetic-unused"),
            plugin_source_roots=(),
            selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
            vault=vault,
            operation_authority_guard=guard,
            connection_record_validator=validator,
        )

    def test_membrane_rejects_captured_other_account_after_default_changes_back(self):
        approved = self.record()
        other = replace(
            approved,
            connection_id="conn_" + "b" * 32,
            secret_refs={"api_key": "env:SYNTHETIC_B"},
        )
        current = [approved]
        resolved = self.resolve(approved)
        seen, released = [], []
        vault = FailOnAccessVault()

        def capture_during_change(**_values):
            current[0] = other
            captured = current[0]
            current[0] = approved
            return SimpleNamespace(available=True, connection=connection_record_result(captured))

        resolved.side_effect = capture_during_change

        def exact_record(record):
            seen.append(record)
            if (record.connection_id, connection_binding_digest(record)) != (
                approved.connection_id,
                connection_binding_digest(approved),
            ):
                raise ValueError("private connection selection detail")

        def handle(_request, context):
            connection = context.require_default_connection(BOUND_CONNECTION_TYPE_ID)
            released.append(connection.settings)
            connection.require_secret("api_key")
            return {"state": "must-not-succeed"}

        with tempfile.TemporaryDirectory() as directory:
            preparation, request = invocation_inputs(Path(directory))
            result = _invoke_provider_handler_membrane(
                preparation=preparation,
                request_envelope=request,
                handler_ref=ProviderHandlerReference(
                    provider_id=PROVIDER_ID,
                    provider_plugin_id=PROVIDER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    handler=handle,
                ),
                plugin_source_roots=(),
                vault=vault,
                operation_authority_guard=lambda: current[0] == approved,
                connection_record_validator=exact_record,
            )
        self.assertEqual(seen, [other])
        self.assertEqual(released, [])
        self.assertEqual(vault.accesses, [])
        self.assertEqual(result.invocation_state, "provider_failed")
        self.assertNotIn("private connection", repr(result))

    def test_changed_credential_binding_is_rejected_even_with_same_connection_id(self):
        approved = self.record()
        changed = replace(approved, secret_refs={"api_key": "env:SYNTHETIC_B"})
        self.resolve(changed)
        vault = FailOnAccessVault()

        def exact_record(record):
            if connection_binding_digest(record) != connection_binding_digest(approved):
                raise ValueError

        context = self.context(exact_record, vault)
        self.addCleanup(context._invalidate_operation_scope)
        with self.assertRaisesRegex(RuntimeConnectionResolutionError, "^connection unavailable$"):
            context.require_default_connection(BOUND_CONNECTION_TYPE_ID)
        self.assertEqual(vault.accesses, [])

    def test_account_catalog_rejects_captured_other_account_and_keeps_secret_fence(self):
        approved = self.record()
        other = replace(approved, secret_refs={"api_key": "env:SYNTHETIC_B"})
        resolver = self.resolve(other)
        vault, checks, allowed = FailOnAccessVault(), [], [True]

        def exact_record(record):
            checks.append(record)
            if not allowed[0] or connection_binding_digest(record) != connection_binding_digest(
                approved
            ):
                raise ValueError

        context = ProviderAccountCatalogContext(
            app_home=Path("/synthetic-unused"),
            plugin_source_roots=(),
            selected_provider_id=PROVIDER_ID,
            selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
            bound_connection_type_id=BOUND_CONNECTION_TYPE_ID,
            vault=vault,
            connection_record_validator=exact_record,
        )
        self.addCleanup(context._invalidate_operation_scope)
        with self.assertRaises(RuntimeConnectionResolutionError):
            context.require_bound_connection()
        resolver.return_value = SimpleNamespace(
            available=True, connection=connection_record_result(approved)
        )
        connection = context.require_bound_connection()
        allowed[0] = False
        with self.assertRaises(RuntimeConnectionResolutionError):
            connection.require_secret("api_key")
        self.assertEqual(checks, [other, approved, approved])
        self.assertEqual(vault.accesses, [])
        context._invalidate_operation_scope()
        allowed[0] = True
        with self.assertRaises(RuntimeConnectionResolutionError):
            connection.require_secret("api_key")
        self.assertEqual(checks, [other, approved, approved])
        self.assertEqual(vault.accesses, [])

    def test_validator_rechecks_captured_record_before_each_secret_and_scope_closure(self):
        approved = self.record()
        resolved = self.resolve(approved)
        allowed, checks = [True], []
        vault = FailOnAccessVault()

        def exact_record(record):
            checks.append(record)
            if not allowed[0]:
                raise ValueError("private validation failure")

        context = self.context(exact_record, vault)
        self.addCleanup(context._invalidate_operation_scope)
        connection = context.require_default_connection(BOUND_CONNECTION_TYPE_ID)
        allowed[0] = False
        with self.assertRaisesRegex(RuntimeConnectionResolutionError, "^connection unavailable$"):
            connection.require_secret("api_key")
        self.assertEqual(checks, [approved, approved])
        resolved.assert_called_once()
        self.assertEqual(vault.accesses, [])
        context._invalidate_operation_scope()
        allowed[0] = True
        with self.assertRaisesRegex(RuntimeConnectionResolutionError, "^secret unavailable$"):
            connection.require_secret("api_key")
        self.assertEqual(checks, [approved, approved])
        self.assertEqual(vault.accesses, [])

    def test_exact_record_succeeds_and_nonvalidator_results_fail_closed(self):
        approved = self.record()
        self.resolve(approved)
        reads, checks = [], []

        def read(reference):
            reads.append(reference)
            return SecretValue("synthetic-secret")

        context = self.context(
            lambda record: checks.append(record), SimpleNamespace(read_secret=read)
        )
        self.addCleanup(context._invalidate_operation_scope)
        connection = context.require_default_connection(BOUND_CONNECTION_TYPE_ID)
        self.assertEqual(connection.require_secret("api_key").reveal(), "synthetic-secret")
        self.assertEqual(checks, [approved, approved, approved])
        self.assertEqual(len(reads), 1)
        for result in (False, True, 1):
            with self.subTest(result=result):
                context = self.context(lambda _record, result=result: result, FailOnAccessVault())
                self.addCleanup(context._invalidate_operation_scope)
                with self.assertRaises(RuntimeConnectionResolutionError):
                    context.require_default_connection(BOUND_CONNECTION_TYPE_ID)

    def test_authority_change_during_vault_read_withholds_returned_secret(self):
        approved = self.record()
        self.resolve(approved)
        allowed, reads = [True], []

        def validate(record):
            if not allowed[0] or record != approved:
                raise ValueError("private authority changed")

        def read(reference):
            reads.append(reference)
            allowed[0] = False
            return SecretValue("synthetic-secret")

        context = self.context(validate, SimpleNamespace(read_secret=read))
        self.addCleanup(context._invalidate_operation_scope)
        connection = context.require_default_connection(BOUND_CONNECTION_TYPE_ID)
        with self.assertRaisesRegex(RuntimeConnectionResolutionError, "^connection unavailable$"):
            connection.require_secret("api_key")
        self.assertEqual(len(reads), 1)


class FailOnAccessVault:
    def __init__(self) -> None:
        self.accesses: list[str] = []

    def has_secret(self, secret_ref):
        self.accesses.append(f"has:{secret_ref}")
        raise AssertionError("connection denial must precede secret access")

    def read_secret(self, secret_ref):
        self.accesses.append(f"read:{secret_ref}")
        raise AssertionError("connection denial must precede secret access")

    def store_secret(self, secret_ref, secret_value):
        self.accesses.append(f"store:{secret_ref}")
        raise AssertionError("invocation must not store secrets")

    def update_secret(self, secret_ref, secret_value):
        self.accesses.append(f"update:{secret_ref}")
        raise AssertionError("invocation must not update secrets")

    def delete_secret(self, secret_ref):
        self.accesses.append(f"delete:{secret_ref}")
        raise AssertionError("invocation must not delete secrets")


def invocation_inputs(app_home: Path):
    request = CapabilityInvocationRequestEnvelope(
        invocation_id="bound-connection-invocation",
        command_name="test bound provider connection",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        caller_plugin_id=CALLER_PLUGIN_ID,
        capability_name=CAPABILITY_NAME,
        requested_provider_id=PROVIDER_ID,
        selected_provider_id=PROVIDER_ID,
        selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
        selected_capability_name=CAPABILITY_NAME,
        selected_risk_class="high",
        payload={},
    )
    preparation = SimpleNamespace(
        app_home=app_home,
        command_name=request.command_name,
        command_origin=request.command_origin,
        command_allowed=True,
        command_reason="test command allowed",
        caller_plugin_id=request.caller_plugin_id,
        capability_name=request.capability_name,
        requested_provider_id=request.requested_provider_id,
    )
    return preparation, request


if __name__ == "__main__":
    unittest.main()
