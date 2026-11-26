"""Real native image callback, selected artifact publication and private HTTP reads."""

import base64
import hashlib
import json
import os
import shutil
import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.sessions import AgentSessionService, AgentSessionUnavailable
from branespace.app.services.agents.sessions.lifecycle import completion
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE as TERMINAL,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_facts import (
    SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE as INTENT,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.profiles import test_preparation
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.agents.function_tools.storage.test_model import existing
from tests.integration.agents.sessions.http_session_fixtures import AUTHORIZATION
from tests.integration.relevance.context.test_multimodal_embedding import image_material
from tests.integration.substrate.artifacts import test_selected_output_artifacts as artifacts
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.plugins.catalog import CORE_PLUGIN_SOURCE_ROOT

WORKER = """
def handle(request, context):
    result = context.generate_bound_image(prompt='Synthetic selected image', display_name='generated.png')
    if result['artifact']['display_name'] != 'generated.png':
        raise RuntimeError('unexpected native image metadata')
    if any(key in result['artifact'] for key in ('content', 'data_base64_chunks', 'data_base64')):
        raise RuntimeError('image bytes escaped host custody')
    return {'schema_version': 1, 'output': [{'type': 'text', 'text': 'Image ready.'}]}
"""


class SelectedImageContract(SelectedWorkerFixture):
    consume = SelectedLaunchContract.consume
    output = artifacts.SelectedOutputArtifactContract.output
    client = artifacts.SelectedOutputArtifactContract.client
    path = artifacts.SelectedOutputArtifactContract.path

    def setup_image(self, setup):
        harness = test_preparation.FunctionToolProfilePreparationTests.harness
        install = test_preparation.FunctionToolProfilePreparationTests.install_native
        self.image = base64.b64decode(image_material()["data_base64_chunks"][0])

        def source(owner, **values):
            result = harness(owner, **(values | {"native": True}))
            result.document = replace(
                result.document,
                web_search_provider_id=None,
                web_search_provider_plugin_id=None,
                web_search_model_id=None,
            )
            return result

        def provider(owner, fixture):
            fixture.native_calls = fixture.home / "synthetic-image-calls"
            image = {
                "display_name": "generated.png",
                "media_type": "image/png",
                "encoding": "base64_chunks",
                "data_base64_chunks": [base64.b64encode(self.image).decode()],
                "size_bytes": len(self.image),
                "sha256": "sha256:" + hashlib.sha256(self.image).hexdigest(),
            }
            if "invalid_digest" in self._testMethodName:
                image["sha256"] = "sha256:" + "0" * 64
            handler = f"""
def handler(request, context):
    with open({str(fixture.native_calls)!r}, 'a') as log:
        log.write('image.generate called\\n')
    return {{'schema_version': 2, 'image': {image!r}, 'provider_trace': {{
        'provider_id': request.selected_provider_id, 'provider_plugin_id': 'ai.fixture.native',
        'request_schema': 'image.generate.request.v2', 'response_schema': 'image.generate.response.v2'}}}}
"""
            if "unknown_provider" in self._testMethodName:
                handler = handler[: handler.index("    return")] + (
                    "    raise RuntimeError('synthetic uncertain effect')\n"
                )
            install(owner, fixture, handler_source=handler)

        worker = WORKER
        context_install = nullcontext()
        if "worker_failure" in self._testMethodName:
            worker = worker[: worker.index("    return")] + (
                "    raise RuntimeError('synthetic failure after image')\n"
            )
        elif "model_after_image" in self._testMethodName:
            from tests.integration.models.context.agent_fixture import (
                with_context_install,
                with_context_profile,
            )

            # The follow-up inference obeys the same history placement,
            # measurement and selected compaction contract as a real engine.
            harness = with_context_profile(harness)
            context_install = patch.object(
                test_preparation.options_fixture,
                "_install",
                with_context_install(test_preparation.options_fixture._install),
            )
            worker = worker.replace(
                "    return",
                "    base = context.seal_base_blocks(tuple(request['goal']))\n"
                "    image = context.settled_result_context(role='image_generation', operation_ordinal=1)\n"
                "    context.invoke_bound_tool_model_inference(\n"
                "        layout=(*context.conversation_history_handles, *base, *image), "
                "generation={}, transcript=None)\n"
                "    return",
                1,
            )
        with (
            context_install,
            patch.object(existing, "WORKER_SOURCE", worker),
            patch.object(test_preparation.FunctionToolProfilePreparationTests, "harness", source),
            patch.object(
                test_preparation.FunctionToolProfilePreparationTests, "install_native", provider
            ),
        ):
            setup(self)

    def reader(self):
        root = self.home / "native-image-read-catalog"
        for name in ("core.conversations", "core.artifacts"):
            shutil.copytree(CORE_PLUGIN_SOURCE_ROOT / name, root / name)
        self.service = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=(self.root, root),
            storage_provider=self.reopen(),
        )

    def assert_published(self, turn, *, model=False):
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(self.source.native_calls.read_text(), "image.generate called\n")
        self.assertEqual(len(self.source.requests()), int(model))
        self.assertFalse(self.source.computer_calls.exists())
        self.reader()
        artifact = self.output(turn)
        self.assertEqual(
            (artifact.display_name, artifact.media_type), ("generated.png", "image/png")
        )
        with self.client() as client:
            response = client.get(self.path(turn, artifact), headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.content, self.image)
        self.assertEqual(response.headers["content-type"], "image/png")
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.COMPLETED)
            moves = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertEqual(len(moves), 1 + int(model))
            self.assertIs(moves[0].state, MoveState.COMPLETED)
            self.assertEqual(moves[0].move_type, "agent.run.image_generation.v1")
            if model:
                self.assertIs(moves[1].state, MoveState.COMPLETED)
                self.assertEqual(moves[1].move_type, "agent.run.model_inference.v1")
            intents = reader.events.list_events_by_type(
                event_types=(INTENT,), move_id=moves[0].id, limit=2
            )
            terminals = reader.events.list_events_by_type(
                event_types=(TERMINAL,),
                invocation_id=moves[0].id,
                capability_name="image.generate",
                limit=2,
            )
            self.assertEqual((len(intents), len(terminals)), (1, 1))
            events = (*intents, *terminals)
            payloads = json.dumps([to_json_compatible(e.payload) for e in events])
            self.assertNotIn("Synthetic selected image", payloads)
            self.assertNotIn(base64.b64encode(self.image).decode(), payloads)

    def test_actual_worker_image_is_published_and_downloaded_from_selected_storage(self):
        self.assert_published(execute_function_tool_cli_turn(self.consume()))

    def test_native_effect_rejects_foreign_storage_before_provider_dispatch(self):
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolRunCurrentness,
        )

        current = FunctionToolRunCurrentness.native_tool_effect_currentness
        reached = []

        def foreign(owner, *, storage, **values):
            self.assertIs(storage, owner._storage)
            self.assertIsNone(storage._phase)
            state = current(owner, storage=object(), **values)
            reached.append(state)
            return state

        with patch.object(FunctionToolRunCurrentness, "native_tool_effect_currentness", foreign):
            turn = self.execute_without_image_publication()
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(reached, ["outcome_unknown"])
        self.assertFalse(self.source.native_calls.exists())

    def test_native_intent_preserves_image_publication_and_private_download(self):
        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )

        apply, claims = RunStorage.start_native_move, []

        def claim(owner, command, *, phase):
            claims.append(command)
            return apply(owner, command, phase=phase)

        with patch.object(RunStorage, "start_native_move", claim):
            self.assert_published(execute_function_tool_cli_turn(self.consume()))
        self.assertEqual(len(claims), 1)

    def test_model_after_image_retains_both_move_proofs_and_one_published_image(self):
        self.assert_published(execute_function_tool_cli_turn(self.consume()), model=True)
        request = self.source.requests()[0]
        self.assertEqual(request["tool_exchange"], [])
        _, result = json.loads(request["input"][-1]["text"])["tool_exchange"]
        self.assertEqual(result["tool_alias"], "image_generation")
        self.assertEqual(result["result"]["artifact"]["display_name"], "generated.png")
        self.assertNotIn("data_base64", request["input"][-1]["text"])

    def assert_unpublished(self, turn, state):
        self.assertIs(turn.state, state)
        self.assertEqual(self.source.native_calls.read_text(), "image.generate called\n")
        self.reader()
        view = self.service.get_turn(session_id=turn.conversation_id, turn_id=turn.turn_id)
        self.assertEqual(view.output_artifacts, ())
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            completed = reader.events.list_events_by_type(
                event_types=("kernel.conversation.turn.completed",), limit=2
            )
            self.assertEqual(completed, ())

    def execute_without_image_publication(self):
        put = LocalObjectStore.put
        image_writes = []

        def observe(owner, content):
            if content == self.image:
                image_writes.append(True)
            return put(owner, content)

        with patch.object(LocalObjectStore, "put", observe):
            turn = execute_function_tool_cli_turn(self.consume())
        self.assertEqual(image_writes, [])
        return turn

    def test_revocation_after_settlement_withholds_image_result(self):
        from branespace.app.runtime.agent_worker import session as worker_session

        send, reached, enqueued = worker_session._send_host_callback_result, [], []

        def revoke_before_delivery(**values):
            if values["request"].operation == "image_generation":
                with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                    (move,) = reader.runtime.list_moves_for_run(values["semantic_input"].run_id)
                    self.assertIs(move.state, MoveState.COMPLETED)
                    self.assertEqual(
                        len(
                            reader.events.list_events_by_type(
                                event_types=(TERMINAL,), capability_name="image.generate"
                            )
                        ),
                        1,
                    )
                authority = self.profile.image_generation.authority_scope
                with self.reopen().session() as writer:
                    revoked = ScopedPermissionGrantService(
                        grants=writer.scoped_permissions,
                        events=writer.events,
                        transactions=writer,
                    ).revoke(
                        caller_plugin_id=self.document.agent_provider_plugin_id,
                        capability_name="image.generate",
                        risk_class=RiskClass.HIGH,
                        authority_scope_schema_id=authority.schema_id,
                        authority_scope_digest=authority.digest,
                        actor_id="fixture.operator",
                    )
                self.assertTrue(revoked.grant_found)
                self.assertFalse(revoked.already_revoked)
                reached.append(True)
                enqueue = values["send_operation_result"]

                def observed(*args, **kwargs):
                    enqueued.append(True)
                    return enqueue(*args, **kwargs)

                values["send_operation_result"] = observed
            return send(**values)

        with patch.object(worker_session, "_send_host_callback_result", revoke_before_delivery):
            turn = self.execute_without_image_publication()
        self.assertEqual(reached, [True])
        self.assertEqual(enqueued, [])
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(
                reader.runtime.list_moves_for_run(turn.run_id)[0].state, MoveState.COMPLETED
            )
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.FAILED)
        self.assert_unpublished(turn, AgentSessionTurnState.FAILED)

    def test_worker_failure_after_valid_image_does_not_publish_it(self):
        self.assert_unpublished(
            self.execute_without_image_publication(), AgentSessionTurnState.FAILED
        )

    def test_invalid_digest_is_rejected_without_publishing_or_retry(self):
        self.assert_unpublished(
            self.execute_without_image_publication(), AgentSessionTurnState.FAILED
        )

    def test_unknown_provider_effect_stays_unknown_without_publication_or_retry(self):
        self.assert_unpublished(
            self.execute_without_image_publication(), AgentSessionTurnState.OUTCOME_UNKNOWN
        )

    def test_publication_rollback_does_not_expose_completed_image(self):
        publish = completion.publish_sequential_output_in_current_transaction
        reached = []

        def rollback(*args, **kwargs):
            turn = publish(*args, **kwargs)
            reached.append(turn)
            raise AgentSessionUnavailable("synthetic publication rollback")

        with patch.object(completion, "publish_sequential_output_in_current_transaction", rollback):
            turn = execute_function_tool_cli_turn(self.consume())
        self.assertEqual(len(reached), 1)
        self.assert_unpublished(turn, AgentSessionTurnState.OUTCOME_UNKNOWN)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.COMPLETED)

    def test_lost_publication_acknowledgement_retains_one_image_without_retry(self):
        session = completion.sequential_turn_session
        lost = []

        @contextmanager
        def lose(provider, **values):
            with session(provider, **values) as context:
                yield context
                terminal = context.turns.get(values["claimed"].turn_id)
            if not values.get("readonly") and terminal.state is AgentSessionTurnState.COMPLETED:
                lost.append(terminal)
                raise TransactionCommitOutcomeUnknownError("synthetic lost publication receipt")

        with patch.object(completion, "sequential_turn_session", lose):
            turn = execute_function_tool_cli_turn(self.consume())
        self.assertEqual(lost, [turn])
        self.assert_published(turn)

    def corrupt_native_proof(self, *, unclaimed_intent=False):
        turn = execute_function_tool_cli_turn(self.consume())
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED)
        with self.reopen().session() as writer, writer.transaction():
            (move,) = writer.runtime.list_moves_for_run(turn.run_id)
            if unclaimed_intent:
                event = writer.events.list_events_by_type(
                    event_types=(INTENT,), move_id=move.id, limit=1
                )[0]
                payload = {**event.payload, "move_id": str(uuid4())}
            else:
                event = writer.events.list_events_by_type(
                    event_types=(TERMINAL,), invocation_id=move.id, limit=1
                )[0]
                payload = event.payload
            writer.events.append(
                event_type=event.event_type,
                source=event.source,
                actor_id=event.actor_id,
                payload=payload,
            )
        result = inspect_function_tool_run(
            home=self.home,
            storage_provider=self.reopen(),
            job_id=turn.job_id,
            after_sequence=1,
            page_limit=1,
        )
        self.assertEqual(result["classification"], "structural_invalid", result)
        self.assertIsNone(result["record"])
        self.assertEqual(self.source.native_calls.read_text(), "image.generate called\n")

    def test_duplicate_native_terminal_before_visible_page_invalidates_completion(self):
        self.corrupt_native_proof()


class SQLiteImageTests(SelectedImageContract, unittest.TestCase):
    def setUp(self):
        self.setup_image(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLImageTests(SelectedImageContract, unittest.TestCase):
    def setUp(self):
        self.setup_image(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_unclaimed_native_intent_invalidates_selected_completion(self):
        self.corrupt_native_proof(unclaimed_intent=True)


class _NativeImageFixture(_NativeFactsFixture):
    def setUp(self):
        self.setup_image(type(self).setup_selected_fixture)


class MySQLImageTests(_NativeImageFixture, SelectedImageContract, MySQLRestoreFixture):
    fixture_type = MySQLRestoreFixture


class OracleImageTests(_NativeImageFixture, SelectedImageContract, OracleRestoreFixture):
    fixture_type = OracleRestoreFixture


class SQLServerImageTests(_NativeImageFixture, SelectedImageContract, SQLServerRestoreFixture):
    fixture_type = SQLServerRestoreFixture


if __name__ == "__main__":
    unittest.main()
