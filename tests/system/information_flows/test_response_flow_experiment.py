from __future__ import annotations

import argparse
import io
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.cli.sequential import sequential_agent_runs as sequential_cli
from branespace.app.services.agents.runs.sequential.execution.coordinator.coordinator import (
    SequentialAgentRunCoordinator,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandResult,
    serialize_agent_run_sequential_command_result,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialResponse,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_runs.sequential.execution_schemas import (
    SequentialRunStartResultResponse,
)
from tests.integration.agents.runs.sequential.http.test_routes import (
    AUTHORIZATION as _HTTP_AUTHORIZATION,
)
from tests.integration.agents.runs.sequential.http.test_routes import (
    START as _HTTP_START,
)
from tests.integration.agents.runs.sequential.http.test_routes import (
    _Endpoint as _HttpEndpoint,
)
from tests.integration.agents.runs.sequential.http.test_routes import (
    _prepare_result as _http_prepare_result,
)
from tests.integration.agents.runs.sequential.http.test_routes import (
    _Verifier as _HttpVerifier,
)
from tests.support.agents.sequential.runtime import sequential_runtime_fixture
from tests.support.http.fakes import StaticStatusService
from tests.system.information_flows.response_disclosure_experiment import (
    PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
    make_cli_disclosure_serializer,
    make_http_disclosure_from_domain,
    successful_command_result_fixture,
)
from tests.system.information_flows.response_flow_experiment import (
    IMMUTABLE_TRANSFORM_PROTOCOL_ID,
    MANDATORY_GATE_PROTOCOL_ID,
    PUBLIC_RESPONSE_PORT_ID,
    PUBLIC_TEXT_SUBJECT_ID,
    FlowPreparationError,
    GateVerdict,
    PublicTextSubject,
    ResponseFlowAuthority,
    ResponseGateDeclaration,
    ResponseGateRuntime,
    ResponseOperatorDeclaration,
    ResponseOperatorRuntime,
    ResponseProcessingProfile,
    ResponseSourceDeclaration,
    ResponseSourceRuntime,
    ResponseStageSelection,
    prepare_response_flow,
)

_SOURCE_ID = "test.flow.source.sequential_agent"
_SOURCE_REVISION = "sha256:" + "1" * 64
_REDACTOR_ID = "test.flow.operator.secret_redactor"
_REDACTOR_REVISION = "sha256:" + "2" * 64
_LINK_FILTER_ID = "test.flow.operator.link_filter"
_LINK_FILTER_REVISION = "sha256:" + "3" * 64
_GATE_ID = "test.flow.gate.public_disclosure"
_GATE_REVISION = "sha256:" + "4" * 64
_CONFIGURATION_DIGEST = "sha256:" + "5" * 64
_RUNTIME_BINDING_DIGEST = "sha256:" + "7" * 64
_PRIVATE_TEXT = "alpha private-7d6bb1 visit https://example.invalid/a omega"
_PRIVATE_TOKEN = "private-7d6bb1"
_PRIVATE_URL = "https://example.invalid/a"


class ResponseFlowExperimentTests(unittest.TestCase):
    def test_real_sequential_response_flows_through_host_sealed_stack(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
        )
        calls: list[str] = []
        original: list[AgentRunSequentialResponse] = []

        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                goal_text=_PRIVATE_TEXT,
            ) as arranged,
        ):

            def yield_response() -> AgentRunSequentialResponse:
                calls.append("source")
                execution = SequentialAgentRunCoordinator().execute(arranged.custody)
                self.assertEqual(execution.state, "succeeded")
                response = AgentRunSequentialResponse(execution.response)
                original.append(response)
                return response

            def redact(subject: PublicTextSubject) -> PublicTextSubject:
                calls.append("redact")
                return PublicTextSubject(
                    tuple(block.replace(_PRIVATE_TOKEN, "[redacted]") for block in subject.blocks)
                )

            def remove_links(subject: PublicTextSubject) -> PublicTextSubject:
                calls.append("links")
                self.assertNotIn(_PRIVATE_TOKEN, "".join(subject.blocks))
                return PublicTextSubject(
                    tuple(block.replace(_PRIVATE_URL, "[link removed]") for block in subject.blocks)
                )

            def gate(subject: PublicTextSubject) -> GateVerdict:
                calls.append("gate")
                text = "".join(subject.blocks)
                return (
                    GateVerdict.ALLOW
                    if _PRIVATE_TOKEN not in text and _PRIVATE_URL not in text
                    else GateVerdict.DENY
                )

            def unselected_bomb(_subject: PublicTextSubject) -> PublicTextSubject:
                self.fail("an unselected operator received candidate content")

            prepared = self._prepare(
                source_runtime=ResponseSourceRuntime(
                    _SOURCE_ID,
                    _SOURCE_REVISION,
                    yield_response,
                ),
                declarations=(self._link_declaration(), self._redactor_declaration()),
                runtimes=(
                    ResponseOperatorRuntime(
                        _LINK_FILTER_ID,
                        _LINK_FILTER_REVISION,
                        remove_links,
                    ),
                    ResponseOperatorRuntime(
                        "test.flow.operator.unselected",
                        "sha256:" + "9" * 64,
                        unselected_bomb,
                    ),
                    ResponseOperatorRuntime(
                        _REDACTOR_ID,
                        _REDACTOR_REVISION,
                        redact,
                    ),
                ),
                profile=self._profile(),
                gate=gate,
            )

            self.assertEqual(calls, [])
            self.assertEqual(
                [stage.operator_id for stage in prepared.plan.stages],
                [_REDACTOR_ID, _LINK_FILTER_ID],
            )
            result = prepared.evaluate()

        self.assertEqual(calls, ["source", "redact", "links", "gate"])
        self.assertEqual(result.state, "released")
        self.assertEqual(
            result.released_subject,
            PublicTextSubject(("alpha [redacted] visit [link removed] omega",)),
        )
        self.assertEqual(result.final_generation, 2)
        self.assertEqual(
            [outcome.status for outcome in result.stage_outcomes],
            ["succeeded", "succeeded"],
        )
        self.assertEqual(original[0].payload["output"][0]["text"], _PRIVATE_TEXT)
        for rendered in (repr(prepared.plan), repr(result), repr(result.released_subject)):
            self.assertNotIn(_PRIVATE_TEXT, rendered)
            self.assertNotIn(_PRIVATE_TOKEN, rendered)
            self.assertNotIn(_PRIVATE_URL, rendered)

    def test_closed_source_rejects_selected_transform_but_still_reaches_gate(self) -> None:
        calls: list[str] = []

        def yield_response() -> AgentRunSequentialResponse:
            calls.append("source")
            return self._response("closed source candidate")

        source_runtime = ResponseSourceRuntime(_SOURCE_ID, _SOURCE_REVISION, yield_response)
        with self.assertRaisesRegex(FlowPreparationError, "source_port_closed"):
            self._prepare(
                source_runtime=source_runtime,
                declarations=(self._redactor_declaration(),),
                runtimes=(
                    ResponseOperatorRuntime(
                        _REDACTOR_ID,
                        _REDACTOR_REVISION,
                        lambda subject: subject,
                    ),
                ),
                profile=replace(self._profile(), stages=self._profile().stages[:1]),
                gate=lambda _subject: GateVerdict.ALLOW,
                supported_ports=(),
            )
        self.assertEqual(calls, [])

        prepared = self._prepare(
            source_runtime=source_runtime,
            declarations=(),
            runtimes=(),
            profile=replace(self._profile(), stages=()),
            gate=lambda _subject: GateVerdict.ALLOW,
            supported_ports=(),
            stage_grants=(),
        )
        result = prepared.evaluate()

        self.assertEqual(calls, ["source"])
        self.assertEqual(result.state, "released")
        self.assertEqual(result.released_subject, PublicTextSubject(("closed source candidate",)))

    def test_identity_compatibility_and_authority_drift_deny_before_source(self) -> None:
        source_calls: list[str] = []

        def yield_response() -> AgentRunSequentialResponse:
            source_calls.append("source")
            return self._response("candidate")

        source_runtime = ResponseSourceRuntime(_SOURCE_ID, _SOURCE_REVISION, yield_response)
        runtime = ResponseOperatorRuntime(
            _REDACTOR_ID,
            _REDACTOR_REVISION,
            lambda subject: subject,
        )
        cases = (
            (
                "operator_incompatible",
                (replace(self._redactor_declaration(), protocol_id="test.flow.wrong"),),
                (runtime,),
                self._stage_grants()[:1],
            ),
            (
                "operator_runtime_identity_mismatch",
                (self._redactor_declaration(),),
                (replace(runtime, runtime_revision="sha256:" + "8" * 64),),
                self._stage_grants()[:1],
            ),
            (
                "operator_runtime_binding_mismatch",
                (
                    replace(
                        self._redactor_declaration(),
                        runtime_binding_digest="sha256:" + "8" * 64,
                    ),
                ),
                (runtime,),
                self._stage_grants()[:1],
            ),
            (
                "operator_authority_denied",
                (self._redactor_declaration(),),
                (runtime,),
                (),
            ),
        )
        one_stage_profile = replace(self._profile(), stages=self._profile().stages[:1])
        for reason, declarations, runtimes, grants in cases:
            with (
                self.subTest(reason=reason),
                self.assertRaisesRegex(FlowPreparationError, reason),
            ):
                self._prepare(
                    source_runtime=source_runtime,
                    declarations=declarations,
                    runtimes=runtimes,
                    profile=one_stage_profile,
                    gate=lambda _subject: GateVerdict.ALLOW,
                    stage_grants=grants,
                )
        with self.assertRaisesRegex(FlowPreparationError, "profile_stages_invalid"):
            self._prepare(
                source_runtime=source_runtime,
                declarations=(),
                runtimes=(),
                profile=replace(self._profile(), stages=(object(),)),
                gate=lambda _subject: GateVerdict.ALLOW,
                stage_grants=(),
            )
        self.assertEqual(source_calls, [])

    def test_operator_failure_is_sanitized_without_retry_or_later_disclosure(self) -> None:
        calls: list[str] = []
        response = self._response(_PRIVATE_TEXT)

        def yield_response() -> AgentRunSequentialResponse:
            calls.append("source")
            return response

        def fail(_subject: PublicTextSubject) -> PublicTextSubject:
            calls.append("operator")
            raise RuntimeError(f"operator exposed {_PRIVATE_TEXT}")

        def later(_subject: PublicTextSubject) -> PublicTextSubject:
            calls.append("later")
            return _subject

        def gate(_subject: PublicTextSubject) -> GateVerdict:
            calls.append("gate")
            return GateVerdict.ALLOW

        prepared = self._prepare(
            source_runtime=ResponseSourceRuntime(_SOURCE_ID, _SOURCE_REVISION, yield_response),
            declarations=(self._redactor_declaration(), self._link_declaration()),
            runtimes=(
                ResponseOperatorRuntime(_REDACTOR_ID, _REDACTOR_REVISION, fail),
                ResponseOperatorRuntime(_LINK_FILTER_ID, _LINK_FILTER_REVISION, later),
            ),
            profile=self._profile(),
            gate=gate,
        )
        result = prepared.evaluate()

        self.assertEqual(calls, ["source", "operator"])
        self.assertEqual(result.state, "withheld")
        self.assertEqual(result.reason_code, "operator_failed")
        self.assertIsNone(result.released_subject)
        self.assertEqual([item.status for item in result.stage_outcomes], ["failed"])
        self.assertNotIn(_PRIVATE_TEXT, repr(result))
        self.assertEqual(response.payload["output"][0]["text"], _PRIVATE_TEXT)
        with self.assertRaisesRegex(RuntimeError, "response_flow_already_evaluated"):
            prepared.evaluate()

    def test_final_gate_withholds_without_rewriting_completed_source(self) -> None:
        original = self._response("completed source output")
        cases = (
            ("deny", lambda _subject: GateVerdict.DENY, "gate_denied"),
            (
                "approval",
                lambda _subject: GateVerdict.REQUIRE_APPROVAL,
                "gate_requires_approval",
            ),
            ("invalid", lambda _subject: "allow", "gate_result_invalid"),
            (
                "failure",
                lambda _subject: (_ for _ in ()).throw(RuntimeError(_PRIVATE_TEXT)),
                "gate_failed",
            ),
        )
        for label, gate, reason in cases:
            calls: list[str] = []
            prepared = self._prepare(
                source_runtime=ResponseSourceRuntime(
                    _SOURCE_ID,
                    _SOURCE_REVISION,
                    self._recording_source(calls, original),
                ),
                declarations=(),
                runtimes=(),
                profile=replace(self._profile(), stages=()),
                gate=self._recording_gate(calls, gate),
                stage_grants=(),
            )
            with self.subTest(label=label):
                result = prepared.evaluate()
                self.assertEqual(calls, ["source", "gate"])
                self.assertEqual(result.state, "withheld")
                self.assertEqual(result.reason_code, reason)
                self.assertIsNone(result.released_subject)
                self.assertNotIn(_PRIVATE_TEXT, repr(result))
                self.assertEqual(original.payload["output"][0]["text"], "completed source output")

    def test_real_cli_and_http_sinks_emit_only_distinct_approved_disclosure(self) -> None:
        command_result = successful_command_result_fixture(_PRIVATE_TEXT)
        original_response = command_result.response
        self.assertIsNotNone(original_response)
        original_payload = serialize_agent_run_sequential_command_result(command_result)

        cli_flow = self._surface_flow(command_result)
        stdout = io.StringIO()
        stderr = io.StringIO()
        args = argparse.Namespace(home=Path("/tmp/test-flow-cli"), plugin_source_roots=())
        with (
            patch("sys.stdin", self._BinaryStdin(b"test request")),
            patch("sys.stdout", stdout),
            patch("sys.stderr", stderr),
            patch.object(
                sequential_cli,
                "_sequential_agent_run_prepare_request_binder_from_args",
                return_value=object(),
            ),
            patch.object(
                sequential_cli,
                "invoke_local_cli_sequential_agent_run",
                return_value=command_result,
            ),
            patch.object(
                sequential_cli,
                "serialize_agent_run_sequential_command_result",
                side_effect=make_cli_disclosure_serializer(cli_flow),
            ),
        ):
            code = sequential_cli.run_agent_runs_sequential_invoke(args)

        cli_payload = json.loads(stdout.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(cli_payload["schema_id"], PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID)
        self.assertEqual(
            cli_payload["blocks"],
            ["alpha [redacted] visit [link removed] omega"],
        )
        self.assertNotIn(_PRIVATE_TEXT, stdout.getvalue())
        self.assertNotIn(_PRIVATE_TOKEN, stdout.getvalue())
        self.assertNotIn(_PRIVATE_URL, stdout.getvalue())

        http_flow = self._surface_flow(command_result)
        endpoint = _HttpEndpoint()
        endpoint.start_result = command_result
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        client = TestClient(
            create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(status),
                    local_http_command_authority_verifier=_HttpVerifier(),
                    sequential_agent_runs_http_endpoint=endpoint,
                )
            )
        )
        start_payload = to_json_compatible(
            _http_prepare_result().challenge_packet.to_transport_payload()
        )

        def post_start(idempotency_key: str):
            return client.post(
                _HTTP_START,
                headers={
                    "Authorization": _HTTP_AUTHORIZATION,
                    "Idempotency-Key": idempotency_key,
                },
                json=start_payload,
            )

        with patch.object(
            SequentialRunStartResultResponse,
            "from_domain",
            side_effect=make_http_disclosure_from_domain(http_flow),
        ):
            response = post_start("test-flow-start")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json()["schema_id"], PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID)
        self.assertEqual(
            response.json()["blocks"],
            ["alpha [redacted] visit [link removed] omega"],
        )
        self.assertNotIn(_PRIVATE_TEXT, response.text)
        self.assertNotIn(_PRIVATE_TOKEN, response.text)
        self.assertNotIn(_PRIVATE_URL, response.text)

        for sink in ("cli", "http"):
            withheld_flow = self._surface_flow(command_result, gate_verdict=GateVerdict.DENY)
            with self.subTest(sink=sink):
                if sink == "cli":
                    withheld_stdout = io.StringIO()
                    withheld_stderr = io.StringIO()
                    with (
                        patch("sys.stdin", self._BinaryStdin(b"test request")),
                        patch("sys.stdout", withheld_stdout),
                        patch("sys.stderr", withheld_stderr),
                        patch.object(
                            sequential_cli,
                            "_sequential_agent_run_prepare_request_binder_from_args",
                            return_value=object(),
                        ),
                        patch.object(
                            sequential_cli,
                            "invoke_local_cli_sequential_agent_run",
                            return_value=command_result,
                        ),
                        patch.object(
                            sequential_cli,
                            "serialize_agent_run_sequential_command_result",
                            side_effect=make_cli_disclosure_serializer(withheld_flow),
                        ),
                    ):
                        withheld_code = sequential_cli.run_agent_runs_sequential_invoke(args)
                    self.assertEqual(withheld_code, 1)
                    self.assertEqual(withheld_stdout.getvalue(), "")
                    self.assertEqual(
                        withheld_stderr.getvalue(),
                        "Sequential agent run invocation is unavailable.\n",
                    )
                else:
                    with patch.object(
                        SequentialRunStartResultResponse,
                        "from_domain",
                        side_effect=make_http_disclosure_from_domain(withheld_flow),
                    ):
                        withheld_response = post_start("test-flow-withheld")
                    self.assertEqual(withheld_response.status_code, 503)
                    self.assertEqual(withheld_response.headers["cache-control"], "no-store")
                    self.assertNotIn(_PRIVATE_TEXT, withheld_response.text)
                    self.assertNotIn(_PRIVATE_TOKEN, withheld_response.text)
                    self.assertNotIn(_PRIVATE_URL, withheld_response.text)

        self.assertIs(command_result.response, original_response)
        self.assertEqual(
            serialize_agent_run_sequential_command_result(command_result),
            original_payload,
        )

    def _prepare(
        self,
        *,
        source_runtime: ResponseSourceRuntime,
        declarations: tuple[ResponseOperatorDeclaration, ...],
        runtimes: tuple[ResponseOperatorRuntime, ...],
        profile: ResponseProcessingProfile,
        gate: object,
        supported_ports: tuple[str, ...] = (PUBLIC_RESPONSE_PORT_ID,),
        stage_grants: tuple[tuple[str, str, str], ...] | None = None,
    ):
        return prepare_response_flow(
            source_declaration=ResponseSourceDeclaration(
                _SOURCE_ID,
                _SOURCE_REVISION,
                supported_ports,
            ),
            source_runtime=source_runtime,
            operator_declarations=declarations,
            operator_runtimes=runtimes,
            profile=profile,
            gate_declaration=ResponseGateDeclaration(
                _GATE_ID,
                _GATE_REVISION,
                PUBLIC_RESPONSE_PORT_ID,
                MANDATORY_GATE_PROTOCOL_ID,
                PUBLIC_TEXT_SUBJECT_ID,
            ),
            gate_runtime=ResponseGateRuntime(_GATE_ID, _GATE_REVISION, gate),
            authority=ResponseFlowAuthority(
                operation_id="test.flow.operation.public_response",
                stage_grants=self._stage_grants() if stage_grants is None else stage_grants,
                gate_grant=(_GATE_ID, _GATE_REVISION),
            ),
        )

    @staticmethod
    def _profile() -> ResponseProcessingProfile:
        return ResponseProcessingProfile(
            profile_id="test.flow.profile.private",
            profile_revision="sha256:" + "6" * 64,
            port_id=PUBLIC_RESPONSE_PORT_ID,
            stages=(
                ResponseStageSelection(
                    "redact",
                    _REDACTOR_ID,
                    _REDACTOR_REVISION,
                    _CONFIGURATION_DIGEST,
                    _RUNTIME_BINDING_DIGEST,
                ),
                ResponseStageSelection(
                    "remove-links",
                    _LINK_FILTER_ID,
                    _LINK_FILTER_REVISION,
                    _CONFIGURATION_DIGEST,
                    _RUNTIME_BINDING_DIGEST,
                ),
            ),
        )

    @staticmethod
    def _stage_grants() -> tuple[tuple[str, str, str], ...]:
        return (
            ("redact", _REDACTOR_ID, _REDACTOR_REVISION),
            ("remove-links", _LINK_FILTER_ID, _LINK_FILTER_REVISION),
        )

    @staticmethod
    def _redactor_declaration() -> ResponseOperatorDeclaration:
        return ResponseOperatorDeclaration(
            _REDACTOR_ID,
            _REDACTOR_REVISION,
            PUBLIC_RESPONSE_PORT_ID,
            IMMUTABLE_TRANSFORM_PROTOCOL_ID,
            PUBLIC_TEXT_SUBJECT_ID,
            PUBLIC_TEXT_SUBJECT_ID,
            _RUNTIME_BINDING_DIGEST,
        )

    @staticmethod
    def _link_declaration() -> ResponseOperatorDeclaration:
        return ResponseOperatorDeclaration(
            _LINK_FILTER_ID,
            _LINK_FILTER_REVISION,
            PUBLIC_RESPONSE_PORT_ID,
            IMMUTABLE_TRANSFORM_PROTOCOL_ID,
            PUBLIC_TEXT_SUBJECT_ID,
            PUBLIC_TEXT_SUBJECT_ID,
            _RUNTIME_BINDING_DIGEST,
        )

    @staticmethod
    def _response(text: str) -> AgentRunSequentialResponse:
        return AgentRunSequentialResponse(
            {
                "schema_id": "agent.run.sequential.response.v1",
                "schema_version": 1,
                "job_id": "00000000-0000-4000-8000-000000000201",
                "run_id": "00000000-0000-4000-8000-000000000202",
                "move_count": 0,
                "final_move_id": None,
                "output": [{"type": "text", "text": text}],
            }
        )

    @staticmethod
    def _recording_source(
        calls: list[str],
        response: AgentRunSequentialResponse,
    ):
        def yield_response() -> AgentRunSequentialResponse:
            calls.append("source")
            return response

        return yield_response

    @staticmethod
    def _recording_gate(calls: list[str], gate: object):
        def tracked_gate(subject: PublicTextSubject) -> object:
            calls.append("gate")
            return gate(subject)

        return tracked_gate

    def _surface_flow(
        self,
        command_result: AgentRunSequentialCommandResult,
        *,
        gate_verdict: GateVerdict = GateVerdict.ALLOW,
    ):
        response = command_result.response
        if response is None:
            raise AssertionError("successful fixture response is absent")

        def redact(subject: PublicTextSubject) -> PublicTextSubject:
            return PublicTextSubject(
                tuple(block.replace(_PRIVATE_TOKEN, "[redacted]") for block in subject.blocks)
            )

        def remove_links(subject: PublicTextSubject) -> PublicTextSubject:
            return PublicTextSubject(
                tuple(block.replace(_PRIVATE_URL, "[link removed]") for block in subject.blocks)
            )

        return self._prepare(
            source_runtime=ResponseSourceRuntime(
                _SOURCE_ID,
                _SOURCE_REVISION,
                lambda: response,
            ),
            declarations=(self._redactor_declaration(), self._link_declaration()),
            runtimes=(
                ResponseOperatorRuntime(_REDACTOR_ID, _REDACTOR_REVISION, redact),
                ResponseOperatorRuntime(_LINK_FILTER_ID, _LINK_FILTER_REVISION, remove_links),
            ),
            profile=self._profile(),
            gate=lambda _subject: gate_verdict,
        )

    class _BinaryStdin:
        def __init__(self, value: bytes) -> None:
            self.buffer = io.BytesIO(value)


if __name__ == "__main__":
    unittest.main()
