"""Local session workers and their durable model-input evidence."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from branespace.app.server.features.agents.agent_sessions import AgentSessionWorker
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnAttachment,
    new_worker_generation_id,
)
from tests.support.agents.runs.session_service import AUTHORITY_SCOPE


def _worker(service, command, *, poll_seconds=0.01, work_poll=None, activity_hub=None):
    return AgentSessionWorker(
        service=service,
        command=command,
        authority_scope=AUTHORITY_SCOPE,
        generation_id=new_worker_generation_id(),
        poll_seconds=poll_seconds,
        work_poll=work_poll,
        activity_hub=activity_hub,
    )


@asynccontextmanager
async def _running(worker, *, release=None):
    try:
        await worker.start()
        yield
    finally:
        if release is not None:
            release.set()
        await worker.stop()


def run_until(case, service, command, turn, state, failure):
    worker = _worker(service, command)

    async def exercise():
        async with _running(worker):
            for _ in range(200):
                current = service.get_turn(session_id=turn.session_id, turn_id=turn.turn_id)
                if current.state == state.value:
                    return
                await asyncio.sleep(0.01)
            case.fail(failure)

    asyncio.run(exercise())


def attachment(imported):
    return AgentSessionTurnAttachment(
        position=1,
        artifact_id=imported.artifact_id,
        artifact_version_id=imported.version_id,
        content_object_id=imported.content_object_id,
        display_name=imported.display_name,
        media_type=imported.media_type,
        size_bytes=imported.content_size_bytes,
    )


def model_input_relations(connection, message_id):
    return SQLiteRelationStore(connection).list_relations_for_target_by_types(
        target_type="brane",
        target_id=message_id,
        relation_types=(CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,),
        limit=2,
    )
