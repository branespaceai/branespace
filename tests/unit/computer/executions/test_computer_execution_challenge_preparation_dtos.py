from __future__ import annotations

import copy
import inspect
import json
import pickle
import unittest

from branespace.app.services.computer_executions.direct.dtos import (
    PrepareSupervisedComputerCommand,
    PrepareSupervisedComputerCommandResult,
    PrepareSupervisedComputerCommandState,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_MAX_PREPARE_REQUEST_BYTES,
    COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID,
)

_RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000005"


def _prepare_request_payload(*, request: dict[str, object] | None = None) -> dict[str, object]:
    return {
        "schema_id": COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID,
        "resource_reference": _RESOURCE_REFERENCE,
        "request": (
            {
                "schema_version": 1,
                "executable": "/bin/printf",
                "arguments": ["%s", "hello"],
                "cwd": "/tmp",
            }
            if request is None
            else request
        ),
    }


class _ProtocolTrap:
    def __init__(self) -> None:
        self.called = False

    def __iter__(self) -> object:
        self.called = True
        raise AssertionError("caller iterator must not run")

    def items(self) -> object:
        self.called = True
        raise AssertionError("caller items hook must not run")

    def __deepcopy__(self, memo: object) -> object:
        del memo
        self.called = True
        raise AssertionError("caller copy hook must not run")


class _ListTrap(list[object]):
    def __iter__(self) -> object:
        raise AssertionError("list subclass iterator must not run")


class _SensitivePrepareResult:
    __slots__ = ("authority_scope", "challenge_token", "request")

    def __init__(self) -> None:
        self.authority_scope = "private-authority-scope"
        self.challenge_token = "challenge-token-secret"
        self.request = {
            "arguments": ["secret-output"],
            "cwd": "/private/operator",
        }


