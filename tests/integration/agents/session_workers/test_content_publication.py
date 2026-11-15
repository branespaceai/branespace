from __future__ import annotations

import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.conversations.messages.commands import create_text_message
from branespace.app.services.agents.conversations.messages.message_graph import (
    record_text_blocks_message_for_conversation,
)
from branespace.app.services.artifacts import import_artifact
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sessions.session_turns import new_worker_generation_id
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text_blocks,
)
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

TEXT = "Content shared across deletion and publication"
CONTENT = message_content_bytes_from_text_blocks((TEXT,))
COMMAND = {"command_origin": "local.http", "authority_scope": AUTHORITY_SCOPE}


class ContentPublicationDeletionTests(unittest.TestCase):
    def test_deletion_between_preparation_and_graph_commit_preserves_new_content(self):
        for producer in ("turn", "message", "conversation", "artifact", "completion"):
            with self.subTest(producer=producer), tempfile.TemporaryDirectory() as directory:
                service, preset_id, revision = configured_service(Path(directory))
                original = service.create_session(idempotency_key="original", **COMMAND).session
                submitted = service.submit_turn(
                    session_id=original.session_id,
                    preset_id=preset_id,
                    preset_revision=revision,
                    text_blocks=(TEXT,),
                    model_id=None,
                    idempotency_key="original-turn",
                    **COMMAND,
                ).turn
                service.cancel_turn(
                    session_id=original.session_id,
                    turn_id=submitted.turn_id,
                    idempotency_key="cancel-original",
                    **COMMAND,
                )
                service.archive_session(
                    session_id=original.session_id,
                    idempotency_key="archive-original",
                    **COMMAND,
                )
                target = service.create_session(idempotency_key="target", **COMMAND).session
                text_blocks = [TEXT]
                publish = self._producer(
                    service, preset_id, revision, target.session_id, producer, text_blocks
                )
                transaction = SQLiteUnitOfWork.transaction
                deleted = False

                @contextmanager
                def delete_before_publisher_lock(
                    manager,
                    service=service,
                    original=original,
                    transaction=transaction,
                    text_blocks=text_blocks,
                    **options,
                ):
                    nonlocal deleted
                    if not deleted:
                        deleted = True
                        service.delete_archived_session(
                            session_id=original.session_id,
                            idempotency_key="delete-original",
                            **COMMAND,
                        )
                        self.assertFalse(
                            LocalObjectStore(root=service.app_home / "objects").exists(
                                ObjectId.from_bytes(CONTENT)
                            )
                        )
                        # A caller's mutable request must not change the bytes
                        # already captured by the acceptance digest.
                        text_blocks[:] = ["changed while waiting for the writer"]
                    with transaction(manager, **options) as scope:
                        yield scope

                with patch.object(SQLiteUnitOfWork, "transaction", delete_before_publisher_lock):
                    publish()
                self.assertTrue(deleted)
                objects = LocalObjectStore(root=service.app_home / "objects")
                self.assertEqual(objects.get(ObjectId.from_bytes(CONTENT)), CONTENT)
                with closing(connect_database(database_path(service.app_home))) as connection:
                    references = connection.execute(
                        "SELECT COUNT(*) FROM relation_participants "
                        "WHERE target_type = 'object' AND target_id = ?",
                        (ObjectId.from_bytes(CONTENT).value,),
                    ).fetchone()[0]
                self.assertGreater(references, 0)

    def _producer(self, service, preset_id, revision, session_id, producer, text_blocks):
        if producer == "turn":
            return lambda: service.submit_turn(
                session_id=session_id,
                preset_id=preset_id,
                preset_revision=revision,
                text_blocks=text_blocks,
                model_id=None,
                idempotency_key="new-turn",
                **COMMAND,
            )
        if producer == "message":
            return lambda: record_text_blocks_message_for_conversation(
                storage_provider=SQLiteConversationStorageProvider(database_path(service.app_home)),
                app_home=service.app_home,
                conversation_id=session_id,
                text_blocks=(TEXT,),
                actor_id=None,
            )
        if producer == "conversation":
            return lambda: create_text_message(
                home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
                text=TEXT,
                command_origin="local.cli",
                storage_provider=SQLiteConversationStorageProvider(database_path(service.app_home)),
            )
        if producer == "artifact":
            return lambda: import_artifact(
                home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
                content=CONTENT,
                display_name="shared.json",
                media_type="application/json",
                command_origin="local.cli",
            )
        service.submit_turn(
            session_id=session_id,
            preset_id=preset_id,
            preset_revision=revision,
            text_blocks=("A different input",),
            model_id=None,
            idempotency_key="new-turn",
            **COMMAND,
        )
        generation = new_worker_generation_id()
        claimed = service.claim_next_turn(generation_id=generation)
        history = service.read_bounded_conversation_history(
            claimed=claimed,
            generation_id=generation,
            authority_revalidator=lambda _, _scope: None,
        )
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
                "goal": [{"type": "text", "text": "A different input"}],
            },
        )
        result = finish_canonical_agent_run(fixture, outcome="completed")
        return lambda: service.complete_turn(
            claimed=claimed,
            generation_id=generation,
            response_payload={
                "schema_version": 1,
                "job_id": result.lifecycle.job_id,
                "run_id": result.lifecycle.run_id,
                "move_id": result.lifecycle.move_id,
                "output": [{"type": "text", "text": TEXT}],
            },
            agent_run_invocation_id=result.invocation_id,
            model_invocation_terminal_event_id=result.model_terminal_event_id,
            model_input_message_ids=tuple(message.message_id for message in history.messages),
            agent_run_authority_scope=AUTHORITY_SCOPE,
        )


if __name__ == "__main__":
    unittest.main()
