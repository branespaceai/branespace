from __future__ import annotations

import base64
import unittest

from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_MAX_STREAM_BYTES,
    COMPUTER_EXECUTE_MAX_WINDOWS_COMMAND_LINE_UTF16_CODE_UNITS,
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTE_REQUIRED_RISK_CLASS,
    COMPUTER_EXECUTE_RESPONSE_SCHEMA_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_PACKAGE_IDENTITY,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_PACKAGE_IDENTITY,
    COMPUTER_EXECUTE_WINDOWS_COMMAND_LINE_PROTOCOL_ID,
    ComputerExecutionContractValidationError,
    ComputerExecutionRequest,
    ComputerExecutionResponse,
    render_windows_msvcrt_command_line,
    validate_posix_computer_execution_request_payload,
    validate_posix_computer_execution_response_payload,
    validate_windows_computer_execution_request_payload,
    validate_windows_computer_execution_response_payload,
)
from branespace.kernel.domain.governance.permissions import RiskClass


def posix_request_payload(
    *,
    executable: str = "/bin/sh",
    arguments: list[str] | None = None,
    cwd: str = "/tmp",
) -> dict[str, object]:
    return {
        "schema_version": 1,
        "executable": executable,
        "arguments": [] if arguments is None else arguments,
        "cwd": cwd,
    }


def windows_request_payload(
    *,
    executable: str = "C:\\Windows\\System32\\cmd.exe",
    arguments: list[str] | None = None,
    cwd: str = "C:\\Users\\person",
) -> dict[str, object]:
    return {
        "schema_version": 1,
        "executable": executable,
        "arguments": [] if arguments is None else arguments,
        "cwd": cwd,
    }


def stream_payload(data: bytes = b"", *, complete: bool = True) -> dict[str, object]:
    return {
        "data_base64": base64.b64encode(data).decode("ascii"),
        "byte_count": len(data),
        "complete": complete,
    }


def completed_response_payload(
    *,
    stdout: bytes = b"done\n",
    stderr: bytes = b"",
) -> dict[str, object]:
    return {
        "schema_version": 1,
        "outcome": "completed",
        "termination": {"kind": "exit_code", "code": 0},
        "stdout": stream_payload(stdout),
        "stderr": stream_payload(stderr),
    }


