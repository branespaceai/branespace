from __future__ import annotations

import ast
import copy
import json
import pickle
import traceback
import unittest
from collections.abc import Mapping, Sequence
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.services.computer_executions.direct import dtos, queries
from branespace.app.services.computer_executions.direct.dtos import (
    ExecuteSupervisedComputerCommand,
)
from branespace.app.services.computer_executions.direct.queries import (
    COMPUTER_EXECUTION_QUERY_UNAVAILABLE_REASON,
    ComputerExecutionQueryUnavailableError,
    durable_quarantined_computer_resource_lock_ids,
    get_quarantining_computer_execution_for_physical_resource,
    inspect_computer_execution_operation,
    list_mounted_computer_resources,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceAffordances,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    inspect_computer_resource,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
)
from branespace.kernel.domain.computer.resources.resource_sealing import (
    seal_computer_resource_descriptor,
)

_APP_HOME = Path("/private/fixture/.branespace")
_OPERATION_ID = "00000000-0000-4000-8000-000000000001"
_RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000002"
_LOCK_ONE = "sha256:" + ("1" * 64)
_LOCK_TWO = "sha256:" + ("2" * 64)


class _FakeConnection:
    def __init__(self) -> None:
        self.closed = False
        self.in_transaction = False

    def close(self) -> None:
        self.closed = True


@contextmanager
def _storage_scope(connection, store):
    def require_coherent_read():
        if connection.closed or not connection.in_transaction:
            raise AssertionError("coherent read requires its open snapshot")

    @contextmanager
    def read_snapshot():
        connection.in_transaction = True
        try:
            yield
        finally:
            connection.in_transaction = False

    @contextmanager
    def open_session(*, readonly):
        if readonly is not True:
            raise AssertionError("query must request a read-only storage session")
        try:
            yield SimpleNamespace(
                computer_quarantine=store,
                computer_executions=store,
                read_snapshot=read_snapshot,
                require_coherent_read=require_coherent_read,
            )
        finally:
            connection.close()

    yield SimpleNamespace(session=Mock(side_effect=open_session))


class _Catalog:
    def __init__(self, *, connection: _FakeConnection, records: tuple[object, ...]) -> None:
        self.connection = connection
        self.records = records
        self.calls: list[tuple[str, ...]] = []

    def inspection_records(
        self,
        *,
        durable_quarantined_physical_resource_lock_ids: tuple[str, ...],
    ) -> tuple[object, ...]:
        if not self.connection.closed or self.connection.in_transaction:
            raise AssertionError("catalog was called inside the database lifetime")
        self.calls.append(durable_quarantined_physical_resource_lock_ids)
        return self.records


class _OpaquePayload:
    def __init__(self) -> None:
        self.deepcopy_called = False

    def __deepcopy__(self, memo: object) -> object:
        del memo
        self.deepcopy_called = True
        raise AssertionError("opaque payload copy hook must not run")


