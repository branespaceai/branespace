"""Selected Core with real computer acquisition and separately signed Web review.

The explicitly supplied computer plugin reads only the synthetic temporary file.
Agent/model decisions are deterministic; native worker, approval, storage,
artifact publication, disclosure and conversation settlement use actual owners.
"""

import base64
import json
import os
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.artifact_source import (
    PreparedComputerArtifactSource,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_web_turn,
)
from branespace.app.services.agents.tools.execution.artifact_custody import (
    ARTIFACT_ACQUIRED_EVENT,
    RunArtifactCustody,
    RunArtifactCustodyUnavailable,
)
from branespace.app.services.agents.tools.execution.model import _BoundFunctionToolModel
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.governance.local_access.web_shell_presenter.artifact_proof import (
    ComputerArtifactPresenterProof,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from branespace.kernel.domain.models.model_inference_tools import (
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition_facts import (
    ACQUISITION_TERMINAL_EVENT_TYPE,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_artifact_acquisition as hosted,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation
from tests.integration.agents.function_tool_preparation.storage import fixture, test_profile
from tests.integration.agents.function_tool_preparation.storage import test_live_owner as initial
from tests.integration.agents.function_tools.native_storage.test_computer_publication import (
    SelectedComputerPublicationContract,
)
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_model import existing
from tests.integration.agents.sessions.http_session_fixtures import AUTHORIZATION, PATH, route_app
from tests.integration.models.context.agent_fixture import (
    with_context_install,
    with_context_profile,
)


class SelectedAcquisitionContract(SelectedWorkerFixture):
    web_roles = initial.LiveOwnerContract.web_roles
    submit_web = initial.LiveOwnerContract.submit_web
    prepare_web_context = initial.LiveOwnerContract.prepare_web_context
    prepare_web_owner = initial.LiveOwnerContract.prepare_web_owner
    web_input = initial.LiveOwnerContract.web_input
    read = initial.LiveOwnerContract.read
    reader = SelectedComputerPublicationContract.reader
    inspect = SelectedComputerPublicationContract.inspect

    def setup_acquisition(self, setup):
        temporary = tempfile.TemporaryDirectory(prefix="selected-acquisition-input-")
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name).resolve() / "synthetic.txt"
        self.content = b"Exact selected acquisition fixture. No personal content."
        self.path.write_bytes(self.content)
        provider_root = Path(os.environ[hosted.PLUGIN_ROOT_ENV]).resolve(strict=True)
        provider_id = json.loads((provider_root / "plugin.json").read_text())["id"]
        harness = with_context_profile(test_preparation.FunctionToolProfilePreparationTests.harness)

        def contextual(owner, **values):
            return harness(owner, **(values | {"profile": OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE}))

        worker = f"""
def handle(request, context):
    if not context.computer_artifact_acquisition_available:
        raise RuntimeError('acquisition role unavailable')
    base = context.seal_base_blocks(tuple(request['goal']))
    layout = (*context.conversation_history_handles, *base)
    first = context.invoke_bound_tool_model_inference(layout=layout, generation={{}})
    result = context.acquire_computer_artifact({{'schema_version': 1, 'path': {str(self.path)!r}}})
    if set(result) - {{'schema_version', 'state', 'artifact'}}:
        raise RuntimeError('unexpected worker material')
    final = context.invoke_bound_tool_model_inference(layout=layout, generation={{}}, transcript=first.transcript)
    return {{'schema_version': 1, 'output': [{{'type': 'text', 'text': final.result.text}}]}}
"""
        with (
            patch.object(
                test_preparation.options_fixture,
                "_install",
                with_context_install(
                    test_preparation.options_fixture._install,
                    expand_tool_result=False, context_limit=32768,
                ),
            ),
            patch.object(
                test_preparation.FunctionToolProfilePreparationTests, "harness", contextual
            ),
            patch.object(test_preparation, "COMPUTER_PLUGIN_ID", provider_id),
            patch.object(
                test_preparation,
                "_write_computer_plugin",
                lambda root, **_: shutil.copytree(provider_root, root / provider_id),
            ),
            patch.object(existing, "WORKER_SOURCE", worker),
            patch.object(
                fixture,
                "QUERY",
                fixture.QUERY | {"model_contract_id": MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID},
            ),
        ):
            setup(self)
        self.gates = ComputerExecutionProcessGates()
        self.addCleanup(self.gates.finish_shutdown, timeout_seconds=1)
        self.addCleanup(self.gates.begin_shutdown)

    def launch(self, *, read="approve", disclosure="approve"):
        owner = self.prepare_web_owner()
        started = owner.decide_web_and_consume(**self.web_input())
        self.assertEqual(started.state.value, "initialized")
        self.addCleanup(started.custody.close)
        self.launch_custody = started.custody
        self.running_turn = started.custody._turn
        self.decisions = []
        with ThreadPoolExecutor(max_workers=1) as threads:
            reviewers = []

            def tool_ready(*, presenter, session):
                self.tool_session = session

            def artifact_ready(*, presenter):
                pending = threads.submit(self.review, presenter, read=read, disclosure=disclosure)
                pending.add_done_callback(
                    lambda result: presenter.close() if result.exception() else None
                )
                reviewers.append(pending)

            turn = execute_function_tool_web_turn(
                started.custody,
                presenter_ready=tool_ready,
                artifact_presenter_ready=artifact_ready,
                computer_process_gates=self.gates,
            )
            self.assertEqual(len(reviewers), 1, turn.reason)
            reviewers[0].result(timeout=2)
        return turn

    def exercise(self, *, read="approve", disclosure="approve"):
        turn = self.launch(read=read, disclosure=disclosure)
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED, turn.reason)
        requests = self.source.requests()
        self.assertEqual(len(requests), 2)
        self.assertFalse(any(block["type"] == "artifact" for block in requests[0]["input"]))
        material = [block for block in requests[1]["input"] if block["type"] == "artifact"]
        admitted, acquired = read == disclosure == "approve", read == "approve"
        self.assertEqual(len(material), int(admitted))
        if admitted:
            self.assertEqual(base64.b64decode(material[0]["data"]), self.content)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.COMPLETED)
            self.assertEqual(reader.turns.get(turn.turn_id), turn)
            moves = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertEqual(len(moves), 2 + int(acquired))
            self.assertTrue(all(move.state is MoveState.COMPLETED for move in moves))
            for approval_id, decision in self.decisions:
                approval = reader.artifact_approvals.get_by_id(approval_id)
                self.assertEqual(
                    approval.payload["state"], "consumed" if decision == "approve" else "denied"
                )
        events = self.events()
        for kind, count in (
            ("artifact_acquired", acquired),
            ("artifact_disclosure_admitted", admitted),
        ):
            self.assertEqual(
                sum(e.event_type == f"kernel.conversation.turn.{kind}" for e in events), int(count)
            )
        self.assertNotIn(str(self.path), repr(events))
        self.assertNotIn(self.content.decode(), repr(events))
        self.reader()
        view = self.service.get_turn(session_id=turn.conversation_id, turn_id=turn.turn_id)
        self.assertEqual(len(view.acquired_artifacts), int(acquired))
        self.assertEqual(view.attachments, ())
        self.assertEqual(view.output_artifacts, ())
        endpoint = AppAgentSessionEndpoint(service=self.service, worker=None)
        path = f"{PATH}/{turn.conversation_id}/turns/{turn.turn_id}"
        with TestClient(route_app(endpoint)) as client:
            response = client.get(path, headers=AUTHORIZATION)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(len(response.json()["acquired_artifacts"]), int(acquired))
            if acquired:
                version = view.acquired_artifacts[0].artifact_version_id
                downloaded = client.get(
                    f"{path}/artifacts/{version}/content", headers=AUTHORIZATION
                )
                self.assertEqual(downloaded.status_code, 200, downloaded.text)
                self.assertEqual(downloaded.headers.get("cache-control"), "no-store")
                self.assertEqual(downloaded.content, self.content)
        self.assertEqual(self.inspect(turn)["classification"], "completed")
        with self.assertRaises(RuntimeError):
            execute_function_tool_web_turn(self.launch_custody, presenter_ready=lambda **_: None)
        self.assertEqual(len(self.source.requests()), 2)
        return turn

    def review(self, presenter, *, read, disclosure):
        session = self.tool_session
        selectors = dict(
            job_id=self.running_turn.job_id,
            presenter_session_id=session.presenter_session_id,
            shell_origin=session.shell_origin,
            command_origin="local.http",
        )
        signing = {
            key: getattr(session, key) for key in ("actor_id", "authority_scope", "shell_origin")
        } | {"key": base64.urlsafe_b64decode(session.presenter_session_key + "=")}
        revision = 0
        try:
            stages = (
                (("read", read),)
                if getattr(self, "only_read", False)
                else (("read", read), ("disclose", disclosure))
            )
            for stage, decision in stages:
                for _ in range(20):
                    current = presenter.wait_for_approval(
                        **selectors, after_revision=revision, wait_ms=1000
                    )
                    revision = current.approval_revision
                    if current.state == "pending":
                        break
                    self.assertIn(current.state, ("idle", "approved"))
                self.assertEqual(current.state, "pending")
                approval = current.review.approval.payload
                self.assertEqual(approval["stage"], stage)
                self.assertEqual(len(self.source.requests()), 1)
                if stage == "disclose":
                    self.path.write_bytes(b"Changed after the immutable snapshot was acquired.")
                command = dict(
                    **selectors,
                    run_id=approval["run_id"],
                    worker_generation=approval["worker_generation"],
                    approval_id=approval["approval_id"],
                    approval_revision=revision,
                    proof=ComputerArtifactPresenterProof(
                        hosted._proof(signing, approval, decision)
                    ),
                    idempotency_key=str(uuid4()),
                    wait_ms=1000,
                )
                for _ in range(20):
                    result = presenter.submit_decision(**command)
                    if result.state != "pending":
                        break
                self.assertEqual(result.state, "approved" if decision == "approve" else "denied")
                self.decisions.append((approval["approval_id"], decision))
                if decision == "deny":
                    break
        except BaseException:
            presenter.close()
            raise

    def test_acquired_snapshot_requires_separate_disclosure_and_selected_readback(self):
        self.exercise()

    def test_read_denial_prevents_acquisition_and_model_material(self):
        self.exercise(read="deny")

    def test_disclosure_denial_keeps_private_artifact_without_model_material(self):
        self.exercise(disclosure="deny")

    def test_duplicate_acquisition_receipt_invalidates_complete_run_proof(self):
        self.corrupt_receipt(orphan=False)

    def test_orphan_acquisition_receipt_invalidates_complete_run_proof(self):
        self.corrupt_receipt(orphan=True)

    def corrupt_receipt(self, *, orphan):
        turn = self.exercise()
        with self.reopen().session() as writer, writer.transaction():
            (receipt,) = writer.events.list_events_by_type(
                event_types=(ACQUISITION_TERMINAL_EVENT_TYPE,), run_id=turn.run_id, limit=2
            )
            payload = dict(receipt.payload)
            if orphan:
                payload["move_id"] = str(uuid4())
            writer.events.append(
                event_type=receipt.event_type,
                source=receipt.source,
                actor_id=receipt.actor_id,
                payload=payload,
            )
        self.assertEqual(self.inspect(turn)["classification"], "structural_invalid")

    def test_changed_source_history_prevents_native_read_preparation(self):
        self.only_read = True
        prepare = PreparedComputerArtifactSource.prepare
        checked = []

        def changed(source, operation):
            resource = source._resource
            history = resource._storage_history
            resource._storage_history = replace(
                history, identity=replace(history.identity, store_id=str(uuid4()))
            )
            try:
                with patch.object(type(resource._catalog), "prepare_resource") as native:
                    try:
                        return prepare(source, operation)
                    finally:
                        native.assert_not_called()
                        checked.append(True)
            finally:
                resource._storage_history = history

        with patch.object(PreparedComputerArtifactSource, "prepare", changed):
            turn = self.launch()
        self.assertEqual(checked, [True])
        self.assertIs(turn.state, AgentSessionTurnState.FAILED)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.FAILED)
            moves = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertEqual(len(moves), 1)
            self.assertEqual(moves[0].move_type, "agent.run.model_inference.v1")
            self.assertEqual(
                reader.events.list_events_for_run_by_type(
                    run_id=turn.run_id, event_type=ARTIFACT_ACQUIRED_EVENT, limit=1
                ),
                (),
            )
        with self.assertRaises(RuntimeError):
            execute_function_tool_web_turn(self.launch_custody, presenter_ready=lambda **_: None)
        self.assertEqual(len(self.source.requests()), 1)

    def test_model_rejects_substituted_storage_and_history_before_binding(self):
        bind = _BoundFunctionToolModel.bind_artifact_custody
        checked = []

        def verify(model, custody):
            arguments = dict(
                connection=model._connection,
                transactions=model.transactions,
                storage=model._storage,
                expected_history=model._history,
                home=model.home,
                identity=model.identity,
                model_scope=model.admission.model_scope,
                initial_artifacts=model.artifacts,
            )
            with (
                self.reopen().session(readonly=True) as foreign,
                self.assertRaises(RunArtifactCustodyUnavailable),
            ):
                custody.require_model_binding(**(arguments | {"storage": foreign}))
            with self.assertRaises(RunArtifactCustodyUnavailable):
                custody.require_model_binding(**(arguments | {"expected_history": object()}))
            checked.append(True)
            return bind(model, custody)

        with patch.object(_BoundFunctionToolModel, "bind_artifact_custody", verify):
            self.exercise()
        self.assertEqual(checked, [True])

    def test_lost_acquisition_commit_keeps_owned_snapshot_without_model_disclosure_or_retry(self):
        self.only_read = True
        admit = RunArtifactCustody.admit_acquired
        lost = []

        def acquire(custody, **values):
            transaction = custody._transactions.transaction

            @contextmanager
            def lose_acknowledgement():
                with transaction() as scope:
                    yield scope
                acquired = custody._events.list_events_for_run_by_type(
                    run_id=custody.identity.run_id, event_type=ARTIFACT_ACQUIRED_EVENT, limit=2
                )
                if acquired and not lost:
                    lost.append(acquired)
                    raise TransactionCommitOutcomeUnknownError("synthetic lost acquisition receipt")

            with patch.object(custody._transactions, "transaction", lose_acknowledgement):
                return admit(custody, **values)

        with patch.object(RunArtifactCustody, "admit_acquired", acquire):
            turn = self.launch()
        self.assertEqual(len(lost), 1)
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.RUNNING)
            moves = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertEqual(len(moves), 2)
            self.assertTrue(all(move.state is MoveState.COMPLETED for move in moves))
            self.assertEqual(
                len(
                    reader.events.list_events_for_run_by_type(
                        run_id=turn.run_id, event_type=ARTIFACT_ACQUIRED_EVENT, limit=2
                    )
                ),
                1,
            )
        self.reader()
        view = self.service.get_turn(session_id=turn.conversation_id, turn_id=turn.turn_id)
        self.assertEqual(len(view.acquired_artifacts), 1)
        self.assertEqual(view.output_text_blocks, ())
        self.assertEqual(self.decisions[0][1], "approve")
        self.assertEqual(len(self.decisions), 1)
        with self.assertRaises(RuntimeError):
            execute_function_tool_web_turn(self.launch_custody, presenter_ready=lambda **_: None)
        self.assertEqual(len(self.source.requests()), 1)


@unittest.skipUnless(
    os.environ.get(hosted.PLUGIN_ROOT_ENV), "Explicit supported computer plugin required"
)
class SQLiteAcquisitionTests(SelectedAcquisitionContract, unittest.TestCase):
    def setUp(self):
        self.setup_acquisition(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get(hosted.PLUGIN_ROOT_ENV) and os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"),
    "Explicit supported computer plugin and disposable PostgreSQL required",
)
class PostgreSQLAcquisitionTests(SelectedAcquisitionContract, unittest.TestCase):
    def setUp(self):
        self.setup_acquisition(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen
