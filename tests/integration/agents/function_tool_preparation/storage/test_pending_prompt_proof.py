"""Fresh approval exits reject local and separate-process grant revocation."""

import multiprocessing
import os
import shutil
import sys
import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.preparation import owner as owners
from branespace.app.services.agents.runs.sequential.preparation.session import diagnostics
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.context import function_tool_context as context
from branespace.app.services.agents.sessions.runtime import function_tool_web as web
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.computer_executions.custody.gates import ComputerExecutionProcessGates
from branespace.app.services.governance.connections.catalog import saved_observations
from branespace.app.services.governance.connections.catalog.outcomes import (
    RemoteCatalogReadinessExpired,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_approval.worker import test_remote_worker as worker
from tests.integration.agents.function_tool_preparation.storage import test_intake, test_profile
from tests.integration.agents.function_tool_preparation.storage.fixture import ProfileFixture
from tests.integration.agents.function_tools.remote_storage.fixture import RemoteExecutionFixture
from tests.integration.agents.function_tools.remote_storage.test_launch import (
    _CONFIRM,
    SelectedRemoteLaunchContract,
)
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)
from tests.integration.governance.channels.test_run_start import SelectedRemoteTurnContract
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.extensions.mcp_gateway import fault_server, reply
from tests.support.substrate.database import process_destination
from tools.repository.repository_paths import REPOSITORY_ROOT


def _revoke_in_process(kind, coordinates, grant, results):
    provider = resources = None
    try:
        if ".sqlserver." in kind.__module__:
            from branespace.data_layer.sqlserver.transactions.ownership import (
                SQLServerRuntimeConnections,
            )

            resources = SQLServerRuntimeConnections(coordinates["destination"])
            coordinates["connections"] = resources
        provider = kind(**coordinates)
        with provider.session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions, events=session.events, transactions=session
            ).revoke(**grant)
        results.put(None)
    except BaseException as error:
        results.put(type(error).__name__)
    finally:
        if resources is not None:
            resources.close()
        if provider is not None and hasattr(provider, "close"):
            provider.close()


