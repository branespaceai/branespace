from __future__ import annotations

import base64
import unittest

from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_MAX_STREAM_BYTES,
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTE_REQUIRED_RISK_CLASS,
    COMPUTER_EXECUTE_RESPONSE_SCHEMA_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_PACKAGE_IDENTITY,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_PACKAGE_IDENTITY,
    COMPUTER_EXECUTE_WINDOWS_COMMAND_LINE_PROTOCOL_ID,
    ComputerExecutionContractValidationError,
    ComputerExecutionRequest,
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

    def test_request_rejects_invalid_paths_fields_and_arguments_without_value_echo(self) -> None:
        secret = "secret-token-123"
        missing_cwd = posix_request_payload()
        del missing_cwd["cwd"]
        invalid_posix = (
            ("relative executable", posix_request_payload(executable="bin/sh")),
            ("relative cwd", posix_request_payload(cwd="tmp")),
            (
                "Windows executable",
                posix_request_payload(executable="C:\\Windows\\System32\\cmd.exe"),
            ),
            ("empty", {}),
            ("missing cwd", missing_cwd),
            ("provider", posix_request_payload() | {"provider_id": "secret-provider"}),
            ("risk class", posix_request_payload() | {"risk_class": "critical"}),
            ("schema version", posix_request_payload() | {"schema_version": 2}),
            ("boolean version", posix_request_payload() | {"schema_version": True}),
            ("tuple arguments", posix_request_payload() | {"arguments": ()}),
            ("path length", posix_request_payload(executable="/" + "p" * 4_096)),
            ("path bytes", posix_request_payload(executable="/" + "é" * 2_048)),
            ("argument length", posix_request_payload(arguments=["a" * 8_193])),
            ("argument bytes", posix_request_payload(arguments=["🙂" * 2_049])),
            ("aggregate length", posix_request_payload(arguments=["a" * 8_192] * 9)),
            ("aggregate bytes", posix_request_payload(arguments=["🙂" * 2_048] * 9)),
            ("argument count", posix_request_payload(arguments=[""] * 129)),
            ("executable NUL", posix_request_payload(executable=f"/{secret}\0tail")),
            ("cwd surrogate", posix_request_payload(cwd=f"/{secret}\ud800tail")),
            ("argument NUL", posix_request_payload(arguments=[f"{secret}\0tail"])),
            ("argument surrogate", posix_request_payload(arguments=[f"{secret}\udfff"])),
        )
        invalid_windows = (
            ("bare executable", windows_request_payload(executable="cmd.exe")),
            ("drive-relative cwd", windows_request_payload(cwd="C:relative")),
            ("POSIX paths", windows_request_payload(executable="/bin/sh", cwd="/tmp")),
            ("missing drive", windows_request_payload(executable="\\rooted_without_drive")),
        )
        for validate, cases in (
            (validate_posix_computer_execution_request_payload, invalid_posix),
            (validate_windows_computer_execution_request_payload, invalid_windows),
        ):
            for case, payload in cases:
                with self.subTest(case=case):
                    with self.assertRaises(ComputerExecutionContractValidationError) as raised:
                        validate(payload)
                    self.assertNotIn(secret, str(raised.exception))
                    self.assertNotIn("secret-provider", str(raised.exception))

    def test_stream_rejects_noncanonical_base64_size_and_byte_count_drift(self) -> None:
        base = completed_response_payload(stdout=b"a")
        self.assertEqual(base["stdout"]["data_base64"], "YQ==")  # type: ignore[index]
        for field, value in (
            ("data_base64", "YQ"),
            ("data_base64", "YQ==="),
            ("data_base64", "YQ==\n"),
            ("data_base64", "YR=="),
            ("data_base64", "_w=="),
            ("byte_count", 0),
            ("byte_count", True),
            ("complete", 1),
        ):
            payload = completed_response_payload(stdout=b"a")
            payload["stdout"][field] = value  # type: ignore[index]
            with (
                self.subTest(field=field, value=value),
                self.assertRaises(ComputerExecutionContractValidationError),
            ):
                validate_posix_computer_execution_response_payload(payload)

        overflow = completed_response_payload(stdout=b"x" * (COMPUTER_EXECUTE_MAX_STREAM_BYTES + 1))
        with (
            self.subTest(case="stream overflow"),
            self.assertRaises(ComputerExecutionContractValidationError),
        ):
            validate_posix_computer_execution_response_payload(overflow)

    def test_windows_forbids_signal_while_posix_accepts_it(self) -> None:
        signal_response = completed_response_payload()
        signal_response["termination"] = {"kind": "signal", "code": 9}

        validate_posix_computer_execution_response_payload(signal_response)
        with self.assertRaises(ComputerExecutionContractValidationError):
            validate_windows_computer_execution_response_payload(signal_response)

        exit_response = completed_response_payload()
        validate_windows_computer_execution_response_payload(exit_response)

    def test_termination_and_top_level_fields_are_strict(self) -> None:
        for kind, code in (
            ("exit_code", -1),
            ("exit_code", 256),
            ("exit_code", 4_294_967_296),
            ("exit_code", True),
            ("signal", 0),
            ("signal", 128),
            ("exception", 1),
        ):
            payload = completed_response_payload()
            payload["termination"] = {"kind": kind, "code": code}
            with (
                self.subTest(kind=kind, code=code),
                self.assertRaises(ComputerExecutionContractValidationError),
            ):
                validate_posix_computer_execution_response_payload(payload)

        extra = completed_response_payload() | {"provider_id": "secret-provider"}
        with (
            self.subTest(case="extra field"),
            self.assertRaises(ComputerExecutionContractValidationError),
        ):
            validate_posix_computer_execution_response_payload(extra)

        windows_dword = completed_response_payload()
        windows_dword["termination"] = {"kind": "exit_code", "code": 4_294_967_295}
        validate_windows_computer_execution_response_payload(windows_dword)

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
