from __future__ import annotations

import base64
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.sessions import (
    AgentSessionConflict,
    AgentSessionNotFound,
    AgentSessionService,
    AgentSessionUnavailable,
)
from branespace.app.services.artifacts import import_artifact
from branespace.app.services.artifacts.publication import (
    CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
    CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
    AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
    AgentSessionTurnAttachment,
    new_worker_generation_id,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.objects import ObjectId
from tests.support.agents.runs.session_facts import (
    begin_canonical_agent_run,
    finish_canonical_agent_run,
)
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    CORE_PLUGIN_SOURCE_ROOT,
    configured_service,
)


class DurableAgentSessionServiceTests(unittest.TestCase):
    def test_input_origin_is_exact_per_conversation_and_survives_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            artifact = import_artifact(
                home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
                content=b"image bytes",
                display_name="photo.png",
                media_type="image/png",
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
            attachment = AgentSessionTurnAttachment(
                position=1,
                artifact_id=artifact.artifact_id,
                artifact_version_id=artifact.version_id,
                content_object_id=artifact.content_object_id,
                display_name=artifact.display_name,
                media_type=artifact.media_type,
                size_bytes=artifact.content_size_bytes,
            )

            def submit(session_id: str, key: str):
                return service.submit_turn(
                    session_id=session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    model_id=None,
                    text_blocks=("Look at the image.",),
                    attachments=(attachment,),
                    attachment_egress_confirmed=True,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=key,
                ).turn

            first_session = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="origin-session",
            ).session.session_id
            first = submit(first_session, "origin-first")
            self.assertTrue(first.attachments[0].is_first_appearance)
            service.cancel_turn(
                session_id=first_session,
                turn_id=first.turn_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="origin-cancel",
            )
            inherited = submit(first_session, "origin-inherited")
            self.assertFalse(inherited.attachments[0].is_first_appearance)
            reopened = AgentSessionService(
                app_home=service.app_home, plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,)
            )
            self.assertTrue(
                reopened.get_turn(session_id=first_session, turn_id=first.turn_id)
                .attachments[0]
                .is_first_appearance
            )
            self.assertFalse(
                reopened.get_turn(session_id=first_session, turn_id=inherited.turn_id)
                .attachments[0]
                .is_first_appearance
            )
            other_session = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="origin-other-session",
            ).session.session_id
            self.assertTrue(
                submit(other_session, "origin-other").attachments[0].is_first_appearance
            )

            with patch(
                "branespace.app.services.agents.sessions.personal.storage.PersonalTurnAccess.first_appearance_attachment_versions",
                side_effect=OSError("unavailable"),
            ):
                unproved = reopened.get_turn(session_id=first_session, turn_id=first.turn_id)
            self.assertIsNone(unproved.attachments[0].is_first_appearance)
            self.assertEqual(unproved.submitted_text_blocks, first.submitted_text_blocks)

    def test_historical_artifact_turn_publishes_reopens_and_reads_exact_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="artifact-create",
            )
            with (
                patch(
                    "branespace.app.services.agents.sessions.personal.submission.AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE",
                    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
                ),
                patch(
                    "branespace.app.services.agents.sessions.personal.submission.SELECTED_SINGLE_MOVE_PROFILES",
                    (AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,),
                ),
            ):
                submitted = service.submit_turn(
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    model_id=None,
                    text_blocks=("Create a one-page PDF about John von Neumann.",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key="artifact-submit",
                ).turn
            generation_id = new_worker_generation_id()
            claimed = service.claim_next_turn(generation_id=generation_id)
            self.assertIsNotNone(claimed)
            assert claimed is not None
            self.assertEqual(
                claimed.execution_profile,
                AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
            )
            history = service.read_bounded_conversation_history(
                claimed=claimed,
                generation_id=generation_id,
                authority_revalidator=lambda _permissions, _scope: None,
            )
            with patch(
                "branespace.app.services.agents.runs.core.bindings."
                "AGENT_RUN_LIVE_SINGLE_MOVE_EXECUTION_PROFILES",
                AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES,
            ):
                fixture = begin_canonical_agent_run(
                    app_home=service.app_home,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=f"agent-session-turn-{claimed.turn_id}",
                    agent_provider_id=claimed.selection.agent_provider_id,
                    model_provider_id=claimed.selection.model_provider_id,
                    model_id=claimed.selection.model_id,
                    execution_profile=claimed.execution_profile,
                    request_payload={
                        "schema_version": 1,
                        "goal": [
                            {
                                "type": "text",
                                "text": "Create a one-page PDF about John von Neumann.",
                            }
                        ],
                    },
                )
            result = finish_canonical_agent_run(fixture, outcome="completed")
            lifecycle = result.lifecycle
            pdf = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\n%%EOF\n"
            service.complete_turn(
                claimed=claimed,
                generation_id=generation_id,
                response_payload={
                    "schema_version": 1,
                    "job_id": lifecycle.job_id,
                    "run_id": lifecycle.run_id,
                    "move_id": lifecycle.move_id,
                    "output": [
                        {
                            "type": "text",
                            "text": "Created and attached john-von-neumann.pdf.",
                        }
                    ],
                    "artifacts": [
                        {
                            "display_name": "john-von-neumann.pdf",
                            "media_type": "application/pdf",
                            "content_base64": base64.b64encode(pdf).decode("ascii"),
                        }
                    ],
                },
                agent_run_invocation_id=result.invocation_id,
                model_invocation_terminal_event_id=result.model_terminal_event_id,
                model_input_message_ids=tuple(message.message_id for message in history.messages),
                agent_run_authority_scope=AUTHORITY_SCOPE,
            )

            reopened_service = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            reopened = reopened_service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )
            self.assertIsNone(reopened.output_artifacts_error)
            self.assertEqual(len(reopened.output_artifacts), 1)
            artifact = reopened.output_artifacts[0]
            content = reopened_service.read_artifact_content(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
                artifact_version_id=artifact.artifact_version_id,
            )
            # A generated file reused as a later input still belongs to its original message.
            reused = reopened_service.submit_turn(
                session_id=submitted.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Review this PDF.",),
                attachments=(
                    AgentSessionTurnAttachment(
                        position=1,
                        artifact_id=artifact.artifact_id,
                        artifact_version_id=artifact.artifact_version_id,
                        content_object_id=artifact.content_object_id,
                        display_name=artifact.display_name,
                        media_type=artifact.media_type,
                        size_bytes=artifact.size_bytes,
                    ),
                ),
                attachment_egress_confirmed=True,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="reuse-generated",
            ).turn
            self.assertFalse(reused.attachments[0].is_first_appearance)
            reopened_service.cancel_turn(
                session_id=submitted.session_id,
                turn_id=reused.turn_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="cancel-reuse-generated",
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                grouping_relations_before_delete = connection.execute(
                    "SELECT COUNT(*) FROM relations WHERE relation_type = ?",
                    (CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,),
                ).fetchone()[0]
            reopened_service.archive_session(
                session_id=submitted.session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="artifact-archive",
            )
            deletion = reopened_service.delete_archived_session(
                session_id=submitted.session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="artifact-delete",
            )
            with self.assertRaises(AgentSessionNotFound):
                reopened_service.get_turn(
                    session_id=submitted.session_id,
                    turn_id=submitted.turn_id,
                )
            retained_content = LocalObjectStore(root=service.app_home / "objects").get(
                ObjectId(artifact.content_object_id)
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                grouping_relations_after_delete = connection.execute(
                    "SELECT COUNT(*) FROM relations WHERE relation_type = ?",
                    (CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,),
                ).fetchone()[0]
                artifact_relations_after_delete = connection.execute(
                    "SELECT COUNT(*) FROM relations WHERE relation_type IN (?, ?)",
                    (
                        CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
                        CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
                    ),
                ).fetchone()[0]

        self.assertEqual(artifact.display_name, "john-von-neumann.pdf")
        self.assertEqual(artifact.media_type, "application/pdf")
        self.assertEqual(artifact.size_bytes, len(pdf))
        self.assertEqual(content.content, pdf)
        self.assertEqual(grouping_relations_before_delete, 1)
        self.assertFalse(deletion.content_cleanup_pending)
        self.assertEqual(grouping_relations_after_delete, 0)
        self.assertEqual(artifact_relations_after_delete, 2)
        self.assertEqual(retained_content, pdf)

    def test_contextual_turn_requires_confirmation_and_materializes_exact_local_artifact(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            content = b"exact private attachment bytes"
            imported = import_artifact(
                home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
                content=content,
                display_name="evidence.png",
                media_type="image/png",
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
            foreign = import_artifact(
                home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
                content=b"foreign private attachment bytes",
                display_name="foreign.png",
                media_type="image/png",
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
            attachment = AgentSessionTurnAttachment(
                position=1,
                artifact_id=imported.artifact_id,
                artifact_version_id=imported.version_id,
                content_object_id=imported.content_object_id,
                display_name=imported.display_name,
                media_type=imported.media_type,
                size_bytes=imported.content_size_bytes,
            )
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="contextual-create",
            )
            with self.assertRaisesRegex(
                AgentSessionConflict,
                "confirmation must match the accepted attachments",
            ):
                service.submit_turn(
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    model_id=None,
                    text_blocks=("Inspect this evidence.",),
                    attachments=(attachment,),
                    attachment_egress_confirmed=False,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key="contextual-unconfirmed",
                )

            submitted = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Inspect this evidence.",),
                attachments=(attachment,),
                attachment_egress_confirmed=True,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="contextual-confirmed",
            )
            generation_id = new_worker_generation_id()
            claimed = service.claim_next_turn(generation_id=generation_id)
            self.assertIsNotNone(claimed)
            assert claimed is not None
            request_blocks = service.read_submitted_request_blocks(
                authority_revalidator=lambda session, scope: session.require_participants(scope),
                claimed=claimed,
                generation_id=generation_id,
            )
            reopened_service = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            reopened = reopened_service.get_turn(
                session_id=created.session.session_id,
                turn_id=submitted.turn.turn_id,
            )
            attachment_content = reopened_service.read_artifact_content(
                session_id=created.session.session_id,
                turn_id=submitted.turn.turn_id,
                artifact_version_id=attachment.artifact_version_id,
            )
            with self.assertRaises(AgentSessionNotFound):
                reopened_service.read_artifact_content(
                    session_id=created.session.session_id,
                    turn_id=submitted.turn.turn_id,
                    artifact_version_id=foreign.version_id,
                )
            other = reopened_service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="contextual-foreign-session",
            )
            foreign_turn = reopened_service.submit_turn(
                session_id=other.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("A different session turn.",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="contextual-foreign-turn",
            ).turn
            with self.assertRaises(AgentSessionNotFound):
                reopened_service.read_artifact_content(
                    session_id=created.session.session_id,
                    turn_id=foreign_turn.turn_id,
                    artifact_version_id=attachment.artifact_version_id,
                )
            with closing(connect_database(database_path(service.app_home))) as connection:
                relations = SQLiteRelationStore(connection)
                input_relations = relations.list_relations_for_target_by_types(
                    target_type="brane",
                    target_id=submitted.turn.turn_id,
                    relation_types=(CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,),
                    limit=2,
                )
                self.assertEqual(len(input_relations), 1)
                with connection:
                    connection.execute(
                        """
                        UPDATE relation_participants
                        SET target_id = ?
                        WHERE relation_id = ? AND role = 'artifact_version'
                        """,
                        (
                            foreign.version_id,
                            input_relations[0].id,
                        ),
                    )
            with self.assertRaises(AgentSessionUnavailable) as drifted:
                reopened_service.read_artifact_content(
                    session_id=created.session.session_id,
                    turn_id=submitted.turn.turn_id,
                    artifact_version_id=attachment.artifact_version_id,
                )
            reopened_service.archive_session(
                session_id=created.session.session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="contextual-content-archive",
            )
            with self.assertRaises(AgentSessionNotFound):
                reopened_service.read_artifact_content(
                    session_id=created.session.session_id,
                    turn_id=submitted.turn.turn_id,
                    artifact_version_id=attachment.artifact_version_id,
                )

        self.assertEqual(
            claimed.execution_profile,
            AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
        )
        self.assertTrue(submitted.turn.attachment_egress_confirmed)
        for projected in (submitted.turn.attachments[0], reopened.attachments[0]):
            self.assertEqual(projected.position, attachment.position)
            self.assertEqual(projected.artifact_id, attachment.artifact_id)
            self.assertEqual(projected.artifact_version_id, attachment.artifact_version_id)
            self.assertEqual(projected.content_object_id, attachment.content_object_id)
            self.assertEqual(projected.display_name, attachment.display_name)
            self.assertEqual(projected.media_type, attachment.media_type)
            self.assertEqual(projected.size_bytes, attachment.size_bytes)
        self.assertEqual(request_blocks[0], {"type": "text", "text": "Inspect this evidence."})
        self.assertEqual(request_blocks[1]["type"], "artifact")
        self.assertEqual(request_blocks[1]["artifact_version_id"], imported.version_id)
        self.assertEqual(base64.b64decode(request_blocks[1]["data"]), content)
        self.assertEqual(attachment_content.content, content)
        self.assertEqual(attachment_content.display_name, "evidence.png")
        self.assertEqual(attachment_content.media_type, "image/png")
        self.assertNotIn(content.decode("ascii"), str(drifted.exception))


if __name__ == "__main__":
    unittest.main()
