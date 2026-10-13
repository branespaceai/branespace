"""Public conversation intake and real worker with a synthetic issuer/model/vault."""

from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from tests.integration.agents.function_tool_approval.worker import test_remote_worker as worker
from tests.integration.agents.function_tools.remote_storage.oauth_fixture import (
    TOKEN,
    OAuthToolFixture,
)
from tests.integration.agents.function_tools.remote_storage.test_launch import (
    _CONFIRM,
    SelectedRemoteLaunchContract,
)
from tests.support.extensions.mcp_gateway import fault_server, reply
from tools.repository.repository_paths import REPOSITORY_ROOT


class OAuthWorkerFixture(OAuthToolFixture):
    setup_launch = SelectedRemoteLaunchContract.setup_launch
    command = SelectedRemoteLaunchContract.command
    prepare_context = SelectedRemoteLaunchContract.prepare_context
    prepare_owner = SelectedRemoteLaunchContract.prepare_owner
    prepare = SelectedRemoteLaunchContract.prepare
    consume = SelectedRemoteLaunchContract.consume

    def arrange_intake(self):
        # The OAuth fixture's `authority` is its catalog owner. Keep the public
        # Profile consent owner separate without replacing that retained object.
        self.grant_owner = SelectedRemoteLaunchContract.authority(self)
        self.profile, self.computer = self.grant_owner._profile, self.grant_owner._computer
        self.grant_owner.authorize_all(**self.command(self.grant_owner.inspect()))
        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        self.sessions = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
            storage_provider=self.provider,
        )
        created = self.sessions.create_session(
            command_origin="local.cli",
            authority_scope=f"app_home:{self.home}",
            idempotency_key=str(uuid4()),
        )
        self.intake = dict(
            service=self.sessions,
            profile=self.profile,
            session_id=created.session.session_id,
            text_blocks=("Public selected OAuth function-tool submission.",),
            generation_id=str(uuid4()),
            idempotency_key=str(uuid4()),
        )

    def launch_oauth(self, *, approve=True, response=None, before_launch=None):
        binding = self.profile.record.document.function_tool_bindings.bindings[0]
        self.assertEqual(binding.payload["authentication_class"], "oauth_bearer")
        self.model_fixture.set_response(
            {
                "schema_version": 1,
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": binding.definition.payload["tool_alias"],
                    "arguments_json": '{"message":"synthetic request"}',
                },
            }
        )
        self.reviews = []

        def confirm(review, **kwargs):
            self.reviews.append(review)
            self.assertEqual(review.approval.payload["source_class"], "remote_mcp")
            self.assertEqual(review.approval.payload["authentication_class"], "oauth_bearer")
            self.assertNotIn(TOKEN, review.rendering)
            if not approve:
                self.model_fixture.set_response(worker.FINAL)
            return approve

        def behavior(body, headers):
            self.assertEqual(body["method"], "tools/call")
            self.assertEqual(headers["Authorization"], "Bearer " + TOKEN)
            self.model_fixture.set_response(worker.FINAL)
            if response is not None:
                return response(body, headers)
            return reply(
                body, {"content": [{"type": "text", "text": "private OAuth worker result"}]}
            )

        custody = self.consume()
        if before_launch is not None:
            before_launch(custody)
        with patch(_CONFIRM, confirm), fault_server(self.http, behavior) as seen:
            result = execute_function_tool_cli_turn(custody)
        self.assertTrue(custody._closed)
        self.assertEqual(len(self.reviews), 1, f"{result.state.value}/{result.reason_code}")
        return result, seen

    def read_run(self, result):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            run = reader.runtime.get_run(result.run_id)
            moves = reader.runtime.list_moves_for_run(result.run_id)
            records = reader.tool_invocations.list_for_run(result.run_id)
            return run, moves, records