class ComputerResourceContractTests(unittest.TestCase):
    def test_exact_package_identity_and_risk_constants(self) -> None:
        self.assertEqual(COMPUTER_EXECUTE_CAPABILITY_NAME, "computer.execute")
        self.assertEqual(
            COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
            "ai.branespace.core.computer_resources",
        )
        self.assertEqual(
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_PACKAGE_IDENTITY,
            (
                "ai.branespace.core.computer_resources",
                "computer.execute.trusted_host.posix_argv.v1",
            ),
        )
        self.assertEqual(
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_PACKAGE_IDENTITY,
            (
                "ai.branespace.core.computer_resources",
                "computer.execute.trusted_host.windows_create_process.v1",
            ),
        )
        self.assertEqual(
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
            "sha256:5f3e7cc852e6b57e0b670d3bb3b52aaac0d50364a1ef3c06c7618f07617c267c",
        )
        self.assertEqual(
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
            "sha256:fe203dd7519ca4a26a861f6bfbe87d69a69d6a602e5afee5e232d135290d531b",
        )
        self.assertEqual(
            COMPUTER_EXECUTE_REQUEST_SCHEMA_ID, "computer.execute.request.trusted_host.v1"
        )
        self.assertEqual(
            COMPUTER_EXECUTE_RESPONSE_SCHEMA_ID,
            "computer.execute.response.trusted_host.v1",
        )
        self.assertEqual(
            COMPUTER_EXECUTE_WINDOWS_COMMAND_LINE_PROTOCOL_ID,
            "computer.execute.windows_command_line.msvcrt.v1",
        )
        self.assertIs(COMPUTER_EXECUTE_REQUIRED_RISK_CLASS, RiskClass.CRITICAL)

    def test_posix_request_accepts_literal_arguments_and_is_immutable(self) -> None:
        payload = posix_request_payload(
            arguments=["-c", "printf '%s' \"$HOME\"", "", " padded "],
        )

        request = ComputerExecutionRequest.from_payload(
            payload,
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )
        payload["executable"] = "/changed"
        payload["arguments"][0] = "changed"  # type: ignore[index]

        self.assertEqual(request.executable, "/bin/sh")
        self.assertEqual(
            request.arguments,
            ("-c", "printf '%s' \"$HOME\"", "", " padded "),
        )
        self.assertEqual(request.cwd, "/tmp")
        self.assertEqual(
            frozenset(request.payload),
            frozenset(("schema_version", "executable", "arguments", "cwd")),
        )
        with self.assertRaises(TypeError):
            request.payload["cwd"] = "/changed"
        with self.assertRaises(TypeError):
            request.payload["arguments"][0] = "changed"

    def test_windows_request_accepts_drive_and_unc_absolute_paths(self) -> None:
        drive_request = ComputerExecutionRequest.from_payload(
            windows_request_payload(arguments=["/d", "/c", "echo", "hello world"]),
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
        )
        unc_request = ComputerExecutionRequest.from_payload(
            windows_request_payload(
                executable="\\\\server\\share\\tools\\runner.exe",
                cwd="\\\\server\\share\\workspace",
            ),
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
        )

        self.assertEqual(drive_request.arguments[-1], "hello world")
        self.assertTrue(unc_request.executable.startswith("\\\\server"))

    def test_platform_specific_request_validation_fails_closed(self) -> None:
        invalid_posix = (
            posix_request_payload(executable="bin/sh"),
            posix_request_payload(cwd="tmp"),
            posix_request_payload(executable="C:\\Windows\\System32\\cmd.exe"),
        )
        invalid_windows = (
            windows_request_payload(executable="cmd.exe"),
            windows_request_payload(cwd="C:relative"),
            windows_request_payload(executable="/bin/sh", cwd="/tmp"),
            windows_request_payload(executable="\\rooted_without_drive"),
        )

        for payload in invalid_posix:
            with (
                self.subTest(platform="posix", payload=payload),
                self.assertRaises(ComputerExecutionContractValidationError),
            ):
                validate_posix_computer_execution_request_payload(payload)
        for payload in invalid_windows:
            with (
                self.subTest(platform="windows", payload=payload),
                self.assertRaises(ComputerExecutionContractValidationError),
            ):
                validate_windows_computer_execution_request_payload(payload)

    def test_request_fields_are_exact_and_schema_version_is_strict(self) -> None:
        base = posix_request_payload()
        invalid = (
            {},
            {key: value for key, value in base.items() if key != "cwd"},
            {**base, "provider_id": "secret-provider"},
            {**base, "risk_class": "critical"},
            {**base, "schema_version": 2},
            {**base, "schema_version": True},
            {**base, "arguments": ()},
        )

        for index, payload in enumerate(invalid):
            with (
                self.subTest(case=index),
                self.assertRaises(ComputerExecutionContractValidationError),
            ):
                validate_posix_computer_execution_request_payload(payload)

    def test_request_accepts_exact_path_argument_and_aggregate_bounds(self) -> None:
        exact_path = "/" + ("p" * 4_095)
        exact_argument = "a" * 8_192
        exact_aggregate = [exact_argument for _ in range(8)]

        path_request = validate_posix_computer_execution_request_payload(
            posix_request_payload(executable=exact_path, cwd=exact_path),
        )
        argument_request = validate_posix_computer_execution_request_payload(
            posix_request_payload(arguments=exact_aggregate),
        )
        cardinality_request = validate_posix_computer_execution_request_payload(
            posix_request_payload(arguments=["" for _ in range(128)]),
        )

        self.assertEqual(len(path_request["executable"]), 4_096)
        self.assertEqual(len(argument_request["arguments"]), 8)
        self.assertEqual(len(cardinality_request["arguments"]), 128)

    def test_request_rejects_scalar_utf8_individual_and_aggregate_overflow(self) -> None:
        invalid = (
            posix_request_payload(executable="/" + ("p" * 4_096)),
            posix_request_payload(executable="/" + ("é" * 2_048)),
            posix_request_payload(arguments=["a" * 8_193]),
            posix_request_payload(arguments=["🙂" * 2_049]),
            posix_request_payload(arguments=["a" * 8_192 for _ in range(9)]),
            posix_request_payload(arguments=["🙂" * 2_048 for _ in range(9)]),
            posix_request_payload(arguments=["" for _ in range(129)]),
        )

        for index, payload in enumerate(invalid):
            with (
                self.subTest(case=index),
                self.assertRaises(ComputerExecutionContractValidationError),
            ):
                validate_posix_computer_execution_request_payload(payload)

    def test_request_rejects_nul_and_lone_surrogates_without_value_echo(self) -> None:
        secret = "secret-token-123"
        invalid = (
            posix_request_payload(executable=f"/{secret}\0tail"),
            posix_request_payload(cwd=f"/{secret}\ud800tail"),
            posix_request_payload(arguments=[f"{secret}\0tail"]),
            posix_request_payload(arguments=[f"{secret}\udfff"]),
        )

        for index, payload in enumerate(invalid):
            with self.subTest(case=index):
                with self.assertRaises(ComputerExecutionContractValidationError) as raised:
                    validate_posix_computer_execution_request_payload(payload)
                self.assertNotIn(secret, str(raised.exception))

    def test_completed_response_is_binary_safe_and_immutable(self) -> None:
        payload = completed_response_payload(stdout=b"\x00\xffbinary", stderr=b"\x80")

        response = ComputerExecutionResponse.from_payload(
            payload,
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )
        payload["stdout"]["data_base64"] = ""  # type: ignore[index]

        self.assertEqual(response.outcome, "completed")
        self.assertEqual(response.stdout_bytes, b"\x00\xffbinary")
        self.assertEqual(response.stderr_bytes, b"\x80")
        with self.assertRaises(TypeError):
            response.payload["outcome"] = "cancelled"
        with self.assertRaises(TypeError):
            response.payload["stdout"]["complete"] = False

    def test_stream_accepts_exact_retained_byte_limit(self) -> None:
        maximum = b"x" * COMPUTER_EXECUTE_MAX_STREAM_BYTES
        response = validate_posix_computer_execution_response_payload(
            completed_response_payload(stdout=maximum),
        )

        self.assertEqual(response["stdout"]["byte_count"], COMPUTER_EXECUTE_MAX_STREAM_BYTES)

    def test_stream_rejects_noncanonical_base64_size_and_byte_count_drift(self) -> None:
        base = completed_response_payload(stdout=b"a")
        invalid_base64 = ("YQ", "YQ===", "YQ==\n", "YR==", "_w==")
        invalid: list[dict[str, object]] = []
        for value in invalid_base64:
            payload = completed_response_payload(stdout=b"a")
            payload["stdout"]["data_base64"] = value  # type: ignore[index]
            invalid.append(payload)
        mismatched_count = completed_response_payload(stdout=b"a")
        mismatched_count["stdout"]["byte_count"] = 0  # type: ignore[index]
        invalid.append(mismatched_count)
        bool_count = completed_response_payload(stdout=b"a")
        bool_count["stdout"]["byte_count"] = True  # type: ignore[index]
        invalid.append(bool_count)
        overflow = completed_response_payload(
            stdout=b"x" * (COMPUTER_EXECUTE_MAX_STREAM_BYTES + 1),
        )
        invalid.append(overflow)
        invalid_complete = completed_response_payload(stdout=b"a")
        invalid_complete["stdout"]["complete"] = 1  # type: ignore[index]
        invalid.append(invalid_complete)

        self.assertEqual(base["stdout"]["data_base64"], "YQ==")  # type: ignore[index]
        for index, payload in enumerate(invalid):
            with (
                self.subTest(case=index),
                self.assertRaises(ComputerExecutionContractValidationError),
            ):
                validate_posix_computer_execution_response_payload(payload)

    def test_response_outcome_cross_field_matrix(self) -> None:
        valid = (
            completed_response_payload(),
            {"schema_version": 1, "outcome": "launch_failed"},
            {"schema_version": 1, "outcome": "cancelled"},
            {
                "schema_version": 1,
                "outcome": "deadline_exceeded",
                "termination": {"kind": "signal", "code": 9},
                "stdout": stream_payload(b"partial", complete=False),
                "stderr": stream_payload(),
            },
            {
                "schema_version": 1,
                "outcome": "output_limit_exceeded",
                "termination": {"kind": "signal", "code": 9},
                "stdout": stream_payload(b"retained", complete=False),
                "stderr": stream_payload(),
            },
        )
        for payload in valid:
            with self.subTest(outcome=payload["outcome"]):
                validate_posix_computer_execution_response_payload(payload)

        invalid = (
            {"schema_version": 1, "outcome": "completed"},
            {
                **completed_response_payload(),
                "stdout": stream_payload(b"partial", complete=False),
            },
            {
                "schema_version": 1,
                "outcome": "launch_failed",
                "termination": {"kind": "exit_code", "code": 1},
            },
            {
                "schema_version": 1,
                "outcome": "launch_failed",
                "stdout": stream_payload(),
                "stderr": stream_payload(),
            },
            {
                "schema_version": 1,
                "outcome": "output_limit_exceeded",
            },
            {
                "schema_version": 1,
                "outcome": "output_limit_exceeded",
                "stdout": stream_payload(),
                "stderr": stream_payload(),
            },
            {
                "schema_version": 1,
                "outcome": "cancelled",
                "termination": {"kind": "signal", "code": 15},
                "stdout": stream_payload(),
            },
            {
                "schema_version": 1,
                "outcome": "deadline_exceeded",
                "termination": {"kind": "signal", "code": 9},
            },
            {"schema_version": 1, "outcome": "outcome_unknown"},
        )
        for index, payload in enumerate(invalid):
            with (
                self.subTest(case=index),
                self.assertRaises(ComputerExecutionContractValidationError),
            ):
                validate_posix_computer_execution_response_payload(payload)

    def test_windows_forbids_signal_while_posix_accepts_it(self) -> None:
        signal_response = completed_response_payload()
        signal_response["termination"] = {"kind": "signal", "code": 9}

        validate_posix_computer_execution_response_payload(signal_response)
        with self.assertRaises(ComputerExecutionContractValidationError):
            validate_windows_computer_execution_response_payload(signal_response)

        exit_response = completed_response_payload()
        validate_windows_computer_execution_response_payload(exit_response)

    def test_termination_and_top_level_fields_are_strict(self) -> None:
        invalid = []
        for code in (-1, 256, 4_294_967_296, True):
            payload = completed_response_payload()
            payload["termination"] = {"kind": "exit_code", "code": code}
            invalid.append(payload)
        signal_zero = completed_response_payload()
        signal_zero["termination"] = {"kind": "signal", "code": 0}
        invalid.append(signal_zero)
        signal_overflow = completed_response_payload()
        signal_overflow["termination"] = {"kind": "signal", "code": 128}
        invalid.append(signal_overflow)
        wrong_kind = completed_response_payload()
        wrong_kind["termination"] = {"kind": "exception", "code": 1}
        invalid.append(wrong_kind)
        extra = completed_response_payload()
        extra["provider_id"] = "secret-provider"
        invalid.append(extra)

        for index, payload in enumerate(invalid):
            with (
                self.subTest(case=index),
                self.assertRaises(ComputerExecutionContractValidationError),
            ):
                validate_posix_computer_execution_response_payload(payload)

        windows_dword = completed_response_payload()
        windows_dword["termination"] = {"kind": "exit_code", "code": 4_294_967_295}
        validate_windows_computer_execution_response_payload(windows_dword)

    def test_windows_msvcrt_command_line_renderer_matches_golden_vectors(self) -> None:
        vectors = (
            (
                windows_request_payload(executable="C:\\tools\\runner.exe"),
                "C:\\tools\\runner.exe",
            ),
            (
                windows_request_payload(
                    executable="C:\\Program Files\\runner.exe",
                    arguments=["", "plain", "hello world"],
                ),
                '"C:\\Program Files\\runner.exe" "" plain "hello world"',
            ),
            (
                windows_request_payload(arguments=['a"b']),
                'C:\\Windows\\System32\\cmd.exe a\\"b',
            ),
            (
                windows_request_payload(arguments=['a\\"b']),
                'C:\\Windows\\System32\\cmd.exe a\\\\\\"b',
            ),
            (
                windows_request_payload(arguments=["C:\\path with space\\"]),
                'C:\\Windows\\System32\\cmd.exe "C:\\path with space\\\\"',
            ),
            (
                windows_request_payload(arguments=["\t", "a\tb"]),
                'C:\\Windows\\System32\\cmd.exe "\t" "a\tb"',
            ),
            (
                windows_request_payload(arguments=["\\", "\\\\"]),
                "C:\\Windows\\System32\\cmd.exe \\ \\\\",
            ),
        )

        for payload, expected in vectors:
            with self.subTest(payload=payload):
                request = ComputerExecutionRequest.from_payload(
                    payload,
                    contract_id=(COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID),
                )
                self.assertEqual(
                    render_windows_msvcrt_command_line(
                        request,
                        maximum_utf16_code_units=32_767,
                    ),
                    expected,
                )

    def test_windows_renderer_enforces_utf16_and_universal_bounds(self) -> None:
        non_bmp_request = ComputerExecutionRequest.from_payload(
            windows_request_payload(executable="C:\\x.exe", arguments=["🙂"]),
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
        )
        non_bmp_expected = "C:\\x.exe 🙂"
        non_bmp_units_with_nul = len(non_bmp_expected.encode("utf-16-le")) // 2 + 1

        self.assertEqual(non_bmp_units_with_nul, 12)
        self.assertEqual(
            render_windows_msvcrt_command_line(
                non_bmp_request,
                maximum_utf16_code_units=non_bmp_units_with_nul,
            ),
            non_bmp_expected,
        )
        with self.assertRaises(ComputerExecutionContractValidationError):
            render_windows_msvcrt_command_line(
                non_bmp_request,
                maximum_utf16_code_units=non_bmp_units_with_nul - 1,
            )

        exact_maximum_request = ComputerExecutionRequest.from_payload(
            windows_request_payload(
                executable="C:\\x.exe",
                arguments=["a" * 8_192, "b" * 8_192, "c" * 8_192, "d" * 8_178],
            ),
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
        )
        exact_maximum = render_windows_msvcrt_command_line(
            exact_maximum_request,
            maximum_utf16_code_units=(COMPUTER_EXECUTE_MAX_WINDOWS_COMMAND_LINE_UTF16_CODE_UNITS),
        )
        self.assertEqual(
            len(exact_maximum.encode("utf-16-le")) // 2 + 1,
            COMPUTER_EXECUTE_MAX_WINDOWS_COMMAND_LINE_UTF16_CODE_UNITS,
        )
        with self.assertRaises(ComputerExecutionContractValidationError):
            render_windows_msvcrt_command_line(
                exact_maximum_request,
                maximum_utf16_code_units=(
                    COMPUTER_EXECUTE_MAX_WINDOWS_COMMAND_LINE_UTF16_CODE_UNITS - 1
                ),
            )

        for invalid_limit in (0, 32_768, True):
            with (
                self.subTest(invalid_limit=invalid_limit),
                self.assertRaises(ComputerExecutionContractValidationError),
            ):
                render_windows_msvcrt_command_line(
                    non_bmp_request,
                    maximum_utf16_code_units=invalid_limit,
                )

    def test_windows_renderer_rejects_posix_contract_and_raw_values(self) -> None:
        posix_request = ComputerExecutionRequest.from_payload(
            posix_request_payload(),
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )

        with self.assertRaises(ComputerExecutionContractValidationError):
            render_windows_msvcrt_command_line(
                posix_request,
                maximum_utf16_code_units=32_767,
            )
        with self.assertRaises(ComputerExecutionContractValidationError):
            render_windows_msvcrt_command_line(
                windows_request_payload(),  # type: ignore[arg-type]
                maximum_utf16_code_units=32_767,
            )

    def test_unknown_contract_is_rejected_and_provider_values_are_not_echoed(self) -> None:
        with self.assertRaises(ComputerExecutionContractValidationError):
            ComputerExecutionRequest.from_payload(
                posix_request_payload(),
                contract_id="computer.execute.trusted_host.future.v2",
            )

        payload = completed_response_payload()
        payload["stdout"]["data_base64"] = "secret-token-123"  # type: ignore[index]
        with self.assertRaises(ComputerExecutionContractValidationError) as raised:
            validate_posix_computer_execution_response_payload(payload)
        self.assertNotIn("secret-token-123", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
