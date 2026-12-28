from __future__ import annotations

import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event, current_thread
from time import monotonic

from branespace.app.services.extensions.runtime import (
    mount_plugin_runtime,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.relevance.spatial_neighborhoods import (
    SpatialSemanticNeighborhoodQuery,
    SpatialSemanticNeighborhoodService,
)
from branespace.data_layer.sqlite.relevance.spatial_neighborhoods import (
    SpatialSemanticCandidateSnapshot,
    SpatialSemanticCandidateStore,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
)
from tests.integration.spatial.record_neighborhood_fixtures import _id
from tests.integration.spatial.spatial_adversarial_fixtures import (
    _activated_local_lexical_runtime,
    _create_candidate_store_schema,
    _insert_candidate_turn,
    _insert_session,
    _projected_snapshot,
    _provider_returning,
    _service_with_admitted_test_provider,
    _spatial_storage,
    _stored_record,
)


def _graph_record(home, identity, session_id, output):
    return _stored_record(
        home,
        identity=identity,
        session_id=session_id,
        submitted_text="Shared graph semantics",
        output_text=output,
    )


def _graph_records(app_home: Path, focus_session_id: str):
    return (
        _graph_record(app_home, 10, focus_session_id, "Focus answer"),
        _graph_record(app_home, 20, _id(2), "Candidate answer"),
    )


def _relation(focus_record, candidate):
    return (
        focus_record.submitted_message_id,
        candidate.session_id,
        candidate.submitted_message_id,
        1_000_000,
    )


def _snapshot(
    *, focus_records, candidate_records, focus_archived=False
) -> SpatialSemanticCandidateSnapshot:
    return SpatialSemanticCandidateSnapshot(
        focus_archived=focus_archived,
        focus_title="Focus",
        focus_records=focus_records,
        candidate_records=candidate_records,
    )


def _focus_query(focus_session_id: str) -> SpatialSemanticNeighborhoodQuery:
    return SpatialSemanticNeighborhoodQuery(
        focus_session_id=focus_session_id,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
    )


class SpatialSemanticNeighborhoodProjectionAdversarialTests(unittest.TestCase):
    def test_candidate_store_excludes_self_archived_and_noncompleted_sessions(self) -> None:
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        try:
            _create_candidate_store_schema(connection)
            focus_session_id = _id(1)
            active_session_id = _id(2)
            archived_session_id = _id(3)
            _insert_session(connection, focus_session_id, archived=False, sequence=1)
            _insert_session(connection, active_session_id, archived=False, sequence=2)
            _insert_session(connection, archived_session_id, archived=True, sequence=3)
            for session, identity, state in (
                (focus_session_id, 10, "completed"),
                (active_session_id, 20, "completed"),
                (active_session_id, 30, "failed"),
                (archived_session_id, 40, "completed"),
            ):
                _insert_candidate_turn(
                    connection, session_id=session, identity=identity, state=state
                )

            snapshot = SpatialSemanticCandidateStore(connection).read_snapshot(
                focus_session_id=focus_session_id,
                focus_turn_id=None,
            )
        finally:
            connection.close()

        self.assertIsNotNone(snapshot)
        assert snapshot is not None
        self.assertEqual(
            tuple(record.session_id for record in snapshot.candidate_records),
            (active_session_id,),
        )
        self.assertEqual(snapshot.candidate_records[0].turn_id, _id(20))

    def test_host_fails_closed_on_provider_forged_unknown_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            focus_session_id = _id(1)
            focus_record, candidate = _graph_records(app_home, focus_session_id)
            service = _service_with_admitted_test_provider(
                app_home=app_home,
                plugin_source_roots=(),
                provider_invoker=_provider_returning(
                    (
                        focus_record.submitted_message_id,
                        candidate.session_id,
                        _id(999),
                        1_000_000,
                    )
                ),
            )
            snapshot = _snapshot(focus_records=(focus_record,), candidate_records=(candidate,))

            with _projected_snapshot(service, snapshot):
                result = service.query(_focus_query(focus_session_id))

        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason_code, "provider_response_invalid")
        self.assertEqual(result.edges, ())
        self.assertTrue(all(node.is_focus for node in result.nodes))

    def test_host_fails_closed_on_missing_or_unexpected_provider_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            focus_session_id = _id(1)
            focus_record, candidate = _graph_records(app_home, focus_session_id)
            snapshot = _snapshot(focus_records=(focus_record,), candidate_records=(candidate,))
            relation = _relation(focus_record, candidate)

            for provider_plugin_id in (None, "ai.example.forged-spatial-provider"):
                with self.subTest(provider_plugin_id=provider_plugin_id):
                    service = _service_with_admitted_test_provider(
                        app_home=app_home,
                        plugin_source_roots=(),
                        provider_invoker=_provider_returning(
                            relation,
                            provider_plugin_id=provider_plugin_id,
                        ),
                    )
                    with _projected_snapshot(service, snapshot):
                        result = service.query(_focus_query(focus_session_id))

                    self.assertEqual(result.state, "unavailable")
                    self.assertEqual(result.reason_code, "provider_provenance_invalid")
                    self.assertEqual(
                        result.provider.provider_plugin_id,
                        "ai.branespace.spatial.local_lexical",
                    )
                    self.assertEqual(result.edges, ())
                    self.assertTrue(all(node.is_focus for node in result.nodes))

    def test_mounted_runtime_generation_replacement_during_provider_call_fails_closed(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            _activated_local_lexical_runtime(Path(tmpdir)) as (source_roots, runtime),
        ):
            app_home = Path(tmpdir)
            mounted = mount_plugin_runtime(
                home=app_home,
                loading_result=runtime,
                source_roots=source_roots,
            )
            replacement = replace(runtime)
            focus_session_id = _id(1)
            focus_record, candidate = _graph_records(app_home, focus_session_id)
            relation = _relation(focus_record, candidate)
            successful_provider = _provider_returning(relation)
            provider_calls: list[object] = []

            def replacing_provider(**kwargs: object) -> CapabilityProviderInvocationResult:
                provider_calls.append(kwargs)
                published = mounted._publish_bounded_onboarding_expansion(
                    expected_loading_result=runtime,
                    candidate_loading_result=replacement,
                )
                self.assertTrue(published)
                return successful_provider(**kwargs)

            service = SpatialSemanticNeighborhoodService(
                storage_provider=_spatial_storage(app_home, mounted),
                app_home=app_home,
                plugin_source_roots=source_roots,
                runtime_loading_result=mounted,
                provider_invoker=replacing_provider,
            )
            snapshot = _snapshot(focus_records=(focus_record,), candidate_records=(candidate,))
            with _projected_snapshot(service, snapshot):
                result = service.query(_focus_query(focus_session_id))

        self.assertEqual(len(provider_calls), 1)
        self.assertIs(provider_calls[0]["runtime_loading_result"], runtime)
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason_code, "provider_runtime_drifted")
        self.assertEqual(
            result.provider.provider_plugin_id,
            SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
        )
        self.assertEqual(result.edges, ())

    def test_provider_deadline_is_bounded_and_late_result_is_not_published(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            focus_session_id = _id(1)
            focus_record, candidate = _graph_records(app_home, focus_session_id)
            relation = _relation(focus_record, candidate)
            release = Event()
            provider_started = Event()
            provider_threads = []
            provider_calls: list[object] = []
            successful_provider = _provider_returning(relation)

            def blocked_provider(**kwargs: object) -> CapabilityProviderInvocationResult:
                provider_calls.append(kwargs)
                provider_threads.append(current_thread())
                provider_started.set()
                release.wait(5.0)
                return successful_provider(**kwargs)

            service = _service_with_admitted_test_provider(
                app_home=app_home,
                plugin_source_roots=(),
                provider_invoker=blocked_provider,
                provider_deadline_seconds=0.02,
            )
            snapshot = _snapshot(focus_records=(focus_record,), candidate_records=(candidate,))
            query = _focus_query(focus_session_id)

            try:
                started_at = monotonic()
                with _projected_snapshot(service, snapshot):
                    timed_out = service.query(query)
                    still_settling = service.query(query)
                elapsed = monotonic() - started_at
            finally:
                release.set()
                for worker in provider_threads:
                    worker.join(timeout=5.0)
            self.assertFalse(any(worker.is_alive() for worker in provider_threads))

        self.assertTrue(provider_started.is_set())
        self.assertLess(elapsed, 0.5)
        self.assertEqual(len(provider_calls), 1)
        self.assertEqual(timed_out.state, "unavailable")
        self.assertEqual(timed_out.reason_code, "provider_deadline_exceeded")
        self.assertEqual(timed_out.edges, ())
        self.assertEqual(still_settling.state, "unavailable")
        self.assertEqual(still_settling.reason_code, "provider_invocation_in_flight")
        self.assertEqual(still_settling.edges, ())

    def test_post_provider_snapshot_and_content_drift_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            focus_session_id = _id(1)
            focus_record, candidate = _graph_records(app_home, focus_session_id)
            relation = _relation(focus_record, candidate)
            snapshot = _snapshot(focus_records=(focus_record,), candidate_records=(candidate,))
            archived = _snapshot(
                focus_records=(focus_record,), candidate_records=(candidate,), focus_archived=True
            )
            later_completion = _stored_record(
                app_home,
                identity=30,
                session_id=_id(3),
                submitted_text="A newly completed related turn",
                output_text="A newly completed answer",
            )
            completed = _snapshot(
                focus_records=(focus_record,), candidate_records=(candidate, later_completion)
            )
            query = _focus_query(focus_session_id)

            def query_after(provider, *updates):
                service = _service_with_admitted_test_provider(
                    app_home=app_home, plugin_source_roots=(), provider_invoker=provider
                )
                with _projected_snapshot(service, snapshot, *updates):
                    return service.query(query)

            archival_result = query_after(_provider_returning(relation), snapshot, archived)
            completion_result = query_after(_provider_returning(relation), snapshot, completed)

            content_id = candidate.submitted_content_object_id
            content_path = app_home / "objects" / "sha256" / content_id[:2] / content_id
            successful_provider = _provider_returning(relation)

            def corrupting_provider(**kwargs: object) -> CapabilityProviderInvocationResult:
                result = successful_provider(**kwargs)
                content_path.write_bytes(b"post-provider-content-drift")
                return result

            content_result = query_after(corrupting_provider)

        for result in (archival_result, completion_result, content_result):
            with self.subTest(result=result):
                self.assertEqual(result.state, "unavailable")
                self.assertEqual(result.reason_code, "canonical_input_drifted")
                self.assertEqual(
                    result.provider.provider_plugin_id,
                    "ai.branespace.spatial.local_lexical",
                )
                self.assertEqual(result.edges, ())
                self.assertTrue(all(node.is_focus for node in result.nodes))


if __name__ == "__main__":
    unittest.main()