class ExecuteSupervisedComputerCommandTests(unittest.TestCase):
    def test_exact_transport_tree_is_snapshotted_without_exposing_internal_copy(
        self,
    ) -> None:
        payload = {
            "schema_id": "computer.execute.challenge_packet.direct_supervised.v1",
            "request": {"arguments": ["one", "two"]},
        }
        command = ExecuteSupervisedComputerCommand(
            packet_payload=payload,
            command_origin="local.http",
            authority_scope="app_home:/fixture",
            idempotency_key="request-1",
        )

        payload["request"]["arguments"].append("mutated")
        first_read = command.packet_payload
        self.assertEqual(
            first_read,
            {
                "schema_id": "computer.execute.challenge_packet.direct_supervised.v1",
                "request": {"arguments": ["one", "two"]},
            },
        )
        assert isinstance(first_read, dict)
        first_read["request"] = "mutated"
        self.assertEqual(
            command.packet_payload,
            {
                "schema_id": "computer.execute.challenge_packet.direct_supervised.v1",
                "request": {"arguments": ["one", "two"]},
            },
        )

    def test_non_builtin_payload_fails_closed_without_copy_hooks(self) -> None:
        payload = _OpaquePayload()
        with self.assertRaises(ValueError):
            ExecuteSupervisedComputerCommand(
                packet_payload=payload,
                command_origin="local.cli",
                authority_scope="app_home:/fixture",
                idempotency_key=None,
            )
        self.assertFalse(payload.deepcopy_called)

    def test_cyclic_over_depth_and_nonfinite_packet_trees_fail_closed(self) -> None:
        cyclic: list[object] = []
        cyclic.append(cyclic)
        over_depth: object = {}
        for _ in range(128):
            over_depth = {"nested": over_depth}

        for payload in (cyclic, over_depth, {"number": float("nan")}):
            with self.subTest(payload_type=type(payload)), self.assertRaises(ValueError):
                ExecuteSupervisedComputerCommand(
                    packet_payload=payload,
                    command_origin="local.cli",
                    authority_scope="app_home:/fixture",
                    idempotency_key=None,
                )

    def test_origin_and_idempotency_matrix_is_exact(self) -> None:
        cli = ExecuteSupervisedComputerCommand(
            packet_payload={},
            command_origin="local.cli",
            authority_scope="scope",
            idempotency_key=None,
        )
        http = ExecuteSupervisedComputerCommand(
            packet_payload={},
            command_origin="local.http",
            authority_scope="scope",
            idempotency_key="request-1",
        )
        self.assertIsNone(cli.idempotency_key)
        self.assertEqual(http.idempotency_key, "request-1")
        challenge_shaped_key = "A" * 43
        token_shaped = ExecuteSupervisedComputerCommand(
            packet_payload={},
            command_origin="local.http",
            authority_scope="scope",
            idempotency_key=challenge_shaped_key,
        )
        self.assertEqual(token_shaped.idempotency_key, challenge_shaped_key)
        provider_key_prefix = ExecuteSupervisedComputerCommand(
            packet_payload={},
            command_origin="local.http",
            authority_scope="scope",
            idempotency_key="sk-proj-generic-idempotency-key",
        )
        self.assertEqual(
            provider_key_prefix.idempotency_key,
            "sk-proj-generic-idempotency-key",
        )

        invalid_inputs = (
            {"command_origin": "plugin", "idempotency_key": None},
            {"command_origin": "local.cli", "idempotency_key": "request-1"},
            {"command_origin": "local.http", "idempotency_key": None},
            {"command_origin": "local.http", "idempotency_key": " padded "},
        )
        for invalid in invalid_inputs:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                ExecuteSupervisedComputerCommand(
                    packet_payload={},
                    authority_scope="scope",
                    **invalid,
                )

    def test_authority_scope_is_bounded_exact_and_not_normalized(self) -> None:
        for invalid_scope in ("", " padded", "padded ", "nul\x00scope", "x" * 8_193):
            with self.subTest(scope=invalid_scope[:20]), self.assertRaises(ValueError):
                ExecuteSupervisedComputerCommand(
                    packet_payload={},
                    command_origin="local.cli",
                    authority_scope=invalid_scope,
                    idempotency_key=None,
                )

        exact_scope = "tenant:Żółć"
        command = ExecuteSupervisedComputerCommand(
            packet_payload={},
            command_origin="local.cli",
            authority_scope=exact_scope,
            idempotency_key=None,
        )
        self.assertEqual(command.authority_scope, exact_scope)

    def test_http_idempotency_key_uses_strict_utf8_byte_boundary_without_normalizing(
        self,
    ) -> None:
        exact_boundary = "é" * 64
        command = ExecuteSupervisedComputerCommand(
            packet_payload={},
            command_origin="local.http",
            authority_scope="scope",
            idempotency_key=exact_boundary,
        )
        self.assertEqual(command.idempotency_key, exact_boundary)
        self.assertEqual(len(exact_boundary.encode("utf-8")), 128)

        decomposed = ("e\u0301" * 20) + "-request"
        preserved = ExecuteSupervisedComputerCommand(
            packet_payload={},
            command_origin="local.http",
            authority_scope="scope",
            idempotency_key=decomposed,
        )
        self.assertEqual(preserved.idempotency_key, decomposed)

        for invalid_key in ("é" * 65, "\ud800"):
            with self.subTest(key_repr=ascii(invalid_key)), self.assertRaises(ValueError):
                ExecuteSupervisedComputerCommand(
                    packet_payload={},
                    command_origin="local.http",
                    authority_scope="scope",
                    idempotency_key=invalid_key,
                )

    def test_command_is_redacted_noncopyable_and_nonserializable(self) -> None:
        secrets = ("challenge-token-secret", "authority/private/path", "request-secret")
        command = ExecuteSupervisedComputerCommand(
            packet_payload={"token": secrets[0], "request": secrets[2]},
            command_origin="local.http",
            authority_scope=secrets[1],
            idempotency_key="idempotency-secret",
        )
        representation = repr(command)
        self.assertEqual(representation, "<ExecuteSupervisedComputerCommand redacted>")
        for secret in (*secrets, "idempotency-secret"):
            self.assertNotIn(secret, representation)

        for operation in (
            copy.copy,
            copy.deepcopy,
            pickle.dumps,
            lambda value: json.dumps(value),
        ):
            with self.subTest(operation=operation), self.assertRaises(TypeError):
                operation(command)


