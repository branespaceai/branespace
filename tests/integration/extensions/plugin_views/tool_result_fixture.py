"""An installed v4 tool/view executed through the actual foreground worker."""

import json
from contextlib import contextmanager
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.extensions.plugin_views.composition import AppPluginViewEndpoint
from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.agents.function_tool_approval.worker.test_remote_worker import FINAL
from tests.integration.agents.function_tool_preparation.storage import fixture
from tests.integration.agents.function_tools.profiles import test_tool_options as options
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.extensions.runtime_agents import (
    test_function_tool_contributions as contracts,
)
from tests.integration.models.context.agent_fixture import setup_context_worker
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

PRESENTATION = {"rows": [{"value": 7}]}


class ToolResultFixture(SelectedWorkerFixture):
    consume = SelectedLaunchContract.consume

    @contextmanager
    def terminal(self, decision):
        fixture_owner = self

        class Terminal:
            def present_and_confirm_prepared(self, **values):
                fixture_owner.displays.append(values)
                return decision

            def present_and_select_exact(self, **values):
                fixture_owner.displays.append(values)
                return 0 if decision else len(values["accepted_phrases"]) - 1

        @contextmanager
        def opened():
            yield Terminal()

        with patch(
            "branespace.app.services.agents.runs.function_tools.execution.cli_presenter."
            "open_local_computer_execution_controlling_terminal",
            side_effect=opened,
        ):
            yield

    def setup_result(self, setup, *, presentation=PRESENTATION):
        original_declaration, original_install = contracts.declaration, options._install

        def declaration():
            return original_declaration() | {
                "execution_context": {
                    "schema_id": "agent.tool.execution_context.v1",
                    "schema_version": 1,
                    "host_services": [],
                }
            }

        def install(root, home, plugin_id, manifest, source, *, extra_files=None):
            if plugin_id == contracts.PROVIDER_PLUGIN:
                manifest["capabilities"]["contracts"] = [declaration()["package"]]
                source = source.replace(options.STEWARD, contracts.PROVIDER_PLUGIN)
                source = source.replace(
                    "def register(context):",
                    (
                        "from branespace.plugin_api.runtime.agent_tool_contributions_v1 "
                        "import AgentToolContractFamily\n"
                        "def register(context):\n"
                        "    context.declare_agent_tool_contract(family=AgentToolContractFamily.from_declaration("
                        + repr(declaration())
                        + ", steward_plugin_id="
                        + repr(plugin_id)
                        + "))"
                    ),
                )
                manifest["view_types"] = [
                    dict(
                        view_type_id="document.result.view.v1",
                        title="Document result",
                        description="Captured document fixture.",
                        script_path="view.js",
                        bridge_version=4,
                        placement="contextual",
                        record_access=[],
                        operation_access=[],
                        tool_result_access=dict(
                            provider_id=contracts.PROVIDER,
                            capability_name="document.read",
                            response_field="title",
                            contract_reference=manifest["capabilities"]["provides"][0][
                                "contract_references"
                            ][0],
                        ),
                    )
                ]
                manifest["runtime_artifacts"].append("view.js")
                extra_files = dict(extra_files or {}) | {"view.js": "(() => {})();"}
                source = source.replace(
                    "def handle(request):",
                    (
                        "def handle(request, context):\n"
                        "    context.complete({'settlement': 'succeeded', 'effect_certainty': 'no_effect', "
                        "'failure_kind': None, 'recovery': 'engine_may_replan', 'diagnostic_code': None})"
                    ),
                )
                source = source.replace(
                    '"private_trace":', f'"title": {json.dumps(presentation)!r}, "private_trace":'
                )
            return original_install(
                root, home, plugin_id, manifest, source, extra_files=extra_files
            )

        original_activate = fixture.activate_plugin

        def activate(**values):
            result = original_activate(**values)
            self.assertTrue(
                result.activated, (values["plugin_id"], result.failure_code, result.failure_detail)
            )
            return result

        with (
            patch.object(fixture, "activate_plugin", activate),
            patch.object(contracts, "STEWARD", contracts.PROVIDER_PLUGIN),
            patch.object(contracts, "declaration", declaration),
            patch.object(options, "declaration", declaration),
            patch.object(options, "_install", install),
        ):
            # A real conversation Turn uses its history handle and registered
            # Context provider, unlike isolated model-callback fixtures.
            setup_context_worker(self, setup, expand_tool_result=False)

    def run_result(self):
        custody = self.consume()
        original = FunctionToolWorkerHostSession.invoke_bound_tool_model_inference
        self.displays, calls = [], []

        def model(host, **values):
            alias = host._callbacks._custody.worker_definitions()[0].definition.payload[
                "tool_alias"
            ]
            response = (
                FINAL
                if calls
                else {
                    "schema_version": 1,
                    "response_kind": "tool_proposal",
                    "proposal": {
                        "tool_alias": alias,
                        "arguments_json": '{"document_id":"approved"}',
                    },
                }
            )
            calls.append(response)
            self.source.control.write_text(json.dumps(response))
            return original(host, **values)

        with (
            patch.object(FunctionToolWorkerHostSession, "invoke_bound_tool_model_inference", model),
            self.terminal(True),
        ):
            self.result_turn = execute_function_tool_cli_turn(custody)
        self.assertEqual(self.result_turn.state.value, "completed")
        self.assertEqual(len(self.source.requests()), 2)
        return self.result_turn

    def result_client(self):
        endpoint = AppPluginViewEndpoint(
            app_home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=None,
            storage_provider=self.reopen(),
        )
        return self.enterContext(
            TestClient(
                create_asgi_app(
                    services=HttpServices(
                        status_service=StaticStatusService(KernelStatus(checks=())),
                        local_http_command_authority_verifier=FakeAuthorityVerifier(allowed=True),
                        plugin_view_endpoint=endpoint,
                    )
                )
            )
        ), endpoint._tool_results

    def result_facts(self):
        from branespace.kernel.domain.governance.identity import PrincipalScope

        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            identity = session.local_identity.read()
            principal = PrincipalScope(identity.principal_id, identity.private_space_id)
            (event,) = session.plugin_view_results.read(
                principal_scope=principal,
                conversation_id=self.result_turn.conversation_id,
            )
            invocation = session.tool_invocations.get(event.payload["invocation_id"])
        return principal, event, invocation
