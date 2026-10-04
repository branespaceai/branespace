from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.substrate.native_stats import AgentRunTokenUsage
from branespace.surfaces.http.features.agents.agent_sessions.contracts import (
    AgentSessionActivityProjection,
    AgentSessionProjection,
    AgentSessionSummaryProjection,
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
from tests.support.agents.runs.session_service import configured_service, create_and_submit

SESSION_ID = "00000000-0000-4000-8000-000000000a01"
TURN_ID = "00000000-0000-4000-8000-000000000a02"
TIMESTAMP = "2026-09-15T12:00:00.000Z"
FEATURE_HEADER = "X-Branespace-Activity-Features"


class HttpActivitySnapshotTests(unittest.TestCase):
    def test_usage_change_streams_without_a_lifecycle_revision(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service, preset_id=preset_id, preset_revision=revision, suffix="usage-stream"
            )
            endpoint = AppAgentSessionEndpoint(service=service, worker=None)
            initial = endpoint.get(session_id=submitted.session_id, limit=100, after_sequence=None)
            updated = replace(
                initial,
                turns=(
                    replace(
                        initial.turns[0], token_usage=AgentRunTokenUsage(100, 25, 125, 1, 1, 0)
                    ),
                ),
            )
            reader = SimpleNamespace(
                get=Mock(return_value=updated), activity_snapshot=Mock(return_value=())
            )

            async def exercise():
                stream = _session_stream(
                    request=_NeverDisconnectedRequest(),
                    endpoint=reader,
                    session_id=submitted.session_id,
                    limit=100,
                    initial=initial,
                )
                try:
                    first = await anext(stream)
                    second = await asyncio.wait_for(anext(stream), timeout=1)
                    return _events(first.decode())[0][1], _events(second.decode())[0][1]
                finally:
                    await stream.aclose()

            with (
                patch(
                    "branespace.surfaces.http.features.agents.agent_sessions.routes.SESSION_STREAM_PROJECTION_POLL_SECONDS",
                    0,
                ),
                patch(
                    "branespace.surfaces.http.features.agents.agent_sessions.routes.SESSION_STREAM_POLL_SECONDS",
                    0,
                ),
            ):
                first, second = asyncio.run(exercise())
            self.assertEqual(first["turns"][0]["revision"], second["turns"][0]["revision"])
            self.assertIsNone(first["turns"][0]["token_usage"])
            self.assertEqual(second["turns"][0]["token_usage"]["total_tokens"], 125)

    def test_omitted_opt_in_preserves_session_and_existing_activity_only(self) -> None:
        endpoint = _StreamEndpoint()
        with TestClient(route_app(endpoint)) as client:
            response = client.get(f"{PATH}/{SESSION_ID}/stream", headers=AUTHORIZATION)

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        items = _events(response.text)
        self.assertEqual([event for event, _ in items], ["session", "activity", "activity"])
        self.assertEqual(items[0][1]["session"]["session_id"], SESSION_ID)
        self.assertEqual(
            [item["kind"] for event, item in items if event == "activity"],
            ["output_text_delta", "tool_completed"],
        )
        self.assertNotIn("Complete provisional answer", response.text)

    def test_exact_opt_in_delivers_one_unchanged_core_snapshot(self) -> None:
        endpoint = _StreamEndpoint()
        with TestClient(route_app(endpoint)) as client:
            response = client.get(
                f"{PATH}/{SESSION_ID}/stream",
                headers={**AUTHORIZATION, FEATURE_HEADER: "output_text_snapshot"},
            )

        self.assertEqual(response.status_code, 200, response.text)
        items = _events(response.text)
        self.assertEqual(
            [item["kind"] for event, item in items if event == "activity"],
            ["output_text_snapshot", "output_text_delta", "tool_completed"],
        )
        self.assertEqual(
            items[1],
            (
                "activity",
                {
                    "session_id": SESSION_ID,
                    "turn_id": TURN_ID,
                    "sequence": 1,
                    "timestamp": TIMESTAMP,
                    "kind": "output_text_snapshot",
                    "source_class": "core",
                    "payload": {"text_blocks": ["Complete provisional answer", "Second block"]},
                },
            ),
        )
        self.assertIn(f"id: activity.{TURN_ID}.1\n", response.text)

    def test_invalid_or_repeated_opt_in_rejects_before_endpoint_read(self) -> None:
        for values in (
            [""],
            ["true"],
            ["false"],
            ["OUTPUT_TEXT_SNAPSHOT"],
            [" output_text_snapshot"],
            ["output_text_snapshot "],
            ["output_text_snapshot,output_text_snapshot"],
            ["output_text_snapshot", "output_text_snapshot"],
            ["output_text_snapshot", "unsupported"],
            ["output_text_snapshot" + "x" * 65_536],
        ):
            with self.subTest(lengths=[len(value) for value in values]):
                endpoint = _StreamEndpoint()
                with TestClient(route_app(endpoint)) as client:
                    response = client.get(
                        f"{PATH}/{SESSION_ID}/stream",
                        headers=[
                            *AUTHORIZATION.items(),
                            *((FEATURE_HEADER, value) for value in values),
                        ],
                    )
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(endpoint.get_calls, 0)
                self.assertEqual(endpoint.cursors, [])

    def test_feature_header_preserves_the_existing_closed_query_contract(self) -> None:
        for query in ("output_text_snapshot=true", "unsupported=true", "limit=1&limit=2"):
            with self.subTest(query=query):
                endpoint = _StreamEndpoint()
                with TestClient(route_app(endpoint)) as client:
                    response = client.get(
                        f"{PATH}/{SESSION_ID}/stream?{query}",
                        headers={**AUTHORIZATION, FEATURE_HEADER: "output_text_snapshot"},
                    )
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(endpoint.get_calls, 0)
                self.assertEqual(endpoint.cursors, [])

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

    def test_filtered_snapshot_advances_cursor_without_suppressing_other_activity(self) -> None:
        endpoint = _StreamEndpoint()
        endpoint.activity = (
            replace(endpoint.activity[1], sequence=1),
            replace(endpoint.activity[2], sequence=2),
            replace(endpoint.activity[0], sequence=3),
        )
        initial = replace(
            endpoint.projection,
            summary=replace(
                endpoint.projection.summary,
                active_turn_id=TURN_ID,
                active_turn_state="running",
            ),
        )

        class Request:
            async def is_disconnected(self):
                return len(endpoint.cursors) >= 2

        async def consume():
            stream = _session_stream(
                request=Request(),
                endpoint=endpoint,
                session_id=SESSION_ID,
                limit=100,
                initial=initial,
                initial_activity_cursor={TURN_ID: 0},
            )
            return tuple([chunk async for chunk in stream])

        chunks = asyncio.run(consume())
        self.assertEqual(endpoint.cursors, [{TURN_ID: 0}, {TURN_ID: 3}])
        self.assertEqual(len(chunks), 3)
        self.assertNotIn(b"output_text_snapshot", b"".join(chunks))
        self.assertIn(b"tool_completed", chunks[-1])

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


if __name__ == "__main__":
    unittest.main()