class PendingPromptProofContract(RemoteExecutionFixture):
    authority = SelectedRemoteLaunchContract.authority
    command = SelectedRemoteLaunchContract.command
    arrange_intake = SelectedRemoteLaunchContract.arrange_intake
    prepare_context = SelectedRemoteLaunchContract.prepare_context
    prepare_owner = SelectedRemoteLaunchContract.prepare_owner
    setup_launch = SelectedRemoteLaunchContract.setup_launch
    prepare = SelectedRemoteLaunchContract.prepare
    consume = SelectedRemoteLaunchContract.consume
    launch_remote = SelectedRemoteLaunchContract.launch_remote
    submit = SelectedRemoteTurnContract.submit

    def arrange_channel(self):
        with patch.object(self, "prepare", lambda: ProfileFixture.prepare(self)):
            SelectedRemoteTurnContract.arrange_channel(self)
        self.addCleanup(self.sessions.close)
        self.sessions._execution_storage = replace(
            self.sessions._execution,
            expected_history=self.profile.agent.generation._publication_metadata.history,
        )

    def test_remote_intake_with_history_pin_commits_route_and_turn_once(self):
        SelectedRemoteTurnContract.test_selected_remote_turn_and_receipt_commit_and_deduplicate(
            self
        )

    def test_remote_intake_with_history_pin_rolls_back_with_its_turn(self):
        SelectedRemoteTurnContract.test_selected_remote_acceptance_failure_rolls_back_receipt_and_turn(
            self
        )

    def test_remote_cancellation_with_history_pin_commits_once(self):
        self.arrange_channel()
        _, claimed = self.submit()
        arguments = dict(
            session_id=claimed.conversation_id,
            turn_id=claimed.turn_id,
            command_origin="local.cli",
            authority_scope="test:remote-cancel",
            idempotency_key="remote-cancel",
        )
        cancelled = self.sessions.cancel_turn(**arguments)
        self.assertFalse(cancelled.duplicate)
        self.assertEqual(cancelled.turn.state, "cancellation_requested")
        repeated = self.sessions.cancel_turn(**arguments)
        self.assertTrue(repeated.duplicate)
        self.assertEqual(repeated.turn.latest_event_sequence, cancelled.turn.latest_event_sequence)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(
                storage.turns.get(claimed.turn_id).state.value, "cancellation_requested"
            )

    def test_remote_recovery_with_history_pin_preserves_unknown_outcome(self):
        self.arrange_channel()
        _, claimed = self.submit()
        result = self.sessions.reconcile_interrupted_turns()
        self.assertEqual(result.outcome_unknown_turn_ids, (claimed.turn_id,))
        self.assertEqual(self.sessions.reconcile_interrupted_turns().outcome_unknown_turn_ids, ())
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.turns.get(claimed.turn_id).state.value, "outcome_unknown")
        self.assertFalse(self.source.requests())

    def authorized_web_roles(self):
        prepare = test_intake.prepare_function_tool_web_roles
        with patch.object(
            test_intake,
            "prepare_function_tool_web_roles",
            lambda **values: prepare(**values, remote_catalog=self.discovery),
        ):
            roles, registry = test_intake.IntakeContract.web_roles(self)
        grants = FunctionToolProfileAuthority(profile=roles.profile, computer=roles.computer)
        self.addCleanup(grants.close)
        grants.authorize_all(**(self.command(grants.inspect()) | {"command_origin": "local.http"}))
        return roles, registry

    def test_second_web_start_after_mcp_turn_and_history_discard(self):
        """Late history acquisition inside approval must remain read-only.

        Real local intake, MCP dispatch, model completion and publication build
        the previous turn. Discarding prompt-only reuse selects the conservative
        fresh path; no permission decision or storage validator is replaced.
        """
        self.arrange_profile()
        binding = self.profile.record.document.function_tool_bindings.bindings[0]
        self.source.set_response(
            {
                "schema_version": 1,
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": binding.definition.payload["tool_alias"],
                    "arguments_json": '{"message":"synthetic request"}',
                },
            }
        )

        def behavior(body, _headers):
            self.assertEqual(body["method"], "tools/call")
            self.source.set_response(worker.FINAL)
            return reply(body, {"content": [{"type": "text", "text": "Synthetic MCP result."}]})

        custody = self.consume()
        with patch(_CONFIRM, return_value=True), fault_server(self.http, behavior) as seen:
            first = execute_function_tool_cli_turn(custody)
        self.assertEqual(first.state.value, "completed")
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(self.source.requests()), 2)
        self.intake = self.intake | {
            "idempotency_key": str(uuid4()),
            "text_blocks": ("Read the same MCP server again.",),
        }
        roles, _ = self.authorized_web_roles()
        _, self.turn = test_intake.IntakeContract.submit_web(self, roles)
        self.prepared = test_intake.IntakeContract.prepare_web_context(
            self, roles, self.turn, per_operation=True
        )
        owner = owners.prepare_function_tool_web_initial_run(self.prepared)
        self.addCleanup(owner.close)
        roles._observations.discard_prompt_facts()
        result = owner.consume_web_without_effect_delegation()
        if result.custody is not None:
            self.addCleanup(result.custody.close)
        self.assertEqual(result.state.value, "initialized")
        self.assertIsNone(result.failure_code)
        # Initial consumption publishes custody, not a new model/tool effect.
        self.assertEqual(len(self.source.requests()), 2)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(len(reader.runtime.list_jobs()), 2)
            self.assertIsNotNone(reader.turns.get(self.turn.turn_id).run_id)
            self.assertEqual(reader.turns.get(first.turn_id).state.value, "completed")

    def observe_refresh(self, run):
        from branespace.data_layer.common.agent_custody.tool_invocations.pending_inputs import (
            _PendingReviewInputs,
        )

        code, scopes = _PendingReviewInputs.__init__.__code__, []

        def observe(frame, event, _):
            if event == "call" and frame.f_code is code:
                scopes.append(frame.f_locals["phase"].scope)

        self.assertIsNone(sys.getprofile())
        try:
            sys.setprofile(observe)
            run()
        finally:
            sys.setprofile(None)
        if self.engine in ("sqlite", "postgresql", "oracle"):
            self.assertIn(
                None, scopes, "The independent read-only refresh used its bounded program."
            )

    def test_local_revocation_after_refresh_refuses_tool_dispatch(self):
        self.observe_refresh(
            lambda: (
                SelectedRemoteLaunchContract.test_decision_observes_revocation_after_human_reentry_without_dispatch(
                    self
                )
            )
        )

    def test_other_process_revocation_after_refresh_refuses_tool_dispatch(self):
        def revoke(_review):
            self.source.set_response(worker.FINAL)
            provider = self.reopen()
            authority = self.profile.remote_tools[0].authority_scope
            coordinates = dict(
                expected_revision=provider.expected_revision,
                expected_history=self.profile.agent.generation._publication_metadata.history,
            )
            if self.engine == "sqlite":
                coordinates.update(path=provider.path, expected_identity=provider.expected_identity)
            else:
                coordinates.update(
                    destination=provider.destination, expected_store_id=provider.expected_store_id
                )
            grant = dict(
                caller_plugin_id=self.profile.agent.caller_activation.plugin_id,
                capability_name="mcp.tool.invoke",
                risk_class="critical",
                authority_scope_schema_id=authority.schema_id,
                authority_scope_digest=authority.digest,
                actor_id="fixture.operator",
            )
            process = multiprocessing.get_context("spawn")
            results = process.Queue()
            if self.engine == "sqlite":
                child = process.Process(
                    target=_revoke_in_process, args=(type(provider), coordinates, grant, results)
                )
                child.start()
            else:
                with process_destination(provider.destination) as destination:
                    child = process.Process(
                        target=_revoke_in_process,
                        args=(
                            type(provider),
                            coordinates | {"destination": destination},
                            grant,
                            results,
                        ),
                    )
                    child.start()
            child.join(45)
            if child.is_alive():
                child.terminate()
                child.join(10)
                self.fail("Independent grant revocation timed out")
            self.assertEqual(child.exitcode, 0)
            self.assertIsNone(results.get(timeout=5))
            results.close()

        def run():
            result, seen = self.launch_remote(on_review=revoke)
            self.assertEqual(result.state, "succeeded", result.reason_code)
            self.assertEqual(seen, [])
            self.assertEqual(len(self.source.requests()), 2)
            self.assertEqual(
                self.source.requests()[-1]["tool_exchange"][-1]["diagnostic_code"],
                "binding_drifted",
            )
            with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                self.assertEqual(reader.tool_invocations.list_for_run(result.run_id), ())
                (approval,) = reader.tool_approvals.list_for_run(result.run_id)
                self.assertEqual(approval.payload["state"], "invalidated")

        self.observe_refresh(run)