class PrepareSupervisedComputerCommandTests(unittest.TestCase):
    def test_closed_prepare_envelope_is_snapshotted_without_exposing_internal_copy(
        self,
    ) -> None:
        payload = _prepare_request_payload(request={"deferred_contract_validation": ["one", "two"]})
        command = PrepareSupervisedComputerCommand(
            prepare_request_payload=payload,
            command_origin="local.http",
            authority_scope="scope:Żółć",
        )

        request = payload["request"]
        assert isinstance(request, dict)
        deferred = request["deferred_contract_validation"]
        assert isinstance(deferred, list)
        deferred.append("mutated")

        first_read = command.prepare_request_payload
        self.assertEqual(
            first_read,
            _prepare_request_payload(request={"deferred_contract_validation": ["one", "two"]}),
        )
        assert isinstance(first_read, dict)
        first_read["request"] = "mutated"
        self.assertEqual(
            command.prepare_request_payload,
            _prepare_request_payload(request={"deferred_contract_validation": ["one", "two"]}),
        )
        self.assertEqual(command.command_origin, "local.http")
        self.assertEqual(command.authority_scope, "scope:Żółć")

    def test_top_level_shape_schema_resource_uuid_and_request_object_are_exact(
        self,
    ) -> None:
        valid = _prepare_request_payload()
        invalid_payloads = (
            {},
            {key: value for key, value in valid.items() if key != "request"},
            {**valid, "unknown": True},
            {**valid, "schema_id": "computer.execute.prepare_request.other.v1"},
            {**valid, "schema_id": 1},
            {
                **valid,
                "resource_reference": "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA",
            },
            {**valid, "resource_reference": "00000000-0000-0000-0000-000000000000"},
            {**valid, "resource_reference": 1},
            {**valid, "request": []},
            {**valid, "challenge_token": "A" * 43},
            {**valid, "provider_id": "provider.private"},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                PrepareSupervisedComputerCommand(
                    prepare_request_payload=payload,
                    command_origin="local.cli",
                    authority_scope="scope",
                )

    def test_non_builtin_values_fail_closed_without_caller_protocols(self) -> None:
        top_level_trap = _ProtocolTrap()
        with self.assertRaises(ValueError):
            PrepareSupervisedComputerCommand(
                prepare_request_payload=top_level_trap,
                command_origin="local.cli",
                authority_scope="scope",
            )
        self.assertFalse(top_level_trap.called)

        nested_trap = _ProtocolTrap()
        payload = _prepare_request_payload(request={"nested": nested_trap})
        with self.assertRaises(ValueError):
            PrepareSupervisedComputerCommand(
                prepare_request_payload=payload,
                command_origin="local.cli",
                authority_scope="scope",
            )
        self.assertFalse(nested_trap.called)

        with self.assertRaises(ValueError):
            PrepareSupervisedComputerCommand(
                prepare_request_payload=_prepare_request_payload(
                    request={"nested": _ListTrap(["secret"])}
                ),
                command_origin="local.cli",
                authority_scope="scope",
            )

    def test_cyclic_over_depth_and_noncanonical_trees_fail_closed(self) -> None:
        cyclic: dict[str, object] = {}
        cyclic["cycle"] = cyclic
        over_depth: object = {}
        for _ in range(128):
            over_depth = {"nested": over_depth}

        invalid_requests = (
            cyclic,
            {"nested": over_depth},
            {"number": float("nan")},
            {"integer": 2**63},
            {"surrogate": "\ud800"},
        )
        for request in invalid_requests:
            assert isinstance(request, dict)
            with self.subTest(request_type=type(request)), self.assertRaises(ValueError):
                PrepareSupervisedComputerCommand(
                    prepare_request_payload=_prepare_request_payload(request=request),
                    command_origin="local.cli",
                    authority_scope="scope",
                )

    def test_canonical_prepare_request_byte_limit_is_exact(self) -> None:
        seed = _prepare_request_payload(request={"padding": ""})
        seed_size = len(canonical_json_bytes(seed))
        exact = _prepare_request_payload(
            request={"padding": "x" * (COMPUTER_EXECUTION_MAX_PREPARE_REQUEST_BYTES - seed_size)}
        )
        self.assertEqual(
            len(canonical_json_bytes(exact)),
            COMPUTER_EXECUTION_MAX_PREPARE_REQUEST_BYTES,
        )
        accepted = PrepareSupervisedComputerCommand(
            prepare_request_payload=exact,
            command_origin="local.http",
            authority_scope="scope",
        )
        self.assertEqual(
            len(canonical_json_bytes(accepted.prepare_request_payload)),
            COMPUTER_EXECUTION_MAX_PREPARE_REQUEST_BYTES,
        )

        oversized = _prepare_request_payload(
            request={
                "padding": "x" * (COMPUTER_EXECUTION_MAX_PREPARE_REQUEST_BYTES - seed_size + 1)
            }
        )
        self.assertEqual(
            len(canonical_json_bytes(oversized)),
            COMPUTER_EXECUTION_MAX_PREPARE_REQUEST_BYTES + 1,
        )
        with self.assertRaises(ValueError):
            PrepareSupervisedComputerCommand(
                prepare_request_payload=oversized,
                command_origin="local.http",
                authority_scope="scope",
            )

        with self.assertRaises(ValueError):
            PrepareSupervisedComputerCommand(
                prepare_request_payload=_prepare_request_payload(request={"wide": [None] * 40_000}),
                command_origin="local.http",
                authority_scope="scope",
            )

    def test_origin_and_authority_scope_are_exact_and_bounded(self) -> None:
        for origin in ("local.cli", "local.http"):
            command = PrepareSupervisedComputerCommand(
                prepare_request_payload=_prepare_request_payload(),
                command_origin=origin,
                authority_scope="tenant:e\u0301",
            )
            self.assertEqual(command.command_origin, origin)
            self.assertEqual(command.authority_scope, "tenant:e\u0301")

        for origin in ("plugin", "LOCAL.CLI", "", None):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                PrepareSupervisedComputerCommand(
                    prepare_request_payload=_prepare_request_payload(),
                    command_origin=origin,  # type: ignore[arg-type]
                    authority_scope="scope",
                )

        for scope in ("", " padded", "padded ", "nul\x00scope", "x" * 8_193, "\ud800"):
            with self.subTest(scope=ascii(scope[:20])), self.assertRaises(ValueError):
                PrepareSupervisedComputerCommand(
                    prepare_request_payload=_prepare_request_payload(),
                    command_origin="local.cli",
                    authority_scope=scope,
                )

        exact_utf8_boundary = "é" * 4_096
        self.assertEqual(len(exact_utf8_boundary.encode("utf-8")), 8_192)
        command = PrepareSupervisedComputerCommand(
            prepare_request_payload=_prepare_request_payload(),
            command_origin="local.cli",
            authority_scope=exact_utf8_boundary,
        )
        self.assertEqual(command.authority_scope, exact_utf8_boundary)

    def test_command_api_cannot_accept_binding_or_authority_internals(self) -> None:
        self.assertEqual(
            tuple(inspect.signature(PrepareSupervisedComputerCommand).parameters),
            ("prepare_request_payload", "command_origin", "authority_scope"),
        )
        forbidden = (
            "provider_id",
            "contract_id",
            "policy",
            "limits",
            "presenter_id",
            "challenge_token",
            "idempotency_key",
        )
        for field_name in forbidden:
            with self.subTest(field_name=field_name), self.assertRaises(TypeError):
                PrepareSupervisedComputerCommand(
                    prepare_request_payload=_prepare_request_payload(),
                    command_origin="local.cli",
                    authority_scope="scope",
                    **{field_name: "forbidden"},
                )

    def test_command_is_immutable_redacted_noncopyable_and_nonserializable(self) -> None:
        secrets = ("request-secret", "private-authority-scope", "/private/operator")
        command = PrepareSupervisedComputerCommand(
            prepare_request_payload=_prepare_request_payload(
                request={"request": secrets[0], "cwd": secrets[2]}
            ),
            command_origin="local.http",
            authority_scope=secrets[1],
        )
        representation = repr(command)
        self.assertEqual(representation, "<PrepareSupervisedComputerCommand redacted>")
        for secret in secrets:
            self.assertNotIn(secret, representation)
        self.assertFalse(hasattr(command, "__dict__"))

        with self.assertRaises(AttributeError):
            command._authority_scope = "changed"  # type: ignore[misc]
        for operation in (
            copy.copy,
            copy.deepcopy,
            pickle.dumps,
            lambda value: json.dumps(value),
        ):
            with self.subTest(operation=operation), self.assertRaises(TypeError):
                operation(command)


class PrepareSupervisedComputerCommandResultTests(unittest.TestCase):
    def test_result_state_enum_is_closed_and_exact(self) -> None:
        self.assertEqual(
            tuple((state.name, state.value) for state in PrepareSupervisedComputerCommandState),
            (
                ("PREPARED", "prepared"),
                ("COMMAND_DENIED", "command_denied"),
                ("UNAVAILABLE", "unavailable"),
                ("RESOURCE_QUARANTINED", "resource_quarantined"),
                ("APPROVED_EXISTS", "approved_exists"),
                ("ACTIVE_LIMIT_REACHED", "active_limit_reached"),
            ),
        )

    def test_only_prepared_carries_one_non_none_factory_result(self) -> None:
        prepared = _SensitivePrepareResult()
        result = PrepareSupervisedComputerCommandResult(
            state=PrepareSupervisedComputerCommandState.PREPARED,
            prepare_result=prepared,
        )
        self.assertIs(result.state, PrepareSupervisedComputerCommandState.PREPARED)
        self.assertIs(result.prepare_result, prepared)

        for state in PrepareSupervisedComputerCommandState:
            if state is PrepareSupervisedComputerCommandState.PREPARED:
                continue
            with self.subTest(state=state):
                empty = PrepareSupervisedComputerCommandResult(
                    state=state,
                    prepare_result=None,
                )
                self.assertIs(empty.state, state)
                self.assertIsNone(empty.prepare_result)
                with self.assertRaises(ValueError):
                    PrepareSupervisedComputerCommandResult(
                        state=state,
                        prepare_result=prepared,
                    )

        with self.assertRaises(ValueError):
            PrepareSupervisedComputerCommandResult(
                state=PrepareSupervisedComputerCommandState.PREPARED,
                prepare_result=None,
            )
        with self.assertRaises(ValueError):
            PrepareSupervisedComputerCommandResult(
                state="prepared",  # type: ignore[arg-type]
                prepare_result=prepared,
            )

        opaque_factory_result = object()
        neutral = PrepareSupervisedComputerCommandResult(
            state=PrepareSupervisedComputerCommandState.PREPARED,
            prepare_result=opaque_factory_result,
        )
        self.assertIs(neutral.prepare_result, opaque_factory_result)

    def test_result_is_process_local_immutable_redacted_and_nonserializable(self) -> None:
        prepared = _SensitivePrepareResult()
        result = PrepareSupervisedComputerCommandResult(
            state=PrepareSupervisedComputerCommandState.PREPARED,
            prepare_result=prepared,
        )
        representation = repr(result)
        self.assertEqual(
            representation,
            "<PrepareSupervisedComputerCommandResult redacted>",
        )
        for secret in (
            prepared.challenge_token,
            prepared.request["arguments"][0],
            prepared.request["cwd"],
            prepared.authority_scope,
        ):
            self.assertNotIn(secret, representation)
        self.assertFalse(hasattr(result, "__dict__"))

        with self.assertRaises(AttributeError):
            result._prepare_result = None  # type: ignore[misc]
        for operation in (
            copy.copy,
            copy.deepcopy,
            pickle.dumps,
            lambda value: json.dumps(value),
        ):
            with self.subTest(operation=operation), self.assertRaises(TypeError):
                operation(result)

    def test_result_constructor_has_no_additional_authority_or_routing_fields(self) -> None:
        self.assertEqual(
            tuple(inspect.signature(PrepareSupervisedComputerCommandResult).parameters),
            ("state", "prepare_result"),
        )


if __name__ == "__main__":
    unittest.main()
