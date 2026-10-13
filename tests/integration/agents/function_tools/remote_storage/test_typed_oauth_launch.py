"""Personal typed OAuth execution against each selected Core provider."""

import json
import os
import unittest
from unittest.mock import patch

from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.agents.tools.authority.leaf import typed_read_leaf_scope
from branespace.app.services.agents.tools.execution.local import LocalFunctionToolExecutor
from branespace.app.services.agents.tools.execution.operations import FunctionToolInvocationJournal
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.ports.external_authorizations.ceremonies import AuthorizationCeremonyConflict
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_approval.worker import test_remote_worker as worker
from tests.integration.agents.function_tools.remote_storage.oauth_fixture import TOKEN
from tests.integration.agents.function_tools.remote_storage.test_oauth_launch import (
    OAuthLaunchContract,
)
from tests.integration.agents.function_tools.remote_storage.typed_oauth_fixture import (
    TypedOAuthWorkerFixture,
)
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)


class TypedOAuthLaunchContract(TypedOAuthWorkerFixture):
    assert_unreplayed = OAuthLaunchContract.assert_unreplayed

    def test_public_typed_oauth_turn_completes_with_selected_durable_readback(self):
        with self.ready_profile():
            result, seen = self.launch_typed()
            self.assertEqual(result.state.value, "completed", result.reason_code)
            self.assertEqual(len(seen), 1)
            requests = self.model_fixture.requests()
            self.assertEqual(len(requests), 2)
            self.assertIn("selected typed OAuth result", repr(requests))
            self.assertNotIn(TOKEN, repr(requests))
            self.assertNotIn("private detail", repr(requests))
            run, moves, (record,) = self.read_run(result)
            self.assertIs(run.state, RunState.COMPLETED)
            self.assertEqual([m.state for m in moves], [MoveState.COMPLETED] * 3)
            self.assertEqual(record.settlement["settlement"], "succeeded")
            self.assertIsNotNone(record.dispatch["protected_resource_dispatch"])
            self.check_use()
            with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                facts = repr(reader.events.list_events())
                self.assertNotIn(TOKEN, facts)
                self.assertNotIn("selected typed OAuth result", facts)
                self.assertNotIn("private detail", facts)

    def test_denial_completes_without_credential_release_or_http_dispatch(self):
        with self.ready_profile(), patch.object(self.vault, "read_secret") as secret:
            result, seen = self.launch_typed(approve=False)
            self.assertEqual(result.state.value, "completed", result.reason_code)
            self.assertEqual(seen, [])
            secret.assert_not_called()
            requests = self.model_fixture.requests()
            self.assertEqual(len(requests), 2)
            self.assertEqual(
                requests[-1]["tool_exchange"][-1]["diagnostic_code"], "approval_denied"
            )
            run, moves, records = self.read_run(result)
            self.assertIs(run.state, RunState.COMPLETED)
            self.assertEqual(len(moves), 2)
            self.assertEqual(records, ())

    def test_refresh_preserves_binding_and_dispatches_only_the_new_credential(self):
        with self.ready_profile(expires_in=110):
            before = self.inspect()
            token = "synthetic-selected-typed-renewed"
            with self.network(
                (
                    dict(
                        access_token=token,
                        refresh_token="synthetic-typed-rotated",
                        token_type="Bearer",
                        expires_in=3600,
                    ),
                )
            ):
                result, seen = self.launch_typed(expected_token=token)
            self.assertEqual(result.state.value, "completed", result.reason_code)
            self.assertEqual(len(seen), 1)
            self.assertEqual(len(self.sockets), 1)
            after = self.inspect()
            self.assertEqual(after.binding, before.binding)
            self.assertEqual(
                after.pointer["bundle_revision"], before.pointer["bundle_revision"] + 1
            )
            _, _, (record,) = self.read_run(result)
            self.assertEqual(
                record.reservation.payload["oauth_fences"]["credential_revision"],
                after.pointer["bundle_revision"],
            )
            self.assertNotIn(token, repr(self.model_fixture.requests()))

    def test_unknown_refresh_retains_uncertainty_without_a_tool_move_or_http_request(self):
        with self.ready_profile(expires_in=110):
            before = self.inspect()
            original = LocalFunctionToolExecutor.invoke

            def next_response(executor, **values):
                try:
                    return original(executor, **values)
                finally:
                    self.model_fixture.set_response(worker.FINAL)

            with (
                self.network(({"access_token": "incomplete.synthetic.rotation"},)),
                patch.object(LocalFunctionToolExecutor, "invoke", next_response),
            ):
                result, seen = self.launch_typed()
            self.assertEqual(result.state.value, "completed", result.reason_code)
            self.assertEqual(seen, [])
            self.assertEqual(len(self.sockets), 1)
            after = self.inspect()
            self.assertEqual(after.pointer, before.pointer)
            self.assertEqual(after.lifecycle.state, "outcome_unknown")
            self.assertTrue(after.lease.unresolved)
            _, moves, records = self.read_run(result)
            self.assertEqual(len(moves), 2)
            self.assertEqual(records, ())
            self.assertIn(
                "authorization_reconciliation_required", repr(self.model_fixture.requests())
            )

    def rejected_result(self, *, text, document_id="selected-document", reflection=True):
        with self.ready_profile():
            body = json.dumps(
                dict(schema_version=1, text=text, private_trace="private detail")
            ).encode()
            result, seen = self.launch_typed(body=body, document_id=document_id)
            self.assertEqual(result.state.value, "outcome_unknown", result.reason_code)
            _, _, (record,) = self.read_run(result)
            self.assertIsNone(record.settlement)
            with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                if reflection:
                    rejected = reader.tool_invocations.inspect_oauth_recipient_rejection(
                        record.reservation.payload["invocation_id"]
                    )
                    self.assertEqual(
                        rejected["invocation_id"], record.reservation.payload["invocation_id"]
                    )
                self.assertNotIn(TOKEN, repr(reader.events.list_events()))
            self.assertNotIn(TOKEN, repr(result))
            self.assertNotIn(TOKEN, repr(self.model_fixture.requests()))
            with self.assertRaises(AuthorizationCeremonyConflict):
                self.check_use()
            self.assert_unreplayed(result, seen)

    def test_raw_credential_reflection_invalidates_recipient_without_model_disclosure(self):
        self.rejected_result(text=TOKEN)

    def test_normalized_credential_reflection_is_rejected_after_provider_parsing(self):
        self.rejected_result(text=TOKEN[::-1], document_id="reverse")

    def test_missing_exact_response_admission_retains_unknown_effect_and_custody(self):
        self.rejected_result(
            text="unadmitted provider result", document_id="missing_admission", reflection=False
        )

    def test_lost_dispatch_readback_releases_no_credential_and_does_not_retry(self):
        with self.ready_profile(), patch.object(self.vault, "read_secret") as secret:
            original, lost = FunctionToolInvocationJournal._read_record, []

            def read(journal, identity, **kwargs):
                current = original(journal, identity, **kwargs)
                if (
                    current is not None
                    and current.dispatch is not None
                    and current.settlement is None
                    and kwargs.get("scope") is None
                    and not lost
                ):
                    lost.append(True)
                    raise ValueError("synthetic lost dispatch acknowledgement")
                return current

            with patch.object(FunctionToolInvocationJournal, "_read_record", read):
                result, seen = self.launch_typed()
            self.assertEqual(lost, [True])
            self.assertEqual(result.state.value, "outcome_unknown", result.reason_code)
            self.assertEqual(seen, [])
            secret.assert_not_called()
            _, _, (record,) = self.read_run(result)
            self.assertIsNotNone(record.dispatch)
            self.assertIsNone(record.settlement)
            before = self.read_run(result)
            with self.assertRaises(RuntimeError):
                execute_function_tool_cli_turn(self.launch_custody)
            self.assertEqual(self.read_run(result), before)
            self.assertEqual(len(self.model_fixture.requests()), 1)

    def test_revocation_after_settlement_withholds_next_model_result(self):
        with self.ready_profile():
            invoke, revoked = LocalFunctionToolExecutor.invoke, []

            def revoke_after(executor, **values):
                value = invoke(executor, **values)
                binding = self.bindings.bindings[0]
                authority = typed_read_leaf_scope(binding, self.profile.projections[0])
                with self.reopen().session() as session:
                    ScopedPermissionGrantService(
                        grants=session.scoped_permissions,
                        events=session.events,
                        transactions=session,
                    ).revoke(
                        caller_plugin_id=self.profile.agent.caller_activation.plugin_id,
                        capability_name=binding.payload["capability_name"],
                        risk_class=RiskClass(binding.payload["effective_policy"]["risk_floor"]),
                        authority_scope_schema_id=authority.schema_id,
                        authority_scope_digest=authority.digest,
                        actor_id="fixture.operator",
                    )
                revoked.append(True)
                return value

            with patch.object(LocalFunctionToolExecutor, "invoke", revoke_after):
                result, seen = self.launch_typed()
            self.assertEqual(revoked, [True])
            self.assertNotEqual(result.state.value, "completed")
            _, _, (record,) = self.read_run(result)
            self.assertEqual(record.settlement["settlement"], "succeeded")
            self.assert_unreplayed(result, seen)


class SQLiteTypedOAuthLaunchTests(TypedOAuthLaunchContract, unittest.TestCase):
    def setUp(self):
        self.setup_launch(SelectionFixture.sqlite_setup)

    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLTypedOAuthLaunchTests(TypedOAuthLaunchContract, unittest.TestCase):
    def setUp(self):
        self.setup_launch(SelectionFixture.postgres_setup)

    reopen = storage.PostgreSQLConversationStorageTests.reopen
