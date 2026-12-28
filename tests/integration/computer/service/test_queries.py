from __future__ import annotations

import ast
import copy
import json
import pickle
import traceback
import unittest
from contextlib import contextmanager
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
)

_APP_HOME = Path("/private/fixture/.branespace")
_LOCK_ONE = "sha256:" + ("1" * 64)


class _FakeConnection:
    def __init__(self) -> None:
        self.closed = False
        self.in_transaction = False

    def close(self) -> None:
        self.closed = True


def _storage_provider(connection, store):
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

    return SimpleNamespace(session=Mock(side_effect=open_session))


def _command(
    payload: object, origin: str, *, scope: str = "scope", key: str | None
) -> ExecuteSupervisedComputerCommand:
    return ExecuteSupervisedComputerCommand(
        packet_payload=payload,
        command_origin=origin,
        authority_scope=scope,
        idempotency_key=key,
    )


class ExecuteSupervisedComputerCommandTests(unittest.TestCase):
    def test_cyclic_over_depth_and_nonfinite_packet_trees_fail_closed(self) -> None:
        cyclic: list[object] = []
        cyclic.append(cyclic)
        over_depth: object = {}
        for _ in range(128):
            over_depth = {"nested": over_depth}

        for payload in (cyclic, over_depth, {"number": float("nan")}):
            with self.subTest(payload_type=type(payload)), self.assertRaises(ValueError):
                _command(payload, "local.cli", scope="app_home:/fixture", key=None)

    def test_authority_scope_is_bounded_exact_and_not_normalized(self) -> None:
        for invalid_scope in ("", " padded", "padded ", "nul\x00scope", "x" * 8_193):
            with self.subTest(scope=invalid_scope[:20]), self.assertRaises(ValueError):
                _command({}, "local.cli", scope=invalid_scope, key=None)

        exact_scope = "tenant:Żółć"
        command = _command({}, "local.cli", scope=exact_scope, key=None)
        self.assertEqual(command.authority_scope, exact_scope)

    def test_command_is_redacted_noncopyable_and_nonserializable(self) -> None:
        secrets = ("challenge-token-secret", "authority/private/path", "request-secret")
        command = _command(
            {"token": secrets[0], "request": secrets[2]},
            "local.http",
            scope=secrets[1],
            key="idempotency-secret",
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
    def _query_error(
        self, query, storage_provider, **inputs
    ) -> ComputerExecutionQueryUnavailableError:
        with self.assertRaises(ComputerExecutionQueryUnavailableError) as caught:
            query(storage_provider=storage_provider, home=_APP_HOME, **inputs)
        return caught.exception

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
                error = self._query_error(
                    durable_quarantined_computer_resource_lock_ids,
                    _storage_provider(connection, store),
                )

                self.assertTrue(connection.closed)
                self._assert_fixed_error(error)

    def test_invalid_operation_ids_fail_before_database_open_without_echo(self) -> None:
        storage_provider = SimpleNamespace(session=Mock())
        error = self._query_error(
            inspect_computer_execution_operation,
            storage_provider,
            operation_id="../../private.sqlite3",
        )

        storage_provider.session.assert_not_called()
        self._assert_fixed_error(error)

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

        storage_provider = _storage_provider(connection, store)
        with patch.object(
            queries, "revalidate_computer_execution_operation_record", side_effect=revalidate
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
        storage_provider = SimpleNamespace(session=Mock())
        error = self._query_error(
            get_quarantining_computer_execution_for_physical_resource,
            storage_provider,
            physical_resource_lock_id="sha256:SECRET/path",
        )

        storage_provider.session.assert_not_called()
        self._assert_fixed_error(error)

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


def _imported_modules(source: str) -> set[str]:
    tree = ast.parse(source)
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            modules.add(node.module)
    return modules


if __name__ == "__main__":
    unittest.main()
