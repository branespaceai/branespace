from __future__ import annotations

import asyncio
import json
import threading
import unittest
from contextlib import closing
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.surfaces.http.features.agents.agent_sessions import observation
from branespace.surfaces.http.features.agents.agent_sessions.contracts import (
    AgentSessionActivityProjection,
    AgentSessionCorpusRevisionProjection,
    AgentSessionEndpointUnavailable,
    AgentSessionProjection,
    AgentSessionSummaryProjection,
)
from branespace.surfaces.http.features.agents.agent_sessions.observation import (
    wait_for_corpus_revision,
)
from branespace.surfaces.http.features.agents.agent_sessions.routes import _session_stream
from branespace.surfaces.http.features.agents.agent_sessions.schemas import (
    AgentSessionActivityResponse,
)
from tests.integration.agents.sessions.http_session_fixtures import (
    AUTHORIZATION,
    PATH,
    _NeverDisconnectedRequest,
    route_app,
)
from tests.support.agents.runs.session_service import create_and_submit, managed_session_service

SESSION_ID = "00000000-0000-4000-8000-000000000a01"
TURN_ID = "00000000-0000-4000-8000-000000000a02"
TIMESTAMP = "2026-09-15T12:00:00.000Z"
FEATURE_HEADER = "X-Branespace-Activity-Features"


def _immediate_stream_polls():
    return patch.multiple(
        observation, SESSION_STREAM_PROJECTION_POLL_SECONDS=0, SESSION_STREAM_POLL_SECONDS=0
    )


def _active_and_terminal_projections():
    initial = _StreamEndpoint().projection
    terminal = replace(
        initial, summary=replace(initial.summary, revision=initial.summary.revision + 1)
    )
    initial = replace(
        initial,
        summary=replace(
            initial.summary,
            active_turn_id=TURN_ID,
            active_turn_state="running",
        ),
    )
    return initial, terminal


def _read_session_stream(endpoint, initial):
    async def exercise():
        return [
            chunk
            async for chunk in _session_stream(
                request=_NeverDisconnectedRequest(),
                endpoint=endpoint,
                session_id=SESSION_ID,
                limit=1,
                initial=initial,
            )
        ]

    with _immediate_stream_polls():
        return asyncio.run(exercise())


class HttpActivitySnapshotTests(unittest.TestCase):
    def test_catalog_watermark_and_summaries_share_one_snapshot(self):
        from branespace.app.services.agents.sessions.projections import queries

        with managed_session_service() as (service, preset_id, preset_revision):
            endpoint = AppAgentSessionEndpoint(service=service, worker=None)
            created = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="catalog-first",
            )
            before = endpoint.corpus_revision().revision
            original, added, errors, writers = queries._summary, [], [], []

            def commit_next_session():
                try:
                    added.append(
                        create_and_submit(
                            service,
                            preset_id=preset_id,
                            preset_revision=preset_revision,
                            suffix="catalog-second",
                        )
                    )
                except BaseException as error:
                    errors.append(error)

            def advance_after_summary(*args, **kwargs):
                value = original(*args, **kwargs)
                writer = threading.Thread(target=commit_next_session)
                writers.append(writer)
                writer.start()
                return value

            try:
                with (
                    patch.object(queries, "_summary", advance_after_summary),
                    closing(TestClient(route_app(endpoint))) as client,
                    client,
                ):
                    response = client.get(PATH, headers=AUTHORIZATION)
            finally:
                for writer in writers:
                    if writer.ident is not None:
                        writer.join(timeout=5)
            for writer in writers:
                self.assertFalse(writer.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["corpus_revision"], before)
            self.assertEqual(
                [value["session_id"] for value in response.json()["sessions"]], [created.session_id]
            )
            current = endpoint.list(limit=100, include_archived=True)
            self.assertGreater(current.corpus_revision, before)
            self.assertEqual(
                {value.session_id for value in current.sessions},
                {created.session_id, added[0].session_id},
            )

    def test_stream_skips_unchanged_reads_and_refreshes_after_a_change(self):
        initial, terminal = _active_and_terminal_projections()
        order = []
        changed = iter((False, False, True))
        waiter = SimpleNamespace(
            changed=Mock(side_effect=lambda: order.append("pulse") or next(changed)),
            close=Mock(),
        )
        reads = iter((initial, terminal))
        endpoint = SimpleNamespace(
            get=Mock(side_effect=lambda **kwargs: order.append("read") or next(reads)),
            activity_snapshot=Mock(return_value=()),
            open_corpus_revision_wait=Mock(side_effect=lambda: order.append("capture") or waiter),
        )

        chunks = _read_session_stream(endpoint, initial)
        self.assertEqual(len(chunks), 2)
        self.assertIn(b'"active_turn_state":null', chunks[-1])
        self.assertEqual(order, ["capture", "read", "pulse", "pulse", "pulse", "read"])
        waiter.close.assert_called_once_with()

    def test_feature_header_preserves_existing_activity_cursors_and_limit(self) -> None:
        endpoint = _StreamEndpoint()
        with TestClient(route_app(endpoint)) as client:
            response = client.get(
                f"{PATH}/{SESSION_ID}/stream?limit=100&activity_after={TURN_ID}:1",
                headers={**AUTHORIZATION, FEATURE_HEADER.lower(): "output_text_snapshot"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(endpoint.cursors, [{TURN_ID: 1}])
        self.assertEqual(
            [item["kind"] for event, item in _events(response.text) if event == "activity"],
            ["output_text_delta", "tool_completed"],
        )

    def test_snapshot_response_requires_exact_core_text_blocks(self) -> None:
        snapshot = _StreamEndpoint().activity[0]
        for source_class, payload in (
            ("model", {"text_blocks": ["answer"]}),
            ("agent", {"text_blocks": ["answer"]}),
            ("tool", {"text_blocks": ["answer"]}),
            ("core", {"text_blocks": ["answer"], "extra": "private"}),
            ("core", {"text_blocks": "answer"}),
            ("core", {"text_blocks": []}),
            ("core", {"text_blocks": [""]}),
            ("core", {"text_blocks": ["answer", 1]}),
        ):
            with (
                self.subTest(source_class=source_class, payload=payload),
                self.assertRaises(ValidationError),
            ):
                AgentSessionActivityResponse.from_projection(
                    replace(snapshot, source_class=source_class, payload=payload)
                )


class _StreamEndpoint:
    def __init__(self):
        self.get_calls = 0
        self.cursors: list[dict[str, int]] = []
        self.projection = AgentSessionProjection(
            summary=AgentSessionSummaryProjection(
                session_id=SESSION_ID,
                title="Snapshot compatibility",
                created_at=TIMESTAMP,
                updated_at=TIMESTAMP,
                turn_count=0,
                latest_turn_id=None,
                latest_turn_state=None,
                active_turn_id=None,
                active_turn_state=None,
                archived=False,
                revision=1,
            ),
            turns=(),
            has_more=False,
            next_cursor=None,
        )
        self.activity = tuple(
            AgentSessionActivityProjection(
                session_id=SESSION_ID,
                turn_id=TURN_ID,
                sequence=sequence,
                timestamp=TIMESTAMP,
                kind=kind,
                source_class=source_class,
                payload=freeze_json_like(payload),
            )
            for sequence, kind, source_class, payload in (
                (
                    1,
                    "output_text_snapshot",
                    "core",
                    {
                        "text_blocks": ["Complete provisional answer", "Second block"],
                    },
                ),
                (2, "output_text_delta", "model", {"text": "Existing delta"}),
                (3, "tool_completed", "tool", {"tool_name": "Example", "summary": "Finished"}),
            )
        )

    def get(self, *, session_id, limit, after_sequence):
        assert session_id == SESSION_ID and limit == 100 and after_sequence is None
        self.get_calls += 1
        return self.projection

    def activity_snapshot(self, *, session_id, after_by_turn):
        assert session_id == SESSION_ID
        self.cursors.append(dict(after_by_turn))
        return tuple(
            item for item in self.activity if item.sequence > after_by_turn.get(item.turn_id, 0)
        )


def _events(text):
    return [
        (
            next(
                line.removeprefix("event: ")
                for line in event.splitlines()
                if line.startswith("event:")
            ),
            json.loads(
                next(
                    line.removeprefix("data: ")
                    for line in event.splitlines()
                    if line.startswith("data:")
                )
            ),
        )
        for event in text.strip().split("\n\n")
    ]


class CorpusRevisionWaitTests(unittest.TestCase):
    def endpoint(self, *, changed=False, revisions=(7, 7)):
        wait = SimpleNamespace(changed=Mock(return_value=changed), close=Mock())
        endpoint = SimpleNamespace(
            open_corpus_revision_wait=Mock(return_value=wait),
            corpus_revision=Mock(
                side_effect=[AgentSessionCorpusRevisionProjection(value) for value in revisions]
            ),
        )
        return endpoint, wait

    async def observe(self, endpoint, **kwargs):
        return await wait_for_corpus_revision(
            request=_NeverDisconnectedRequest(),
            endpoint=endpoint,
            after_revision=7,
            wait_milliseconds=kwargs.pop("wait_milliseconds", 15),
            request_drain_signal=kwargs.pop("drain", None),
            poll_seconds=0.001,
            require_authority=kwargs.pop("authority", lambda: None),
            **kwargs,
        )

    def test_pulse_failure_or_final_authority_failure_never_releases_old_result(self):
        endpoint, wait = self.endpoint()
        wait.changed.side_effect = AgentSessionEndpointUnavailable("unavailable")
        with self.assertRaises(AgentSessionEndpointUnavailable):
            asyncio.run(self.observe(endpoint))
        wait.close.assert_called_once_with()
        endpoint, wait = self.endpoint()
        authority = Mock(side_effect=(None, PermissionError("revoked")))
        with self.assertRaises(PermissionError):
            asyncio.run(self.observe(endpoint, authority=authority))
        self.assertEqual(endpoint.corpus_revision.call_count, 1)
        wait.close.assert_called_once_with()

    def test_advisory_cursor_rejects_history_or_prefix_replacement_and_closes(self):
        from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
        from branespace.app.services.agents.sessions.projections.corpus_revision import (
            AgentSessionCorpusRevisionWait,
        )
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangeCursor,
        )

        original = ProfilePreparationChangeCursor("store", "history", 7, "event", "kind", "source")
        for changed in (
            replace(original, store_id="another"),
            replace(original, history_id="restored"),
            replace(original, sequence=6),
            replace(original, event_id="rewritten"),
            None,
        ):
            with self.subTest(changed=changed):
                reader = SimpleNamespace(
                    observe_current=Mock(
                        side_effect=(
                            SimpleNamespace(cursor=original),
                            SimpleNamespace(cursor=changed),
                        )
                    ),
                    close=Mock(),
                )
                wait = AgentSessionCorpusRevisionWait(
                    SimpleNamespace(preparation_reader=Mock(return_value=reader))
                )
                with self.assertRaises(AgentSessionUnavailable):
                    wait.changed()
                reader.close.assert_called_once_with()
                wait.close()
                reader.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