class ComputerExecutionServiceQueryTests(unittest.TestCase):
    def test_durable_quarantine_query_returns_exact_snapshot_after_fresh_close(
        self,
    ) -> None:
        connection = _FakeConnection()
        store = Mock()
        locks = (_LOCK_ONE, _LOCK_TWO)
        store.list_quarantining_physical_resource_lock_ids.return_value = locks

        with (
            _storage_scope(connection, store) as storage_provider,
        ):
            result = durable_quarantined_computer_resource_lock_ids(
                storage_provider=storage_provider,
                home=_APP_HOME,
            )

        self.assertIs(result, locks)
        self.assertTrue(connection.closed)
        storage_provider.session.assert_called_once_with(readonly=True)
        store.list_quarantining_physical_resource_lock_ids.assert_called_once_with()

    def test_durable_quarantine_query_rejects_malformed_and_duplicate_snapshots(
        self,
    ) -> None:
        for snapshot in (
            ("not-a-lock",),
            (_LOCK_ONE, _LOCK_ONE),
            [_LOCK_ONE],
        ):
            with self.subTest(snapshot=snapshot):
                connection = _FakeConnection()
                store = Mock()
                store.list_quarantining_physical_resource_lock_ids.return_value = snapshot
                with (
                    _storage_scope(connection, store) as storage_provider,
                    self.assertRaises(ComputerExecutionQueryUnavailableError) as caught,
                ):
                    durable_quarantined_computer_resource_lock_ids(
                        storage_provider=storage_provider,
                        home=_APP_HOME,
                    )

                self.assertTrue(connection.closed)
                self._assert_fixed_error(caught.exception)

    def test_durable_quarantine_query_collapses_database_failure_without_detail(
        self,
    ) -> None:
        connection = _FakeConnection()
        store = Mock()
        store.list_quarantining_physical_resource_lock_ids.side_effect = RuntimeError(
            "database /Users/operator/private.sqlite3 contains request-secret"
        )

        with (
            _storage_scope(connection, store) as storage_provider,
            self.assertRaises(ComputerExecutionQueryUnavailableError) as caught,
        ):
            durable_quarantined_computer_resource_lock_ids(
                storage_provider=storage_provider,
                home=_APP_HOME,
            )

        self.assertTrue(connection.closed)
        self._assert_fixed_error(caught.exception)

    def test_resource_list_passes_exact_immutable_quarantine_snapshot_after_close(
        self,
    ) -> None:
        connection = _FakeConnection()
        store = Mock()
        locks = (_LOCK_ONE, _LOCK_TWO)
        store.list_quarantining_physical_resource_lock_ids.return_value = locks
        record = _safe_resource_record()
        catalog = _Catalog(connection=connection, records=(record,))

        with (
            _storage_scope(connection, store) as storage_provider,
        ):
            result = list_mounted_computer_resources(
                storage_provider=storage_provider,
                home=_APP_HOME,
                catalog=catalog,  # type: ignore[arg-type]
            )

        self.assertTrue(connection.closed)
        self.assertEqual(catalog.calls, [locks])
        self.assertIs(catalog.calls[0], locks)
        self.assertEqual(result, (record,))
        self.assertIsNot(result[0], record)

    def test_resource_list_returns_only_closed_safe_descriptor_projection(self) -> None:
        connection = _FakeConnection()
        store = Mock()
        store.list_quarantining_physical_resource_lock_ids.return_value = ()
        record = _safe_resource_record()
        catalog = _Catalog(connection=connection, records=(record,))

        with (
            _storage_scope(connection, store) as storage_provider,
        ):
            (safe_record,) = list_mounted_computer_resources(
                storage_provider=storage_provider,
                home=_APP_HOME,
                catalog=catalog,  # type: ignore[arg-type]
            )

        payload = safe_record.payload
        payload_keys = _payload_keys(payload)
        private_names = (
            "provider_id",
            "provider_plugin_id",
            "provider_resource_id",
            "provider_principal_revision",
            "host_generation_id",
            "physical_resource_lock_id",
            "binding_digest",
            "policy_digest",
            "resolver",
            "handler",
            "proxy",
        )
        for private_name in private_names:
            self.assertNotIn(private_name, payload_keys)

    def test_corrupt_persistence_fails_closed_before_catalog_and_hides_detail(
        self,
    ) -> None:
        connection = _FakeConnection()
        store = Mock()
        store.list_quarantining_physical_resource_lock_ids.return_value = (
            "corrupt:/Users/operator/private.sqlite3",
        )
        catalog = Mock()

        with (
            _storage_scope(connection, store) as storage_provider,
            self.assertRaises(ComputerExecutionQueryUnavailableError) as caught,
        ):
            list_mounted_computer_resources(
                storage_provider=storage_provider,
                home=_APP_HOME,
                catalog=catalog,
            )

        self.assertTrue(connection.closed)
        catalog.inspection_records.assert_not_called()
        self._assert_fixed_error(caught.exception)

    def test_persistence_exception_is_fixed_and_catalog_is_never_called(self) -> None:
        connection = _FakeConnection()
        store = Mock()
        store.list_quarantining_physical_resource_lock_ids.side_effect = RuntimeError(
            "database at /Users/operator/private.sqlite3 contains request-secret"
        )
        catalog = Mock()

        with (
            _storage_scope(connection, store) as storage_provider,
            self.assertRaises(ComputerExecutionQueryUnavailableError) as caught,
        ):
            list_mounted_computer_resources(
                storage_provider=storage_provider,
                home=_APP_HOME,
                catalog=catalog,
            )

        catalog.inspection_records.assert_not_called()
        self._assert_fixed_error(caught.exception)

    def test_operation_inspection_uses_fresh_connection_and_closes_before_validation(
        self,
    ) -> None:
        connection = _FakeConnection()
        store = Mock()
        durable_inspection = object()
        safe_inspection = object()
        store.inspect_operation.return_value = durable_inspection

        def revalidate(value: object) -> object:
            self.assertTrue(connection.closed)
            self.assertIs(value, durable_inspection)
            return safe_inspection

        with (
            _storage_scope(connection, store) as storage_provider,
            patch.object(
                queries,
                "revalidate_computer_execution_operation_inspection",
                side_effect=revalidate,
            ),
        ):
            result = inspect_computer_execution_operation(
                storage_provider=storage_provider,
                home=_APP_HOME,
                operation_id=_OPERATION_ID,
            )

        self.assertIs(result, safe_inspection)
        store.inspect_operation.assert_called_once_with(_OPERATION_ID)
        self.assertTrue(connection.closed)

    def test_missing_operation_returns_none_after_closing_connection(self) -> None:
        connection = _FakeConnection()
        store = Mock()
        store.inspect_operation.return_value = None

        with (
            _storage_scope(connection, store) as storage_provider,
        ):
            result = inspect_computer_execution_operation(
                storage_provider=storage_provider,
                home=_APP_HOME,
                operation_id=_OPERATION_ID,
            )

        self.assertIsNone(result)
        self.assertTrue(connection.closed)

    def test_invalid_operation_ids_fail_before_database_open_without_echo(self) -> None:
        connection_factory = Mock()
        with (
            nullcontext(SimpleNamespace(session=connection_factory)) as storage_provider,
            self.assertRaises(ComputerExecutionQueryUnavailableError) as caught,
        ):
            inspect_computer_execution_operation(
                storage_provider=storage_provider,
                home=_APP_HOME,
                operation_id="../../private.sqlite3",
            )

        connection_factory.assert_not_called()
        self._assert_fixed_error(caught.exception)

    def test_quarantining_operation_query_validates_lock_and_closes_before_revalidation(
        self,
    ) -> None:
        connection = _FakeConnection()
        store = Mock()
        durable_operation = object()
        safe_operation = object()
        store.get_unresolved_operation_by_physical_resource_lock.return_value = durable_operation

        def revalidate(value: object) -> object:
            self.assertTrue(connection.closed)
            self.assertIs(value, durable_operation)
            return safe_operation

        with (
            _storage_scope(connection, store) as storage_provider,
            patch.object(
                queries,
                "revalidate_computer_execution_operation_record",
                side_effect=revalidate,
            ),
        ):
            result = get_quarantining_computer_execution_for_physical_resource(
                storage_provider=storage_provider,
                home=_APP_HOME,
                physical_resource_lock_id=_LOCK_ONE,
            )

        self.assertIs(result, safe_operation)
        store.get_unresolved_operation_by_physical_resource_lock.assert_called_once_with(_LOCK_ONE)
        self.assertTrue(connection.closed)

    def test_invalid_physical_lock_fails_before_database_open(self) -> None:
        connection_factory = Mock()
        with (
            nullcontext(SimpleNamespace(session=connection_factory)) as storage_provider,
            self.assertRaises(ComputerExecutionQueryUnavailableError) as caught,
        ):
            get_quarantining_computer_execution_for_physical_resource(
                storage_provider=storage_provider,
                home=_APP_HOME,
                physical_resource_lock_id="sha256:SECRET/path",
            )

        connection_factory.assert_not_called()
        self._assert_fixed_error(caught.exception)

    def _assert_fixed_error(self, error: ComputerExecutionQueryUnavailableError) -> None:
        self.assertEqual(str(error), COMPUTER_EXECUTION_QUERY_UNAVAILABLE_REASON)
        self.assertEqual(repr(error), "<ComputerExecutionQueryUnavailableError>")
        rendered = "".join(traceback.format_exception(error))
        self.assertNotIn("/Users/operator", rendered)
        self.assertNotIn("private.sqlite3", rendered)
        self.assertNotIn("request-secret", rendered)


