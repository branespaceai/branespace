from __future__ import annotations

import asyncio
import json
import tempfile
import threading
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
from tests.support.agents.runs.session_service import configured_service, create_and_submit

SESSION_ID = "00000000-0000-4000-8000-000000000a01"
TURN_ID = "00000000-0000-4000-8000-000000000a02"
TIMESTAMP = "2026-09-15T12:00:00.000Z"
FEATURE_HEADER = "X-Branespace-Activity-Features"


class HttpActivitySnapshotTests(unittest.TestCase):
    def test_catalog_watermark_and_summaries_share_one_snapshot(self):
        from branespace.app.services.agents.sessions.projections import queries

        with tempfile.TemporaryDirectory() as directory:
            service, preset_id, preset_revision = configured_service(Path(directory))
            self.addCleanup(service.close)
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

            with (
                patch.object(queries, "_summary", advance_after_summary),
                TestClient(route_app(endpoint)) as client,
            ):
                response = client.get(PATH, headers=AUTHORIZATION)
            for writer in writers:
                writer.join(timeout=5)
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
                get=Mock(side_effect=(initial, updated)),
                activity_snapshot=Mock(return_value=()),
                open_corpus_revision_wait=Mock(
                    return_value=SimpleNamespace(
                        changed=Mock(return_value=True),
                        close=Mock(),
                    )
                ),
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
                    "branespace.surfaces.http.features.agents.agent_sessions.observation.SESSION_STREAM_PROJECTION_POLL_SECONDS",
                    0,
                ),
                patch(
                    "branespace.surfaces.http.features.agents.agent_sessions.observation.SESSION_STREAM_POLL_SECONDS",
                    0,
                ),
            ):
                first, second = asyncio.run(exercise())
            self.assertEqual(first["turns"][0]["revision"], second["turns"][0]["revision"])
            self.assertIsNone(first["turns"][0]["token_usage"])
            self.assertEqual(second["turns"][0]["token_usage"]["total_tokens"], 125)

    def test_stream_skips_unchanged_reads_and_refreshes_after_a_change(self):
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

        with (
            patch(
                "branespace.surfaces.http.features.agents.agent_sessions.observation."
                "SESSION_STREAM_PROJECTION_POLL_SECONDS",
                0,
            ),
            patch(
                "branespace.surfaces.http.features.agents.agent_sessions.observation."
                "SESSION_STREAM_POLL_SECONDS",
                0,
            ),
        ):
            chunks = asyncio.run(exercise())
        self.assertEqual(len(chunks), 2)
        self.assertIn(b'"active_turn_state":null', chunks[-1])
        self.assertEqual(order, ["capture", "read", "pulse", "pulse", "pulse", "read"])
        waiter.close.assert_called_once_with()

    def test_stream_initial_capture_cannot_miss_a_terminal_or_authorize_a_failed_read(self):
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
        for failed in (False, True):
            with self.subTest(failed=failed):
                waiter = SimpleNamespace(changed=Mock(return_value=False), close=Mock())
                endpoint = SimpleNamespace(
                    get=Mock(side_effect=AgentSessionEndpointUnavailable("Unavailable"))
                    if failed
                    else Mock(return_value=terminal),
                    activity_snapshot=Mock(return_value=()),
                    open_corpus_revision_wait=Mock(return_value=waiter),
                )

                async def exercise(endpoint=endpoint):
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

                with (
                    patch(
                        "branespace.surfaces.http.features.agents.agent_sessions.observation."
                        "SESSION_STREAM_PROJECTION_POLL_SECONDS",
                        0,
                    ),
                    patch(
                        "branespace.surfaces.http.features.agents.agent_sessions.observation."
                        "SESSION_STREAM_POLL_SECONDS",
                        0,
                    ),
                ):
                    chunks = asyncio.run(exercise())
                self.assertEqual(len(chunks), 2)
                self.assertIn(
                    b"event: unavailable" if failed else b'"active_turn_state":null', chunks[-1]
                )
                endpoint.get.assert_called_once()
                waiter.changed.assert_not_called()
                waiter.close.assert_called_once_with()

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

    def test_idle_pulses_reuse_watermark_with_fresh_bearer_admission(self):
        endpoint, wait = self.endpoint()
        authority = Mock()
        result = asyncio.run(self.observe(endpoint, authority=authority))
        self.assertEqual(result.revision, 7)
        self.assertEqual(endpoint.corpus_revision.call_count, 1)
        self.assertGreater(wait.changed.call_count, 0)
        self.assertEqual(authority.call_count, 2)
        wait.close.assert_called_once_with()

    def test_changed_pulse_reloads_facts_and_no_wait_needs_no_pulse(self):
        endpoint, wait = self.endpoint(changed=True, revisions=(7, 8))
        result = asyncio.run(self.observe(endpoint))
        self.assertEqual(result.revision, 8)
        self.assertEqual(endpoint.corpus_revision.call_count, 2)
        wait.close.assert_called_once_with()
        immediate, unused = self.endpoint(revisions=(7,))
        asyncio.run(self.observe(immediate, wait_milliseconds=0))
        immediate.open_corpus_revision_wait.assert_not_called()
        unused.close.assert_not_called()
        immediate.corpus_revision.assert_called_once_with()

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

    def test_drain_and_cancellation_close_the_request_owner(self):
        async def exercise(cancel):
            endpoint, wait = self.endpoint()
            drain = asyncio.Event()
            task = asyncio.create_task(self.observe(endpoint, wait_milliseconds=15000, drain=drain))
            while endpoint.corpus_revision.call_count == 0:
                await asyncio.sleep(0)
            if cancel:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            else:
                drain.set()
                self.assertEqual((await task).revision, 7)
                self.assertEqual(endpoint.corpus_revision.call_count, 1)
            wait.close.assert_called_once_with()

        asyncio.run(exercise(False))
        asyncio.run(exercise(True))

    def test_cancellation_during_owner_acquisition_cannot_leak_it(self):
        async def exercise():
            endpoint, wait = self.endpoint()
            started, release = threading.Event(), threading.Event()

            def acquire():
                started.set()
                if not release.wait(1):
                    raise TimeoutError("test owner acquisition was not released")
                return wait

            endpoint.open_corpus_revision_wait.side_effect = acquire
            task = asyncio.create_task(self.observe(endpoint))
            while not started.is_set():
                await asyncio.sleep(0)
            task.cancel()
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
            wait.close.assert_called_once_with()
            endpoint.corpus_revision.assert_not_called()

        asyncio.run(exercise())

    def test_real_wait_observes_external_commits_and_keeps_watermark_partition(self):
        from branespace.app.runtime.storage.selection import (
            initialize_selected_core,
            select_core_storage,
        )
        from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
        from branespace.kernel.domain.extensions.plugins import PLUGIN_ENABLED_EVENT_TYPE
        from branespace.kernel.domain.substrate.feedback import FEEDBACK_SET_EVENT_TYPE
        from tests.integration.agents.sessions.http_session_fixtures import append_test_event

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            initialize_selected_core(home)
            selected = select_core_storage(home)
            self.addCleanup(selected.close)
            service = AgentSessionService(
                app_home=home,
                plugin_source_roots=(),
                storage_provider=selected.conversation_storage(),
            )
            self.addCleanup(service.close)
            endpoint = AppAgentSessionEndpoint(service=service, worker=None)
            from branespace.app.server.features.agents.agent_sessions.polling import (
                AgentWorkPolling,
            )

            polling = AgentWorkPolling(selected.conversation_storage())
            self.addCleanup(polling.stop)
            polling._observe(reconcile=True)
            self.assertIsNotNone(polling._value)
            wait = endpoint.open_corpus_revision_wait()
            self.addCleanup(wait.close)
            self.assertEqual(endpoint.corpus_revision().revision, 0)
            self.assertFalse(wait.changed())
            append_test_event(home, event_type="kernel.test.unrelated", plugin_id="test.plugin")
            self.assertFalse(wait.changed())
            polling._observe(reconcile=True)
            self.assertIsNotNone(polling._value)
            self.assertTrue(wait.changed())
            self.assertFalse(wait.changed())
            self.assertEqual(endpoint.corpus_revision().revision, 0)
            revision = append_test_event(
                home, event_type=PLUGIN_ENABLED_EVENT_TYPE, plugin_id="test.plugin"
            )
            polling._observe(reconcile=True)
            self.assertIsNotNone(polling._value)
            self.assertTrue(wait.changed())
            self.assertEqual(endpoint.corpus_revision().non_feedback_revision, revision)
            feedback = append_test_event(
                home, event_type=FEEDBACK_SET_EVENT_TYPE, plugin_id="test.plugin"
            )
            polling._observe(reconcile=True)
            self.assertIsNotNone(polling._value)
            self.assertTrue(wait.changed())
            observed = endpoint.corpus_revision()
            self.assertEqual(
                (observed.revision, observed.non_feedback_revision), (feedback, revision)
            )
            wait.close()
            with self.assertRaises(AgentSessionEndpointUnavailable):
                wait.changed()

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
