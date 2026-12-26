"""CLI request-number validation is separate from current delegation policy admission."""

from unittest.mock import patch

from branespace.app.cli.main import parse_args
from branespace.app.cli.sequential.sequential_agent_runs import (
    sequential_agent_run_prepare_request_from_args,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from tests.support.substrate.cli import LocalCliTestCase

SEQUENTIAL_RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000501"
PRIVATE_SEQUENTIAL_REQUEST = "PRIVATE_SEQUENTIAL_REQUEST_NEVER_ECHOED"


class ComputerDelegationCliBoundaryTests(LocalCliTestCase):
    def test_sequential_memory_cross_product_and_bounds_fail_closed(self) -> None:
        bound = parse_args(
            [
                *self.sequential_invoke_args(
                    memory_mode="bound",
                    computer_allowance="17",
                    delegation_lifetime="3601",
                ),
                "--memory-recall-provider-id",
                "memory.recall",
                "--memory-observe-provider-id",
                "memory.observe",
                "--memory-scope-id",
                "memory.scope",
            ]
        )
        bound_payload = sequential_agent_run_prepare_request_from_args(
            bound,
            request_text=PRIVATE_SEQUENTIAL_REQUEST,
            resource_reference=SEQUENTIAL_RESOURCE_REFERENCE,
        ).payload
        self.assertEqual(bound_payload["memory_mode"], "bound")
        self.assertEqual(bound_payload["memory_recall_provider_id"], "memory.recall")
        self.assertEqual(bound_payload["memory_observe_provider_id"], "memory.observe")
        self.assertEqual(bound_payload["memory_scope_id"], "memory.scope")
        self.assertEqual(bound_payload["computer_allowance"], 17)
        self.assertEqual(bound_payload["delegation_lifetime_seconds"], 3601)

        exact_limit = sequential_agent_run_prepare_request_from_args(
            parse_args(
                self.sequential_invoke_args(
                    computer_allowance=str(MAX_EXACT_INTEGER),
                    delegation_lifetime=str(MAX_EXACT_INTEGER),
                )
            ),
            request_text=PRIVATE_SEQUENTIAL_REQUEST,
            resource_reference=SEQUENTIAL_RESOURCE_REFERENCE,
        ).payload
        self.assertEqual(exact_limit["computer_allowance"], MAX_EXACT_INTEGER)
        self.assertEqual(exact_limit["delegation_lifetime_seconds"], MAX_EXACT_INTEGER)

        invalid_cases = (
            [*self.sequential_invoke_args(), "--memory-recall-provider-id", "memory.recall"],
            [
                *self.sequential_invoke_args(memory_mode="bound"),
                "--memory-recall-provider-id",
                "memory.recall",
                "--memory-observe-provider-id",
                "memory.observe",
            ],
            [*self.sequential_invoke_args(computer_allowance="0")],
            [*self.sequential_invoke_args(computer_allowance=str(MAX_EXACT_INTEGER + 1))],
            [*self.sequential_invoke_args(delegation_lifetime="0")],
            [*self.sequential_invoke_args(delegation_lifetime=str(MAX_EXACT_INTEGER + 1))],
            [*self.sequential_invoke_args(), "--exact-executable", "/bin/id", "sometimes"],
        )
        for argv in invalid_cases:
            with self.subTest(argv=argv):
                args = parse_args(argv)
                with self.assertRaises(ValueError):
                    sequential_agent_run_prepare_request_from_args(
                        args,
                        request_text=PRIVATE_SEQUENTIAL_REQUEST,
                        resource_reference=SEQUENTIAL_RESOURCE_REFERENCE,
                    )

        no_predicate_args = parse_args(self.sequential_invoke_args(include_predicate=False))
        with self.assertRaises(ValueError):
            sequential_agent_run_prepare_request_from_args(
                no_predicate_args,
                request_text=PRIVATE_SEQUENTIAL_REQUEST,
                resource_reference=SEQUENTIAL_RESOURCE_REFERENCE,
            )

        too_many_predicates = self.sequential_invoke_args(include_predicate=False)
        for ordinal in range(17):
            too_many_predicates.extend(
                ["--exact-executable", f"/bin/tool-{ordinal}", "run_delegated"]
            )
        with self.assertRaises(ValueError):
            sequential_agent_run_prepare_request_from_args(
                parse_args(too_many_predicates),
                request_text=PRIVATE_SEQUENTIAL_REQUEST,
                resource_reference=SEQUENTIAL_RESOURCE_REFERENCE,
            )

    def test_function_tool_cli_validates_exact_limits_before_mounting_runtime(self):
        module = "branespace.app.cli.sequential.function_tool_run"
        home = self.enterContext(self.initialized_cli_home())
        limits = {"computer_allowance": "17", "delegation_lifetime_seconds": "3601"}
        candidates = [(limits, True), (dict.fromkeys(limits, str(MAX_EXACT_INTEGER)), True)]
        for key in limits:
            candidates.extend(
                ({**limits, key: value}, False)
                for value in ("0", "-1", "1.5", "true", str(MAX_EXACT_INTEGER + 1))
            )
        for values, valid in candidates:
            with (
                self.subTest(values=values),
                patch(module + "._read_bounded_utf8_stdin", return_value="A test prompt") as read,
                patch(module + ".load_and_mount_plugin_runtime", side_effect=RuntimeError) as mount,
            ):
                # Stop at the first runtime boundary: this tests input admission without effects.
                code, _, _ = self.run_cli(
                    [
                        "agent-sessions",
                        "run-tools",
                        SEQUENTIAL_RESOURCE_REFERENCE,
                        "--home",
                        str(home),
                        "--preset-id",
                        "preset_" + "a" * 32,
                        "--preset-revision",
                        "rev_" + "a" * 32,
                        "--idempotency-key",
                        "test-computer-policy-limits",
                        "--computer-allowance",
                        values["computer_allowance"],
                        "--delegation-lifetime-seconds",
                        values["delegation_lifetime_seconds"],
                        "--exact-executable",
                        "/bin/printf",
                        "per_operation",
                    ]
                )
                self.assertEqual(code, 1)
                read.assert_called_once_with()
                self.assertEqual(mount.call_count, int(valid))

    def sequential_invoke_args(
        self,
        *,
        memory_mode: str = "disabled",
        computer_allowance: str = "3",
        delegation_lifetime: str = "600",
        include_predicate: bool = True,
    ) -> list[str]:
        arguments = [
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
            memory_mode,
            "--computer-cwd",
            "/tmp",
            "--computer-allowance",
            computer_allowance,
            "--delegation-lifetime-seconds",
            delegation_lifetime,
        ]
        if include_predicate:
            arguments.extend(["--exact-executable", "/usr/bin/printf", "run_delegated"])
        return arguments
