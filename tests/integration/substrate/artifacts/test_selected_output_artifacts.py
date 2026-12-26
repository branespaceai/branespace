"""Real foreground publication and private generated-artifact HTTP reads."""

import base64
import os
import shutil
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.sessions import AgentSessionService, AgentSessionUnavailable
from branespace.app.services.agents.sessions.lifecycle import completion
from branespace.app.services.agents.sessions.personal import projections
from branespace.app.services.agents.sessions.personal.artifacts import read_output_artifacts
from branespace.app.services.agents.sessions.personal.storage import personal_turn_session
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.agents.function_tool_approval.review import test_cli_review as review
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.agents.sessions.http_session_fixtures import AUTHORIZATION, PATH, route_app
from tests.integration.relevance.context.test_multimodal_embedding import image_material
from tests.support.plugins.catalog import CORE_PLUGIN_SOURCE_ROOT


class SelectedOutputArtifactContract(SelectedWorkerFixture):
    setup_worker = SelectedLaunchContract.setup_worker
    consume = SelectedLaunchContract.consume
    terminal = review.FunctionToolCliReviewTests.terminal

    def publish_image(self, *, content=None, filename="generated.png"):
        custody = self.consume()
        workspace = custody._prepared.operation_workspace
        self.assertIsNotNone(workspace)
        self.image = (
            base64.b64decode(image_material()["data_base64_chunks"][0])
            if content is None
            else content
        )
        # A synthetic producer writes the private workspace; the real collector,
        # worker, completion proof and conversation publication run unchanged.
        model = FunctionToolWorkerHostSession.invoke_bound_tool_model_inference

        def produce(host, **values):
            result = model(host, **values)
            (workspace.outputs / filename).write_bytes(self.image)
            return result

        with patch.object(
            FunctionToolWorkerHostSession, "invoke_bound_tool_model_inference", produce
        ):
            turn = execute_function_tool_cli_turn(custody)
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED)
        read_catalog = self.home / "artifact-reader-catalog"
        for name in ("core.conversations", "core.artifacts"):
            shutil.copytree(CORE_PLUGIN_SOURCE_ROOT / name, read_catalog / name)
        self.read_roots = (self.root, read_catalog)
        self.service = AgentSessionService(
            app_home=self.home, plugin_source_roots=self.read_roots, storage_provider=self.reopen()
        )
        self.addCleanup(self.service.close)
        return turn

    def output(self, turn):
        view = self.service.get_turn(session_id=turn.conversation_id, turn_id=turn.turn_id)
        (artifact,) = view.output_artifacts
        return artifact

    def client(self):
        return TestClient(route_app(AppAgentSessionEndpoint(service=self.service, worker=None)))

    def path(self, turn, artifact):
        return (
            f"{PATH}/{turn.conversation_id}/turns/{turn.turn_id}/artifacts/"
            f"{artifact.artifact_version_id}/content"
        )

    def edit_projection(self, statement, values):
        with self.reopen().session() as session, session.transaction():
            if type(session._connection).__module__.startswith("psycopg"):
                statement = statement.replace("?", "%s")
            session._connection.execute(statement, values)

    def archive(self, turn):
        self.service.archive_session(
            session_id=turn.conversation_id,
            command_origin="local.cli",
            authority_scope="synthetic.artifact.reader",
            idempotency_key=str(uuid4()),
        )

    def test_real_workspace_output_is_published_displayed_and_downloaded(self):
        turn = self.publish_image()
        artifact = self.output(turn)
        self.assertEqual(artifact.display_name, "generated.png")
        direct = self.service.read_artifact_content(
            session_id=turn.conversation_id,
            turn_id=turn.turn_id,
            artifact_version_id=artifact.artifact_version_id,
        )
        self.assertEqual(direct.content, self.image)
        with self.client() as client:
            metadata = client.get(
                f"{PATH}/{turn.conversation_id}/turns/{turn.turn_id}",
                headers=AUTHORIZATION,
            )
            self.assertEqual(metadata.status_code, 200, metadata.text)
            self.assertEqual(
                metadata.json()["output_artifacts"][0]["artifact_id"], artifact.artifact_id
            )
            result = client.get(self.path(turn, artifact), headers=AUTHORIZATION)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.content, self.image)
        self.assertEqual(result.headers["content-type"], "image/png")
        self.assertEqual(len(self.source.requests()), 1)

    def test_empty_workspace_file_remains_a_bounded_download(self):
        turn = self.publish_image(content=b"", filename="empty.txt")
        artifact = self.output(turn)
        with self.client() as client:
            response = client.get(self.path(turn, artifact), headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.content, b"")
        self.assertEqual(response.headers["content-length"], "0")

    def test_missing_owner_denies_metadata_and_bytes_before_object_read(self):
        turn = self.publish_image()
        artifact = self.output(turn)
        self.edit_projection(
            "DELETE FROM resource_ownerships WHERE resource_id=?", (artifact.artifact_id,)
        )
        with (
            self.client() as client,
            patch.object(
                LocalObjectStore, "get_bounded", side_effect=AssertionError("read unowned bytes")
            ),
        ):
            for path in (
                self.path(turn, artifact),
                f"{PATH}/{turn.conversation_id}/turns/{turn.turn_id}",
            ):
                response = client.get(path, headers=AUTHORIZATION)
                self.assertEqual(response.status_code, 503, response.text)
                self.assertNotIn(artifact.artifact_id, response.text)
                self.assertNotIn("generated.png", response.text)

    def test_missing_generated_graph_denies_content_before_object_read(self):
        turn = self.publish_image()
        artifact = self.output(turn)
        self.edit_projection(
            "DELETE FROM relations WHERE relation_type=?",
            ("core.conversation.turn.generated_artifact_version",),
        )
        with (
            self.client() as client,
            patch.object(
                LocalObjectStore, "get_bounded", side_effect=AssertionError("read unproven bytes")
            ),
        ):
            response = client.get(self.path(turn, artifact), headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn(artifact.artifact_id, response.text)

    def test_foreign_conversation_and_unknown_version_do_not_resolve_artifact(self):
        turn = self.publish_image()
        artifact = self.output(turn)
        other = self.service.create_session(
            command_origin="local.cli",
            authority_scope="synthetic.artifact.reader",
            idempotency_key=str(uuid4()),
        ).session.session_id
        with (
            self.client() as client,
            patch.object(
                LocalObjectStore, "get_bounded", side_effect=AssertionError("read mismatched bytes")
            ),
        ):
            for path in (
                self.path(turn, artifact).replace(turn.conversation_id, other),
                self.path(turn, artifact).replace(artifact.artifact_version_id, str(uuid4())),
            ):
                response = client.get(path, headers=AUTHORIZATION)
                self.assertEqual(response.status_code, 404, response.text)

    def test_archive_during_content_read_withholds_response(self):
        turn = self.publish_image()
        artifact = self.output(turn)
        read = LocalObjectStore.get_bounded
        observed = []

        def archive(store, *args, **kwargs):
            content = read(store, *args, **kwargs)
            if args[0].value == artifact.content_object_id and not observed:
                observed.append(True)
                self.archive(turn)
            return content

        with self.client() as client, patch.object(LocalObjectStore, "get_bounded", archive):
            response = client.get(self.path(turn, artifact), headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 404, response.text)
        self.assertNotIn(self.image, response.content)
        self.assertEqual(observed, [True])

    def test_owner_loss_during_content_read_withholds_response(self):
        turn = self.publish_image()
        artifact = self.output(turn)
        read = LocalObjectStore.get_bounded
        observed = []

        def remove_owner(store, *args, **kwargs):
            content = read(store, *args, **kwargs)
            self.edit_projection(
                "DELETE FROM resource_ownerships WHERE resource_id=?", (artifact.artifact_id,)
            )
            observed.append(True)
            return content

        with self.client() as client, patch.object(LocalObjectStore, "get_bounded", remove_owner):
            response = client.get(self.path(turn, artifact), headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn(self.image, response.content)
        self.assertEqual(observed, [True])

    def test_unauthenticated_content_request_does_not_read_objects(self):
        turn = self.publish_image()
        artifact = self.output(turn)
        with (
            self.client() as client,
            patch.object(
                LocalObjectStore, "get_bounded", side_effect=AssertionError("unauthenticated read")
            ),
        ):
            response = client.get(self.path(turn, artifact))
        self.assertEqual(response.status_code, 401, response.text)

    def withhold_metadata_after_observation(self, *, whole_session):
        turn = self.publish_image()
        artifact = self.output(turn)
        observe = projections._observe_usage
        reached = []

        def remove_owner(*args):
            views = observe(*args)
            self.edit_projection(
                "DELETE FROM resource_ownerships WHERE resource_id=?", (artifact.artifact_id,)
            )
            reached.append(True)
            return views

        path = f"{PATH}/{turn.conversation_id}"
        if not whole_session:
            path += f"/turns/{turn.turn_id}"
        with self.client() as client, patch.object(projections, "_observe_usage", remove_owner):
            response = client.get(path, headers=AUTHORIZATION)
        self.assertEqual(reached, [True])
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn(artifact.artifact_id, response.text)
        self.assertNotIn("generated.png", response.text)

    def test_owner_loss_during_usage_observation_withholds_turn_metadata(self):
        self.withhold_metadata_after_observation(whole_session=False)

    def test_owner_loss_during_usage_observation_withholds_session_metadata(self):
        self.withhold_metadata_after_observation(whole_session=True)

    def test_malformed_output_metadata_is_content_free_unavailable(self):
        turn = self.publish_image()
        with personal_turn_session(
            self.service._execution, readonly=True, profiles=self.service._execution.view_profiles
        ) as context:
            current = context.turns.require(turn.turn_id)
            event = context.session.events.get_event(current.latest_event_id)
            for entry in (None, {"unexpected_field": "synthetic-private-value"}):
                invalid = replace(event, payload={**event.payload, "output_artifacts": [entry]})
                with (
                    self.subTest(entry=entry),
                    patch.object(context.session.events, "get_event", return_value=invalid),
                    self.assertRaises(AgentSessionUnavailable) as failure,
                ):
                    read_output_artifacts(context, current)
                self.assertNotIn("synthetic-private", str(failure.exception))

    def test_lost_publication_acknowledgement_preserves_one_downloadable_artifact(self):
        owner = completion.sequential_turn_session
        lost = []

        @contextmanager
        def lose(provider, **values):
            with owner(provider, **values) as context:
                yield context
                terminal = context.turns.get(values["claimed"].turn_id)
            if not values.get("readonly") and terminal.state is AgentSessionTurnState.COMPLETED:
                lost.append(terminal)
                raise TransactionCommitOutcomeUnknownError(
                    "synthetic artifact commit acknowledgement loss"
                )

        with patch.object(completion, "sequential_turn_session", lose):
            turn = self.publish_image()
        self.assertEqual(lost, [turn])
        artifact = self.output(turn)
        with self.client() as client:
            response = client.get(self.path(turn, artifact), headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.content, self.image)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                len(
                    session.events.list_events_by_type(
                        event_types=("kernel.conversation.turn.completed",)
                    )
                ),
                1,
            )


class SQLiteSelectedOutputArtifactTests(SelectedOutputArtifactContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen

    def test_default_sqlite_service_uses_the_same_private_artifact_reader(self):
        turn = self.publish_image()
        self.service = AgentSessionService(app_home=self.home, plugin_source_roots=self.read_roots)
        self.addCleanup(self.service.close)
        artifact = self.output(turn)
        with self.client() as client:
            response = client.get(self.path(turn, artifact), headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.content, self.image)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedOutputArtifactTests(SelectedOutputArtifactContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_real_workspace_output_is_published_displayed_and_downloaded(self):
        with patch("sqlite3.connect", side_effect=AssertionError("opened Core SQLite")):
            super().test_real_workspace_output_is_published_displayed_and_downloaded()
        self.assertFalse(database_path(self.home).exists())
