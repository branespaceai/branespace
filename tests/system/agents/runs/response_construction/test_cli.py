from __future__ import annotations

import hashlib
import io
import subprocess
import sys
import unittest
from unittest.mock import patch

from branespace.app.cli.main import main, parse_args
from branespace.app.cli.sequential.sequential_agent_runs import (
    sequential_agent_run_prepare_request_from_args,
    sequential_agent_run_response_construction_selection_from_args,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

_REQUEST = "PRIVATE_SEQUENTIAL_REQUEST_NEVER_ECHOED"
_RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000501"


class _ForbiddenBinaryStdin:
    @property
    def buffer(self) -> _ForbiddenBinaryStdin:
        return self

    def read(self, _size: int) -> bytes:
        raise AssertionError("invalid selected grammar must reject before stdin")


class SequentialResponseConstructionCliGrammarTests(unittest.TestCase):
    def test_absent_selection_does_not_import_selected_v2_domain(self) -> None:
        script = f"""
import contextlib
import io
import sys
from types import SimpleNamespace
from unittest.mock import patch
from branespace.app.cli.main import main
import branespace.app.cli.sequential.sequential_agent_runs as cli
module = 'branespace.kernel.domain.agents.construction.sequential_response_construction'
runtime = 'branespace.app.cli.sequential.sequential_response_construction_runtime'
sys.modules.pop(module, None)
sys.modules.pop(runtime, None)
stdout = io.StringIO()
stderr = io.StringIO()
stdin = SimpleNamespace(buffer=io.BytesIO(b'absent-v1-request'))
with (
    patch('sys.stdin', stdin),
    contextlib.redirect_stdout(stdout),
    contextlib.redirect_stderr(stderr),
    patch.object(cli, 'invoke_local_cli_sequential_agent_run', side_effect=RuntimeError),
):
    code = main({_sequential_invoke_args()!r})
if code != 1 or stdout.getvalue() or 'unavailable' not in stderr.getvalue():
    raise SystemExit(90)
raise SystemExit(91 if module in sys.modules or runtime in sys.modules else 0)
"""

        completed = subprocess.run(
            [sys.executable, "-c", script],
            check=False,
            capture_output=True,
            text=True,
        )

        self.assertEqual(
            (completed.returncode, completed.stdout, completed.stderr),
            (0, "", ""),
        )

    def test_absent_selection_preserves_exact_v1_namespace_and_prepare_bytes(self) -> None:
        args = parse_args(_sequential_invoke_args())

        self.assertEqual(
            sorted(vars(args)),
            [
                "agent_provider_id",
                "agent_runs_command",
                "command",
                "computer_allowance",
                "computer_cwd",
                "delegation_lifetime_seconds",
                "func",
                "home",
                "memory_mode",
                "memory_observe_provider_id",
                "memory_recall_provider_id",
                "memory_scope_id",
                "model_id",
                "model_provider_id",
                "plugin_source_roots",
                "sequential_computer_predicates",
            ],
        )
        self.assertIsNone(sequential_agent_run_response_construction_selection_from_args(args))
        prepared = sequential_agent_run_prepare_request_from_args(
            args,
            request_text=_REQUEST,
            resource_reference=_RESOURCE_REFERENCE,
        )
        canonical = canonical_json_bytes(prepared.payload)
        self.assertEqual(len(canonical), 841)
        self.assertEqual(
            hashlib.sha256(canonical).hexdigest(),
            "3524cf81159ebba64361ad924bb0c544585b5d65b0a56929c6c411ea96335a3b",
        )

    def test_enable_only_is_explicit_zero_stage_v2(self) -> None:
        args = parse_args([*_sequential_invoke_args(), "--response-construction"])

        selection = sequential_agent_run_response_construction_selection_from_args(args)

        self.assertIs(args.response_construction, True)
        self.assertFalse(hasattr(args, "response_operator_provider_ids"))
        self.assertEqual(selection.operator_provider_ids, ())

    def test_ordered_repeated_provider_ids_are_preserved_including_duplicates(self) -> None:
        args = parse_args(
            [
                *_sequential_invoke_args(),
                "--response-construction",
                "--response-operator-provider-id",
                "provider.first",
                "--response-operator-provider-id",
                "provider.second",
                "--response-operator-provider-id",
                "provider.first",
            ]
        )

        selection = sequential_agent_run_response_construction_selection_from_args(args)

        self.assertEqual(
            selection.operator_provider_ids,
            ("provider.first", "provider.second", "provider.first"),
        )

    def test_unambiguous_abbreviations_are_explicit_selected_input(self) -> None:
        args = parse_args(
            [
                *_sequential_invoke_args(),
                "--response-c",
                "--response-o",
                "provider.first",
            ]
        )

        selection = sequential_agent_run_response_construction_selection_from_args(args)

        self.assertEqual(selection.operator_provider_ids, ("provider.first",))

    def test_invalid_selected_grammar_is_fixed_and_does_not_read_or_echo(self) -> None:
        attached = parse_args(
            [*_sequential_invoke_args(), "--response-construction=PRIVATE_CANARY"]
        )
        self.assertIs(attached.response_construction, False)
        self.assertNotIn("PRIVATE_CANARY", repr(vars(attached)))

        cases = (
            ["--response-operator-provider-id", "provider.without.enable"],
            ["--response-construction=PRIVATE_CANARY"],
            ["--response-c=PRIVATE_ABBREVIATED_CANARY"],
            [
                "--response-construction",
                *(
                    value
                    for ordinal in range(33)
                    for value in (
                        "--response-operator-provider-id",
                        f"provider.stage.{ordinal}",
                    )
                ),
            ],
        )
        for extra in cases:
            with self.subTest(extra=extra):
                code, stdout, stderr = _run_cli(
                    [*_sequential_invoke_args(), *extra],
                    stdin=_ForbiddenBinaryStdin(),
                )
                self.assertEqual((code, stdout), (2, ""))
                self.assertEqual(
                    stderr,
                    "Sequential agent run invocation input is invalid.\n",
                )
                self.assertNotIn("PRIVATE_", stderr)
                self.assertNotIn("provider.without.enable", stderr)

    def test_help_exposes_selected_v2_grammar(self) -> None:
        code, stdout, stderr = _run_cli(
            ["agent-runs", "sequential-invoke", "--help"],
            stdin=_ForbiddenBinaryStdin(),
        )

        self.assertEqual((code, stderr), (0, ""))
        self.assertIn("--response-construction", stdout)
        self.assertIn("--response-operator-provider-id", stdout)


def _sequential_invoke_args() -> list[str]:
    return [
        "agent-runs",
        "sequential-invoke",
        "--home",
        "/tmp/sequential-agent-run-home",
        "--plugin-source-root",
        "/tmp/sequential-agent-run-plugins",
        "--agent-provider-id",
        "ai.example.agent.sequential",
        "--model-provider-id",
        "ai.example.model.local",
        "--model-id",
        "model.example",
        "--memory-mode",
        "disabled",
        "--computer-cwd",
        "/tmp",
        "--computer-allowance",
        "3",
        "--delegation-lifetime-seconds",
        "600",
        "--exact-executable",
        "/usr/bin/printf",
        "run_delegated",
    ]


def _run_cli(argv: list[str], *, stdin: object) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with patch("sys.stdin", stdin), patch("sys.stdout", stdout), patch("sys.stderr", stderr):
        try:
            code = main(argv)
        except SystemExit as exc:
            code = int(exc.code)
    return code, stdout.getvalue(), stderr.getvalue()


if __name__ == "__main__":
    unittest.main()
