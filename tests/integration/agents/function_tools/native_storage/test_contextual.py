"""Selected contextual function-tool input through actual consent and a native worker."""

import base64
import os
import unittest
from dataclasses import asdict, replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sessions.context.function_tool_context import (
    FunctionToolTurnContextPermissionRequired,
)
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionConflict
from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.app.services.agents.sessions.lifecycle.submission import (
    submit_function_tool_cli_turn,
)
from branespace.app.services.agents.sessions.personal import projections
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.artifacts.commands import import_artifact
from branespace.app.services.artifacts.publication import (
    record_artifact_graph_in_current_transaction,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnAttachment,
    AgentSessionTurnState,
)
from branespace.kernel.domain.extensions.runtime import RunState
from branespace.kernel.domain.models.model_inference_tools import (
    MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.profiles import test_preparation
from tests.integration.agents.function_tool_preparation.storage import fixture, test_profile
from tests.integration.agents.function_tool_preparation.storage import test_live_owner as initial
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.agents.function_tools.storage.test_model import existing
from tests.integration.models.context.agent_fixture import (
    with_context_install,
    with_context_profile,
)
from tests.integration.substrate.persistence.test_conversation_storage import (
    ConversationStorageContract,
)
from tools.repository.repository_paths import REPOSITORY_ROOT

WORKER = """
def handle(request, context):
    base = context.seal_base_blocks(tuple(request['goal']))
    answer = context.invoke_bound_tool_model_inference(
        layout=(*context.conversation_history_handles, *base), generation={})
    return {'schema_version': 1, 'output': [{'type': 'text', 'text': answer.result.text}]}
"""


class SelectedContextualContract(SelectedWorkerFixture):
    execution_profile = OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE
    model_contract_id = MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID
    request_schema_id = "model.infer.request.contextual_tools.v2"
    consume = SelectedLaunchContract.consume
    no_run = initial.LiveOwnerContract.no_run
    read = initial.LiveOwnerContract.read

    def arrange_intake(self):
        SelectedWorkerFixture.arrange_intake(self)
        if not getattr(self, "with_attachment", False):
            return
        self.attachment_content = b"Synthetic contextual input, exactly as accepted."
        artifact = import_artifact(
            home=self.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
            content=self.attachment_content,
            display_name="context.txt",
            media_type="text/plain",
            command_origin="local.cli",
            storage_provider=self.provider,
        )
        self.attachment = AgentSessionTurnAttachment(
            position=1,
            artifact_id=artifact.artifact_id,
            artifact_version_id=artifact.version_id,
            content_object_id=artifact.content_object_id,
            display_name=artifact.display_name,
            media_type=artifact.media_type,
            size_bytes=artifact.content_size_bytes,
        )
        self.intake.update(attachments=(self.attachment,), attachment_egress_confirmed=True)

    def setup_contextual(self, setup):
        harness = with_context_profile(test_preparation.FunctionToolProfilePreparationTests.harness)

        def contextual(owner, **values):
            return harness(owner, **(values | {"profile": self.execution_profile}))

        with (
            patch.object(
                test_preparation.options_fixture,
                "_install",
                with_context_install(
                    test_preparation.options_fixture._install,
                    expand_tool_result=False,
                    context_limit=65536,
                ),
            ),
            patch.object(
                test_preparation.FunctionToolProfilePreparationTests, "harness", contextual
            ),
            patch.object(existing, "WORKER_SOURCE", WORKER),
            patch.object(
                fixture,
                "QUERY",
                fixture.QUERY | {"model_contract_id": self.model_contract_id},
            ),
        ):
            setup(self)

    def test_contextual_worker_publishes_its_selected_conversation(self):
        self.complete_contextual()

    def complete_contextual(self):
        custody = self.consume()
        if getattr(self, "with_steering", False):
            inputs = PendingInputs(self.home, execution=self.sessions._execution)
            update = inputs.enqueue(
                session_id=self.turn.conversation_id,
                input_id=str(uuid4()),
                mode="steer",
                target_turn_id=self.turn.turn_id,
                command={"family": "steer", "submission": {"text": "Use metric units."}},
            )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            work = reader.background_work.read_snapshot(
                limit=10, after=None, authority_scope=f"app_home:{self.home}"
            )
            self.assertEqual(work.total_count, 1)
            self.assertEqual(work.sources[0].turn.turn_id, self.turn.turn_id)
            self.assertEqual(work.sources[0].job.id, custody._turn.job_id)
        turn = execute_function_tool_cli_turn(custody)
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED, turn.reason)
        self.assertEqual(turn.execution_profile, self.execution_profile)
        requests = self.source.requests()
        self.assertEqual(len(requests), 1)
        artifacts = [block for block in requests[0]["input"] if block["type"] == "artifact"]
        expected = []
        if getattr(self, "with_attachment", False):
            expected = [
                {
                    **{
                        key: value
                        for key, value in asdict(self.attachment).items()
                        if key != "position"
                    },
                    "type": "artifact",
                    "encoding": "base64",
                    "data": base64.b64encode(self.attachment_content).decode("ascii"),
                }
            ]
        self.assertEqual(artifacts, expected)
        if getattr(self, "with_steering", False):
            self.assertIn("Use metric units.", repr(requests[0]["input"]))
            self.assertNotIn("Use metric units.", repr(requests[0]["tool_exchange"]))
            self.assertEqual(inputs.snapshot(self.turn.conversation_id)["items"], [])
            with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                updates = reader.events.list_events_by_type(
                    event_types=("kernel.conversation_inputs.model_context.selected",),
                    run_id=turn.run_id,
                )
                self.assertEqual(len(updates), 1)
                self.assertEqual(tuple(updates[0].payload["input_ids"]), (update.input_id,))
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.COMPLETED)
            intents = reader.events.list_events_by_type(
                event_types=("kernel.agent.move.model_inference.intent_recorded",),
                run_id=turn.run_id,
            )
            self.assertEqual(len(intents), 1)
            self.assertEqual(intents[0].payload["request_schema_id"], self.request_schema_id)
            self.assertEqual(reader.turns.get(turn.turn_id), turn)
        if expected:
            self.assertNotIn(expected[0]["data"], repr(self.events()))
            self.assertNotIn(self.attachment_content.decode(), repr(self.events()))
        view = self.sessions.get_turn(session_id=turn.conversation_id, turn_id=turn.turn_id)
        self.assertEqual(view.output_text_blocks, (existing.PRIVATE_OUTPUT,))
        with self.assertRaises(RuntimeError):
            execute_function_tool_cli_turn(custody)
        self.assertEqual(len(self.source.requests()), 1)

    def test_contextual_worker_discloses_only_its_accepted_attachment(self):
        self.with_attachment = True
        self.complete_contextual()

    def test_contextual_worker_retains_exact_attachment_with_new_user_steering(self):
        self.with_attachment = self.with_steering = True
        self.complete_contextual()

    def test_attachment_confirmation_and_exact_retry_selectors_are_required(self):
        self.with_attachment = True
        self.arrange_intake()
        before = self.events()
        with self.assertRaises(AgentSessionConflict):
            submit_function_tool_cli_turn(**(self.intake | {"attachment_egress_confirmed": False}))
        self.assertEqual(self.events(), before)
        first, claimed = submit_function_tool_cli_turn(**self.intake)
        before = self.events()
        duplicate, repeated_claim = submit_function_tool_cli_turn(
            **(self.intake | {"generation_id": str(uuid4())})
        )
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn, first.turn)
        self.assertIsNone(repeated_claim)
        with self.assertRaises(AgentSessionConflict):
            submit_function_tool_cli_turn(
                **(
                    self.intake
                    | {"attachments": (replace(self.attachment, artifact_version_id=str(uuid4())),)}
                )
            )
        self.assertEqual(self.events(), before)
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.turns.get(claimed.turn_id), claimed)
            self.assertEqual(reader.runtime.list_jobs(), ())

    def test_foreign_unowned_and_cross_parent_artifacts_fail_before_object_access(self):
        self.with_attachment = True
        self.arrange_intake()
        foreign = ConversationStorageContract.provision_scope(self)
        candidates = []
        for owned in (True, False):
            with self.provider.session() as session, session.transaction() as scope:
                registry = BraneRegistryService(
                    branes=session.branes,
                    relations=session.relations,
                    events=session.events,
                    transactions=session.transactions,
                )
                stored = LocalObjectStore(root=self.home / "objects").put(self.attachment_content)
                graph = record_artifact_graph_in_current_transaction(
                    registry=registry,
                    scope=scope,
                    stored_object=stored,
                    actor_id=foreign.principal_id,
                )
                if owned:
                    record_resource_ownership(
                        registry=registry,
                        ownership=session.ownership,
                        transaction_scope=scope,
                        principal_scope=foreign,
                        resource_id=graph.artifact.id,
                        actor_id=foreign.principal_id,
                    )
                candidates.append(
                    replace(
                        self.attachment,
                        artifact_id=graph.artifact.id,
                        artifact_version_id=graph.version.id,
                    )
                )
        candidates.append(replace(self.attachment, artifact_version_id=graph.version.id))
        before = self.events()
        for candidate in candidates:
            with (
                self.subTest(candidate=candidate.artifact_id),
                patch.object(
                    LocalObjectStore,
                    "inspect_metadata",
                    side_effect=AssertionError("private object read"),
                ) as read,
            ):
                with self.assertRaises(AgentSessionConflict):
                    submit_function_tool_cli_turn(**(self.intake | {"attachments": (candidate,)}))
                read.assert_not_called()
        self.assertEqual(self.events(), before)
        self.assertEqual(self.source.requests(), [])

    def test_context_grant_revocation_denies_attachment_bytes_before_preparation(self):
        self.with_attachment = True
        self.arrange_intake()
        _, self.turn = submit_function_tool_cli_turn(**self.intake)
        grant = next(
            item.grant
            for item in self.grant_owner.inspect().requirements
            if item.role == "conversation_context"
        )
        with self.provider.session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions, events=session.events, transactions=session
            ).revoke(**asdict(grant), actor_id="fixture.operator")
        before = self.events()
        with patch.object(
            LocalObjectStore, "get_bounded", side_effect=AssertionError("private bytes")
        ) as read:
            with self.assertRaises(FunctionToolTurnContextPermissionRequired):
                self.prepare_context()
            read.assert_not_called()
        self.assertEqual(self.events(), before)
        self.assertEqual(self.source.requests(), [])

    def test_lost_attachment_after_preparation_denies_initial_consent_without_replay(self):
        self.with_attachment = True
        owner = self.prepare_owner()
        objects = LocalObjectStore(root=self.home / "objects")
        self.assertTrue(objects.delete(ObjectId(self.attachment.content_object_id)))
        with patch(initial._PRESENTER, return_value=True):
            result = owner.present_and_consume()
        self.assertIsNone(result.custody)
        self.assertNotEqual(result.state.value, "initialized")
        self.no_run()
        objects.put(self.attachment_content)
        with self.assertRaises(initial.owners.FunctionToolInitialOwnerUnavailable):
            owner.present_and_consume()
        duplicate, claim = submit_function_tool_cli_turn(**self.intake)
        self.assertTrue(duplicate.duplicate)
        self.assertIsNone(claim)
        self.no_run()

    def test_attachment_consent_lost_acknowledgement_never_replays(self):
        self.with_attachment = True
        initial.LiveOwnerContract.test_approval_lost_acknowledgement_never_consumes_or_reprompts(
            self
        )

    def test_attachment_loss_after_consumption_blocks_one_use_launch(self):
        self.with_attachment = True
        custody = self.consume()
        accepted = custody._turn
        objects = LocalObjectStore(root=self.home / "objects")
        self.assertTrue(objects.delete(ObjectId(self.attachment.content_object_id)))
        terminal = execute_function_tool_cli_turn(custody)
        self.assertIs(terminal.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        objects.put(self.attachment_content)
        with self.assertRaises(RuntimeError):
            execute_function_tool_cli_turn(custody)
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(accepted.run_id), ())
            self.assertEqual(len(reader.runtime.list_jobs()), 1)
            self.assertEqual(reader.turns.get(accepted.turn_id).run_id, accepted.run_id)

    def read_after_turn_advances(self, *, whole_session):
        self.with_attachment = True
        self.arrange_intake()
        _, self.turn = submit_function_tool_cli_turn(**self.intake)
        observe = projections._observe_usage
        advanced = []

        def observe_and_advance(service, records, views):
            result = observe(service, records, views)
            self.assertEqual(advanced, [])
            advanced.append(
                self.sessions.cancel_turn(
                    session_id=self.turn.conversation_id,
                    turn_id=self.turn.turn_id,
                    command_origin="local.cli",
                    authority_scope=f"app_home:{self.home}",
                    idempotency_key=str(uuid4()),
                )
            )
            return result

        with patch.object(projections, "_observe_usage", observe_and_advance):
            view = (
                self.sessions.get_session(session_id=self.turn.conversation_id).turns[0]
                if whole_session
                else self.sessions.get_turn(
                    session_id=self.turn.conversation_id, turn_id=self.turn.turn_id
                )
            )
        self.assertEqual(len(advanced), 1)
        self.assertEqual(view.state, "cancellation_requested")
        self.assertEqual(
            view.attachments[0].artifact_version_id, self.attachment.artifact_version_id
        )
        self.assertEqual(self.source.requests(), [])

    def test_turn_read_materializes_current_attachment_authority_after_progress(self):
        self.read_after_turn_advances(whole_session=False)

    def test_session_read_materializes_current_attachment_authority_after_progress(self):
        self.read_after_turn_advances(whole_session=True)


class SQLiteContextualTests(SelectedContextualContract, unittest.TestCase):
    def setUp(self):
        self.setup_contextual(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLContextualTests(SelectedContextualContract, unittest.TestCase):
    def setUp(self):
        self.setup_contextual(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen


class RequiredContextLaunchContract(SelectedWorkerFixture):
    execution_profile = CONTEXTUAL_FUNCTION_TOOLS_PROFILE
    model_contract_id = MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_ID
    request_schema_id = "model.infer.request.contextual_tools.v1"
    consume = SelectedLaunchContract.consume
    arrange_intake = SelectedContextualContract.arrange_intake
    setup_contextual = SelectedContextualContract.setup_contextual
    complete_contextual = SelectedContextualContract.complete_contextual

    def test_mandatory_attachment_profile_preserves_selected_custody_and_publication(self):
        self.with_attachment = True
        self.complete_contextual()


class SQLiteRequiredContextTests(RequiredContextLaunchContract, unittest.TestCase):
    def setUp(self):
        self.setup_contextual(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLRequiredContextTests(RequiredContextLaunchContract, unittest.TestCase):
    def setUp(self):
        self.setup_contextual(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen
