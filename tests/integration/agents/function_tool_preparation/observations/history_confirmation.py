"""Interleave a peer commit with the bound turn's actual transcript read."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import patch

from branespace.app.services.agents.conversations.messages.content import MessageContentDecode
from branespace.app.services.agents.runs.function_tools.preparation.authority import (
    capture_function_tool_initial_authority,
)
from branespace.app.services.agents.runs.sequential.preparation.session import initialization
from branespace.data_layer.sqlite.database.manager import database_path
from tests.integration.agents.function_tool_preparation.storage.test_consent import ConsentContract


def confirm_during_history_read(case, warm, *, discard=False):
    if case.engine == "sqlite":
        with closing(sqlite3.connect(database_path(case.home))) as connection:
            case.assertEqual(connection.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
    warm()
    ConsentContract.approve(case)
    authority = capture_function_tool_initial_authority(case.consent)
    confirm = initialization._require_initialization_turn_readback
    decode = MessageContentDecode.summary
    interrupted = False

    def background_commit():
        with case.observed.provider.session() as writer, writer.transaction():
            writer.events.append(
                event_type="fixture.background.completed",
                source="fixture.background",
                actor_id=None,
                payload={},
            )

    with ThreadPoolExecutor(max_workers=1) as background:

        def decode_during_change(reader, raw):
            nonlocal interrupted
            summary = decode(reader, raw)
            if not interrupted:
                interrupted = True
                if discard:
                    case.observed.discard_prompt_facts()
                else:
                    background.submit(background_commit).result(timeout=20)
            return summary

        def confirm_after_commit(**kwargs):
            # Retire warmed history before the read, then interrupt the fresh acquisition.
            background.submit(background_commit).result(timeout=20)
            with patch.object(MessageContentDecode, "summary", decode_during_change):
                return confirm(**kwargs)

        with patch.object(
            initialization, "_require_initialization_turn_readback", confirm_after_commit
        ):
            result = ConsentContract.consume(case, authority)

    case.assertTrue(interrupted)
    case.assertFalse(
        any(key[0] in {"history", "message_bodies"} for key in case.observed._prompt_answers)
    )
    if discard:
        case.assertEqual(result.state, "outcome_unknown")
        case.assertIsNone(result.custody)
    else:
        case.assertEqual(result.state, "initialized", result.reason)
        claim = result.custody.claim_for_worker_launch()
        with case.assertRaises(RuntimeError):
            result.custody.claim_for_worker_launch()
        with case.reopen().session(readonly=True) as session, session.read_snapshot():
            case.assertEqual(session.turns.get(case.turn.turn_id).run_id, claim.run.id)
    case.assertFalse(case.source.requests())
