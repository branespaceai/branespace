from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack, closing, contextmanager
from functools import partial
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.conversations.messages.commands import create_text_message
from branespace.app.services.agents.conversations.messages.message_graph import (
    record_text_blocks_message_for_conversation,
)
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.artifacts import import_artifact
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_DELETED_EVENT_TYPE,
    new_worker_generation_id,
)
from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectNotFoundError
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
CONTENT_ID = ObjectId.from_bytes(CONTENT)
COMMAND = {"command_origin": "local.http", "authority_scope": AUTHORITY_SCOPE}


def read_message_content(reader, message_id):
    return reader.structured_content.read(
        brane_id=message_id,
        schema_id=MESSAGE_CONTENT_SCHEMA_ID,
        object_id=CONTENT_ID,
        max_bytes=len(CONTENT),
    )


class ContentPublicationDeletionTests(unittest.TestCase):
    def test_deletion_between_preparation_and_graph_commit_preserves_new_content(self):
        for producer in ("turn", "message", "conversation", "artifact", "completion"):
            with (
                self.subTest(producer=producer),
                tempfile.TemporaryDirectory() as directory,
                ExitStack() as services,
            ):
                service, preset_id, revision = configured_service(Path(directory))
                services.callback(service.close)
                # The competing command has its own selected connection owner.
                deleter = services.enter_context(
                    closing(
                        AgentSessionService(
                            app_home=service.app_home,
                            plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
                        )
                    )
                )
                provider = SQLiteConversationStorageProvider(database_path(service.app_home))
                objects = LocalObjectStore(root=service.app_home / "objects")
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
                delete = partial(
                    deleter.delete_archived_session,
                    session_id=original.session_id,
                    idempotency_key="delete-original",
                    **COMMAND,
                )
                with provider.session(readonly=True) as reader, reader.read_snapshot():
                    self.assertEqual(
                        read_message_content(reader, submitted.submitted_message_id), CONTENT
                    )
                # Exercise cleanup of an existing same-hash file as well as the database body.
                self.assertEqual(objects.put(CONTENT).object_id, CONTENT_ID)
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
                    delete=delete,
                    original=original,
                    original_message_id=submitted.submitted_message_id,
                    provider=provider,
                    objects=objects,
                    transaction=transaction,
                    text_blocks=text_blocks,
                    **options,
                ):
                    nonlocal deleted
                    if not deleted:
                        deleted = True
                        receipt = delete()
                        self.assertEqual(receipt.session_id, original.session_id)
                        self.assertFalse(receipt.duplicate)
                        self.assertFalse(receipt.content_cleanup_pending)
                        with (
                            provider.session(readonly=True) as reader,
                            reader.read_snapshot(),
                            self.assertRaises(ObjectNotFoundError),
                        ):
                            read_message_content(reader, original_message_id)
                        self.assertFalse(objects.exists(CONTENT_ID))
                        # A caller's mutable request must not change the bytes
                        # already captured by the acceptance digest.
                        text_blocks[:] = ["changed while waiting for the writer"]
                    with transaction(manager, **options) as scope:
                        yield scope

                with patch.object(SQLiteUnitOfWork, "transaction", delete_before_publisher_lock):
                    published = publish()
                self.assertTrue(deleted)
                prior = delete()
                self.assertTrue(prior.duplicate)
                self.assertFalse(prior.content_cleanup_pending)
                if producer == "artifact":
                    self.assertEqual(published.content_object_id, CONTENT_ID.value)
                    self.assertEqual(objects.get(CONTENT_ID), CONTENT)
                else:
                    if producer == "turn":
                        message_id = published.turn.submitted_message_id
                    elif producer == "completion":
                        message_id = published.output_message_id
                    else:
                        message_id = published.message_id
                    with provider.session(readonly=True) as reader, reader.read_snapshot():
                        self.assertEqual(read_message_content(reader, message_id), CONTENT)
                with closing(connect_database(database_path(service.app_home))) as connection:
                    references = connection.execute(
                        "SELECT COUNT(*) FROM relation_participants "
                        "WHERE target_type = 'object' AND target_id = ?",
                        (CONTENT_ID.value,),
                    ).fetchone()[0]
                    deletions = connection.execute(
                        "SELECT COUNT(*) FROM events WHERE event_type = ? "
                        "AND json_extract(payload_json, '$.session_id') = ?",
                        (AGENT_SESSION_DELETED_EVENT_TYPE, original.session_id),
                    ).fetchone()[0]
                self.assertEqual(references, 1)
                self.assertEqual(deletions, 1)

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