class SQLitePendingPromptProofTests(PendingPromptProofContract, unittest.TestCase):
    engine = "sqlite"
    reopen = test_profile.SQLiteProfileTests.reopen

    def setUp(self):
        self.setup_launch(test_profile.SQLiteProfileTests.setUp)

    def hosted_turn(self):
        for name in ("core.conversations", "core.artifacts"):
            if not (self.root / name).exists():
                shutil.copytree(REPOSITORY_ROOT / "plugins" / name, self.root / name)
        self.arrange_profile()
        self.arrange_intake()
        self.addCleanup(self.sessions.close)
        _, registry = self.authorized_web_roles()
        gates = ComputerExecutionProcessGates()
        self.addCleanup(gates.finish_shutdown, timeout_seconds=1)
        self.addCleanup(gates.begin_shutdown)
        hosted = web.FunctionToolWebTurn(
            **self.arguments(),
            remote_catalog=self.discovery,
            presenter_registry=registry,
            shell_origin=self.web_session.shell_origin,
            authority_scope=self.web_session.authority_scope,
            presenter_session_id=self.web_session.presenter_session_id,
            session_id=self.intake["session_id"],
            text_blocks=self.intake["text_blocks"],
            idempotency_key=self.intake["idempotency_key"],
            computer_allowance=1,
            delegation_lifetime_seconds=600,
            computer_process_gates=gates,
        )
        self.addCleanup(hosted.close)
        return hosted

    def expired_web_turn(self, checkpoint, *, module=owners):
        hosted = self.hosted_turn()
        require = saved_observations.require_saved_readiness

        def expired(observation):
            # Expire only this catalog witness, never the challenge or the process clock.
            try:
                require(replace(observation, cutoff_ns=0))
            except RemoteCatalogReadinessExpired as error:
                error.args = ("private readiness detail",)
                raise

        def at_expiry(*args, **kwargs):
            with patch.object(saved_observations, "require_saved_readiness", expired):
                return checkpoint(*args, **kwargs)

        with (
            patch.object(module, checkpoint.__name__, side_effect=at_expiry) as checked,
            patch.object(web, "execute_function_tool_web_turn") as execute,
            self.assertLogs(diagnostics.__name__, level="WARNING") as logs,
        ):
            receipt = hosted.submit(**hosted._surface)
            self.assertTrue(hosted._finished.wait(30))
        execute.assert_not_called()
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())
        checked.assert_called_once()
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_jobs(), ())
            turn = reader.turns.get(receipt.turn.turn_id)
        self.assertEqual(turn.state.value, "failed")
        self.assertIsNone(turn.job_id)
        self.assertIsNone(turn.run_id)
        diagnostic = "\n".join(logs.output)
        self.assertNotIn("private readiness detail", diagnostic)
        self.assertNotIn("private readiness detail", turn.reason)
        return turn, checked.call_args, diagnostic

    def test_catalog_expired_after_challenge_write_never_presents_a_stale_approval(self):
        hosted = self.hosted_turn()
        check = hosted._require_initial_wait_current

        def late(owner):
            tool = owner._prepared.profile.remote_tools[0]
            with patch.object(
                type(tool),
                "_require_lifetime_current",
                side_effect=web.RemoteFunctionToolPreparationExpired,
            ):
                check(owner)

        with (
            patch.object(
                owners.FunctionToolInitialRunOwner,
                "can_consume_web_without_effect_delegation",
                return_value=False,
            ),
            patch.object(hosted, "_require_initial_wait_current", side_effect=late) as checked,
            patch.object(hosted, "_publish", wraps=hosted._publish) as publish,
            self.assertLogs(diagnostics.__name__, level="WARNING"),
        ):
            receipt = hosted.submit(**hosted._surface)
            self.assertTrue(hosted._finished.wait(30))
        checked.assert_called_once()
        self.assertNotIn("prepared", [call.args[0] for call in publish.call_args_list])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            turn = reader.turns.get(receipt.turn.turn_id)
        self.assertIsNone(turn.run_id)
        self.assertEqual(turn.reason_code, "function_tool_initial_catalog_expired")
        self.assertFalse(self.source.requests())

    def test_catalog_expiry_at_context_read_exit_stops_before_challenge(self):
        turn, _, log = self.expired_web_turn(
            context.require_profile_readiness_after_read, module=context
        )
        self.assertEqual(turn.reason_code, "function_tool_initial_catalog_expired")
        self.assertRegex(log, r"stage=context .*saved_observations:")

    def test_catalog_expiry_during_authority_capture_creates_no_challenge(self):
        turn, call, log = self.expired_web_turn(owners.capture_function_tool_initial_authority)
        challenge_id = call.args[0].prepare_result.challenge_packet.challenge_id
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIsNone(reader.sequential_challenges.get(challenge_id))
        self.assertEqual(turn.reason_code, "function_tool_initial_catalog_expired")
        self.assertRegex(log, r"stage=initial .*saved_observations:")

    def test_catalog_expiry_after_implicit_approval_fails_without_a_run(self):
        turn, call, log = self.expired_web_turn(
            owners._consume_approved_challenge_and_initialize_sequential_agent_session
        )
        approved = call.kwargs["approved_challenge"]
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            challenge = reader.sequential_challenges.get(approved.challenge_id)
        self.assertEqual(challenge.state.value, "invalidated")
        self.assertEqual(challenge.invalidation_code.value, "agent_binding_changed")
        self.assertIsNotNone(challenge.payload["approved_at"])
        self.assertIsNone(challenge.payload.get("consumed_at"))
        self.assertEqual(turn.reason_code, "function_tool_initial_authority_unconfirmed")
        self.assertRegex(
            log, rf"challenge={approved.challenge_id} stage=consumption .*saved_observations:"
        )


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLPendingPromptProofTests(PendingPromptProofContract, unittest.TestCase):
    engine = "postgresql"
    reopen = test_profile.PostgreSQLProfileTests.reopen

    def setUp(self):
        self.setup_launch(test_profile.PostgreSQLProfileTests.setUp)


class _NativePendingFixture(_NativeFactsFixture):
    def setUp(self):
        self.setup_launch(_NativeFactsFixture.setup_selected_fixture)


class OraclePendingPromptProofTests(
    _NativePendingFixture, PendingPromptProofContract, OracleRestoreFixture
):
    engine = "oracle"
    fixture_type = OracleRestoreFixture


class MySQLPendingPromptProofTests(
    _NativePendingFixture, PendingPromptProofContract, MySQLRestoreFixture
):
    engine = "mysql"
    fixture_type = MySQLRestoreFixture


class SQLServerPendingPromptProofTests(
    _NativePendingFixture, PendingPromptProofContract, SQLServerRestoreFixture
):
    engine = "sqlserver"
    fixture_type = SQLServerRestoreFixture
