"""Closed diagnostics and exact explicit-certificate invocation."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.web_shell.windows.signing import credential_access as access


class CredentialAccessTests(unittest.TestCase):
    def test_vendor_success_is_distinct_from_an_empty_zero_exit(self):
        output = (
            "EVCS Certificate Subject Information:\n"
            "- Subject DN: CN=Example\n- Certificate Expiry: Tomorrow\n"
            "- Issuer DN: CN=Example Issuer\n"
        )
        self.assertTrue(access.summarize_response(0, output)["passed"])
        self.assertFalse(access.summarize_response(0, "")["passed"])
        self.assertFalse(access.summarize_response(1, output)["passed"])
        self.assertFalse(access.summarize_response(0, output + "Error: rejected")["passed"])

    def test_error_codes_and_human_grant_error_never_copy_vendor_values(self):
        cases = (
            ("Error: invalid_grant private-value", ["invalid_grant"]),
            (
                "Error: The provided authorization grant is invalid, expired, revoked. private-value",
                ["invalid_grant"],
            ),
            ("invalid_grant_suffix prefix_invalid_grant private-value", []),
            ("Error: Invalid credentialID parameter private-value", []),
        )
        for output, codes in cases:
            with self.subTest(output=output):
                result = access.summarize_response(0, output)
                self.assertEqual(result["oauth_error_codes"], codes)
                self.assertFalse(result["passed"])
                self.assertNotIn("private-value", json.dumps(result))

    def test_explicit_id_and_special_characters_use_direct_arguments_without_totp(self):
        values = ("user@example.invalid", 'a +/= &%" password', "selected-id")
        with (
            patch.dict(os.environ, {name: "private-secret" for name in access.SECRET_NAMES}),
            patch.object(
                subprocess, "run", return_value=subprocess.CompletedProcess([], 0, b"", b"")
            ) as run,
        ):
            access.inspect_credential(Path("java.exe"), Path("vendor"), *values)
        args, kwargs = run.call_args
        self.assertEqual(
            args[0][3:],
            [
                "credential_info",
                "-username=" + values[0],
                "-password=" + values[1],
                "-credential_id=" + values[2],
            ],
        )
        self.assertFalse(kwargs.get("shell", False))
        self.assertTrue(all(name not in kwargs["env"] for name in access.SECRET_NAMES))
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["timeout"], 60)

    def test_timeout_is_not_retried_and_does_not_disclose_arguments_or_output(self):
        error = subprocess.TimeoutExpired(["java", "private-value"], 60, b"private-value")
        with patch.object(subprocess, "run", side_effect=error) as run:
            result = access.inspect_credential(Path("java"), Path("tool"), "u", "p", "id")
        self.assertEqual(run.call_count, 1)
        self.assertEqual(result, {"passed": False, "timed_out": True})

    def test_launch_error_does_not_disclose_native_error_text(self):
        with patch.object(subprocess, "run", side_effect=OSError("private-value")):
            result = access.inspect_credential(Path("java"), Path("tool"), "u", "p", "id")
        self.assertEqual(result, {"passed": False, "tool_start_failed": True})


if __name__ == "__main__":
    unittest.main()
