"""Real startup CLI to profile-derived Memory grants on a fresh personal home."""

import asyncio
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.main import main
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.memory.operation_authority.authority_commands import (
    MemoryOperationAuthorityOutcomeUnknown,
)
from tests.integration.agents.memory_aware.test_memory_aware_agent_run_commands import _profile_plan
from tests.support.agents.memory_aware.coordination import _build_profile_fixture_with_model
from tests.support.agents.memory_aware.execution import _agent_runtime_source


class MemoryProfileCliTests(unittest.TestCase):
    def test_startup_cli_grants_and_revokes_both_roles_without_memory_or_model_calls(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            calls = root / "model-calls.log"
            joined = _build_profile_fixture_with_model(
                root,
                model_calls=calls,
                recall_count=1,
                observe_count=1,
                agent_runtime_source=_agent_runtime_source(
                    '    raise AssertionError("authority must not invoke the agent")'
                ),
            )
            try:
                home = joined.fixture.memory.app_home
                binding = joined.binding.payload
                profile = _profile_plan(joined)
                args = [
                    "--home",
                    str(home),
                    "--plugin-source-root",
                    str(joined.fixture.memory.source_root),
                    "--agent-provider-id",
                    binding["agent_provider"]["provider_id"],
                    "--model-provider-id",
                    binding["model_provider"]["provider_id"],
                    "--model-id",
                    binding["selected_model_id"],
                ]
                for role in ("recall", "observe"):
                    participant = getattr(profile, role)[0]
                    args.extend(
                        [
                            "--memory-" + role,
                            participant.provider_id,
                            participant.memory_scope_id,
                            "required" if participant.required else "optional",
                        ]
                    )
                for operation in ("grant", "grant", "revoke", "revoke"):
                    for role in ("recall", "observe"):
                        output, error = io.StringIO(), io.StringIO()
                        with redirect_stdout(output), redirect_stderr(error):
                            code = main(
                                [
                                    "agent-runs",
                                    "memory-authority",
                                    operation,
                                    *args,
                                    "--memory-role",
                                    role,
                                    "--memory-provider-id",
                                    getattr(profile, role)[0].provider_id,
                                ]
                            )
                        self.assertEqual(code, 0, output.getvalue() + error.getvalue())
                        self.assertEqual(error.getvalue(), "")
                    provider = select_core_storage(home).conversation_storage()
                    with provider.session(readonly=True) as session, session.read_snapshot():
                        from branespace.kernel.domain.governance.permissions import RiskClass
                        from branespace.kernel.domain.governance.scoped_permissions import (
                            ScopedPermissionGrantStatus,
                        )

                        expected = (
                            ScopedPermissionGrantStatus.ACTIVE
                            if operation == "grant"
                            else ScopedPermissionGrantStatus.REVOKED
                        )
                        for role in ("recall", "observe"):
                            records = session.scoped_permissions.list_current_grants(
                                caller_plugin_id=binding["agent_provider"]["provider_plugin_id"],
                                capability_name="memory." + role,
                                risk_class=RiskClass.HIGH,
                                status=expected,
                                limit=10,
                            )
                            self.assertEqual(len(records), 1)
                self.assertFalse(calls.exists())
                self.assertTrue(all(not path.exists() for path in joined.fixture.memory.call_logs))
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_postcommit_profile_change_preserves_durable_grant_and_revoke(self):
        from branespace.app.services.agents.runs.memory_aware import authority_commands as commands
        from branespace.app.services.agents.runs.memory_aware import profile_preparation
        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.domain.governance.scoped_permissions import (
            ScopedPermissionGrantStatus,
        )
        from tests.integration.agents.memory_aware.test_memory_aware_agent_run_commands import (
            _profile_authority_arguments,
        )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            joined = _build_profile_fixture_with_model(
                root,
                model_calls=root / "calls",
                recall_count=1,
                observe_count=1,
                agent_runtime_source=_agent_runtime_source(
                    '    raise AssertionError("not an invocation")'
                ),
            )
            try:
                profile = _profile_plan(joined)
                arguments = _profile_authority_arguments(joined, profile)
                owner = profile_preparation._PreparedAgentRunMemoryAwareProfile
                revalidate = owner._revalidate_for_authority
                for operation in ("grant", "revoke"):
                    checkpoints = []

                    def fail_after_commit(prepared, checkpoints=checkpoints):
                        revalidate(prepared)
                        checkpoints.append(None)
                        if len(checkpoints) == 3:
                            raise RuntimeError("private postcommit profile change")

                    with (
                        self.subTest(operation=operation),
                        patch.object(owner, "_revalidate_for_authority", fail_after_commit),
                        self.assertRaises(MemoryOperationAuthorityOutcomeUnknown),
                    ):
                        getattr(commands, operation + "_memory_aware_agent_run_recall_authority")(
                            **arguments, memory_provider_id=profile.recall[0].provider_id
                        )
                    self.assertEqual(len(checkpoints), 3)
                    provider = arguments["storage_provider"]
                    with provider.session(readonly=True) as session, session.read_snapshot():
                        records = session.scoped_permissions.list_current_grants(
                            caller_plugin_id=joined.binding.payload["agent_provider"][
                                "provider_plugin_id"
                            ],
                            capability_name="memory.recall",
                            risk_class=RiskClass.HIGH,
                            status=(
                                ScopedPermissionGrantStatus.ACTIVE
                                if operation == "grant"
                                else ScopedPermissionGrantStatus.REVOKED
                            ),
                            limit=10,
                        )
                    self.assertEqual(len(records), 1)
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_cli_preserves_unknown_outcome_without_printing_failure_details(self):
        from tests.integration.agents.memory_aware.test_cli_memory_aware_surfaces import (
            RECALL_PROVIDER_TWO,
            memory_authority_args,
        )

        target = "branespace.app.cli.main.memory_authority.{}"
        for operation in ("grant", "revoke"):
            output, error = io.StringIO(), io.StringIO()
            with (
                patch(
                    target.format(
                        operation + "_memory_aware_agent_run_recall_authority_in_foreground"
                    ),
                    side_effect=MemoryOperationAuthorityOutcomeUnknown("private driver detail"),
                ),
                redirect_stdout(output),
                redirect_stderr(error),
            ):
                code = main(
                    memory_authority_args(
                        operation=operation, role="recall", target_provider=RECALL_PROVIDER_TWO
                    )
                )
            self.assertEqual(code, 1)
            self.assertEqual(output.getvalue(), "")
            self.assertEqual(
                error.getvalue(),
                f"Memory-aware agent run authority {operation} outcome is unknown.\n",
            )