class ComputerExecutionServiceQueryArchitectureTests(unittest.TestCase):
    def test_dto_and_query_modules_keep_transport_and_persistence_boundaries(self) -> None:
        dto_source = Path(dtos.__file__).read_text(encoding="utf-8")
        query_source = Path(queries.__file__).read_text(encoding="utf-8")
        dto_imports = _imported_modules(dto_source)
        query_imports = _imported_modules(query_source)

        self.assertFalse(
            any(
                imported.startswith(
                    (
                        "branespace.app.services.extensions.runtime",
                        "branespace.data_layer",
                    )
                )
                for imported in dto_imports
            )
        )
        self.assertNotIn("sqlite3", query_imports)
        self.assertNotIn("sqlite3", query_source)
        for private_type in (
            "PreparedComputerResource",
            "ComputerProviderSupervisorProxy",
            "ComputerProviderSupervisorLease",
            "ComputerExecutionBinding",
            "ComputerResourceMountedSeal",
        ):
            self.assertNotIn(private_type, query_source)
            self.assertNotIn(private_type, queries.__all__)


def _safe_resource_record():
    limits = ComputerExecutionLimits(
        schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
        deadline_milliseconds=120_000,
        stdout_bytes=786_432,
        stderr_bytes=786_432,
        argument_count=128,
        argument_bytes=8_192,
        aggregate_argument_bytes=65_536,
        command_line_limit=None,
        command_line_unit="none",
        concurrency=1,
    )
    declaration = ComputerResourceDescriptorDeclaration(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id="local.current_host",
        provider_principal_revision="provider-principal-revision",
        display_label="Local macOS computer",
        target_kind="local_current_host",
        platform_family="macos",
        platform_release="15.5",
        platform_build="24F74",
        architecture="arm64",
        shell_profiles=(
            ComputerResourceShellProfile(
                shell_profile_id="shell.posix.sh.v1",
                executable="/bin/sh",
                executable_revision="fixture-shell-revision",
                dialect_id="shell.posix.v1",
            ),
        ),
        principal_class="current_user",
        trust_class="trusted_host",
        containment="none",
        affordances=ComputerResourceAffordances(
            filesystem="ambient",
            network="ambient",
            persistence="ambient",
            stdin="eof",
            pty="unsupported",
            streaming="buffered",
            background="unsupported",
            descendant_lifetime="unmanaged",
        ),
        limits=limits,
    )
    descriptor = seal_computer_resource_descriptor(
        declaration=declaration,
        resource_reference=_RESOURCE_REFERENCE,
        provider_id="provider.local.fixture",
        provider_plugin_id="ai.branespace.fixture.computer",
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        risk_class="critical",
        activated_manifest_digest="sha256:" + ("a" * 64),
        runtime_artifact_revision="sha256:" + ("b" * 64),
        contract_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
        runtime_sidecar_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        runtime_sidecar_contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        runtime_sidecar_contract_digest=(COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST),
        argument_transport_id=COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
        host_platform_family="macos",
        host_platform_release="15.5",
        host_platform_build="24F74",
        host_architecture="arm64",
    )
    return inspect_computer_resource(
        descriptor,
        resource_quarantined=False,
        handler_present=True,
        supervisor_available=True,
    )


def _imported_modules(source: str) -> set[str]:
    tree = ast.parse(source)
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            modules.add(node.module)
    return modules


def _payload_keys(value: object) -> set[str]:
    if isinstance(value, Mapping):
        keys = {key for key in value if type(key) is str}
        for nested in value.values():
            keys.update(_payload_keys(nested))
        return keys
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        keys: set[str] = set()
        for nested in value:
            keys.update(_payload_keys(nested))
        return keys
    return set()


if __name__ == "__main__":
    unittest.main()
