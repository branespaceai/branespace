from __future__ import annotations

import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from time import monotonic
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    inspect_capability_invocation_preflight,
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
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
)
from tests.integration.spatial.spatial_adversarial_fixtures import (
    CORE_PLUGIN_SOURCE_ROOT,
    _activated_local_lexical_runtime,
    _create_candidate_store_schema,
    _id,
    _insert_candidate_turn,
    _insert_session,
    _provider_returning,
    _run_branespace_cli,
    _service_with_admitted_test_provider,
    _spatial_storage,
    _stored_record,
)
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT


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
            _insert_candidate_turn(
                connection,
                session_id=focus_session_id,
                identity=10,
                state="completed",
            )
            _insert_candidate_turn(
                connection,
                session_id=active_session_id,
                identity=20,
                state="completed",
            )
            _insert_candidate_turn(
                connection,
                session_id=active_session_id,
                identity=30,
                state="failed",
            )
            _insert_candidate_turn(
                connection,
                session_id=archived_session_id,
                identity=40,
                state="completed",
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

    def test_host_orders_equal_scores_by_stable_canonical_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            focus_session_id = _id(1)
            focus_record = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text="Shared graph semantics",
                output_text="Focus answer",
            )
            later_session_id = _id(4)
            earlier_session_id = _id(3)
            later = _stored_record(
                app_home,
                identity=40,
                session_id=later_session_id,
                submitted_text="Shared graph semantics",
                output_text="Later answer",
            )
            earlier = _stored_record(
                app_home,
                identity=30,
                session_id=earlier_session_id,
                submitted_text="Shared graph semantics",
                output_text="Earlier answer",
            )
            response_relations = (
                (
                    focus_record.submitted_message_id,
                    later_session_id,
                    later.submitted_message_id,
                    500_000,
                ),
                (
                    focus_record.submitted_message_id,
                    earlier_session_id,
                    earlier.submitted_message_id,
                    500_000,
                ),
            )
            service = _service_with_admitted_test_provider(
                app_home=app_home,
                plugin_source_roots=(),
                provider_invoker=_provider_returning(*response_relations),
            )
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(later, earlier),
            )
            query = SpatialSemanticNeighborhoodQuery(
                focus_session_id=focus_session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )

            with (
                patch.object(service, "_read_snapshot", return_value=snapshot),
                patch(
                    "branespace.app.services.relevance.spatial_neighborhoods.candidates.SpatialCandidateAccess.require_disclosure"
                ),
            ):
                first = service.query(query)
                second = service.query(query)

        expected = (
            earlier.submitted_message_id,
            later.submitted_message_id,
        )
        self.assertEqual(
            tuple(edge.target_brane_id for edge in first.edges),
            expected,
        )
        self.assertEqual(first, second)

    def test_host_fails_closed_on_provider_forged_unknown_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            focus_session_id = _id(1)
            focus_record = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text="Shared graph semantics",
                output_text="Focus answer",
            )
            candidate = _stored_record(
                app_home,
                identity=20,
                session_id=_id(2),
                submitted_text="Shared graph semantics",
                output_text="Candidate answer",
            )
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
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(candidate,),
            )

            with (
                patch.object(service, "_read_snapshot", return_value=snapshot),
                patch(
                    "branespace.app.services.relevance.spatial_neighborhoods.candidates.SpatialCandidateAccess.require_disclosure"
                ),
            ):
                result = service.query(
                    SpatialSemanticNeighborhoodQuery(
                        focus_session_id=focus_session_id,
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    )
                )

        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason_code, "provider_response_invalid")
        self.assertEqual(result.edges, ())
        self.assertTrue(all(node.is_focus for node in result.nodes))

    def test_host_fails_closed_on_missing_or_unexpected_provider_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            focus_session_id = _id(1)
            focus_record = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text="Shared graph semantics",
                output_text="Focus answer",
            )
            candidate = _stored_record(
                app_home,
                identity=20,
                session_id=_id(2),
                submitted_text="Shared graph semantics",
                output_text="Candidate answer",
            )
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(candidate,),
            )
            relation = (
                focus_record.submitted_message_id,
                candidate.session_id,
                candidate.submitted_message_id,
                1_000_000,
            )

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
                    with (
                        patch.object(service, "_read_snapshot", return_value=snapshot),
                        patch(
                            "branespace.app.services.relevance.spatial_neighborhoods.candidates.SpatialCandidateAccess.require_disclosure"
                        ),
                    ):
                        result = service.query(
                            SpatialSemanticNeighborhoodQuery(
                                focus_session_id=focus_session_id,
                                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                            )
                        )

                    self.assertEqual(result.state, "unavailable")
                    self.assertEqual(result.reason_code, "provider_provenance_invalid")
                    self.assertEqual(
                        result.provider.provider_plugin_id,
                        "ai.branespace.spatial.local_lexical",
                    )
                    self.assertEqual(result.edges, ())
                    self.assertTrue(all(node.is_focus for node in result.nodes))

    def test_pre_provider_empty_records_the_exact_selected_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            initialize_selected_core(app_home)
            source_roots = (CORE_PLUGIN_SOURCE_ROOT, CONFORMANCE_PLUGIN_SOURCE_ROOT)
            install_plugin(
                home=app_home,
                plugin_id="ai.branespace.spatial.local_lexical",
                plugin_source_roots=source_roots,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            enable_plugin(
                home=app_home,
                plugin_id="ai.branespace.spatial.local_lexical",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            activated = activate_plugin(
                home=app_home,
                plugin_id="ai.branespace.spatial.local_lexical",
                plugin_source_roots=source_roots,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            self.assertTrue(activated.activated, activated.failure_detail)
            focus_session_id = _id(1)
            focus_record = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text="Focus",
                output_text="Focus answer",
            )
            invocations: list[object] = []

            def unexpected_provider(**kwargs: object) -> CapabilityProviderInvocationResult:
                invocations.append(kwargs)
                raise AssertionError("provider must not run for an empty bounded input")

            service = SpatialSemanticNeighborhoodService(
                storage_provider=_spatial_storage(app_home, None),
                app_home=app_home,
                plugin_source_roots=source_roots,
                provider_invoker=unexpected_provider,
            )
            query = SpatialSemanticNeighborhoodQuery(
                focus_session_id=focus_session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
            no_focus = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(),
                candidate_records=(),
            )
            no_candidates = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(),
            )

            with (
                patch.object(service, "_read_snapshot", return_value=no_focus),
                patch(
                    "branespace.app.services.relevance.spatial_neighborhoods.candidates.SpatialCandidateAccess.require_disclosure"
                ),
            ):
                empty_focus = service.query(query)
            with (
                patch.object(service, "_read_snapshot", return_value=no_candidates),
                patch(
                    "branespace.app.services.relevance.spatial_neighborhoods.candidates.SpatialCandidateAccess.require_disclosure"
                ),
            ):
                empty_candidates = service.query(query)

        self.assertEqual(invocations, [])
        for result in (empty_focus, empty_candidates):
            with self.subTest(reason_code=result.reason_code):
                self.assertEqual(result.state, "empty")
                self.assertEqual(
                    result.provider.provider_plugin_id,
                    "ai.branespace.spatial.local_lexical",
                )

    def test_pre_provider_empty_fails_closed_without_an_active_provider(self) -> None:
        focus_session_id = _id(1)
        query = SpatialSemanticNeighborhoodQuery(
            focus_session_id=focus_session_id,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        )
        no_focus = SpatialSemanticCandidateSnapshot(
            focus_archived=False,
            focus_title="Focus",
            focus_records=(),
            candidate_records=(),
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            clean_home = root / "clean-home"
            inactive_home = root / "inactive-home"
            initialize_selected_core(inactive_home)

            cases = (
                (
                    "clean home",
                    SpatialSemanticNeighborhoodService(
                        storage_provider=_spatial_storage(clean_home, None),
                        app_home=clean_home,
                        plugin_source_roots=(),
                    ),
                ),
                (
                    "source present but inactive",
                    SpatialSemanticNeighborhoodService(
                        storage_provider=_spatial_storage(inactive_home, None),
                        app_home=inactive_home,
                        plugin_source_roots=(
                            CORE_PLUGIN_SOURCE_ROOT,
                            CONFORMANCE_PLUGIN_SOURCE_ROOT,
                        ),
                    ),
                ),
            )
            for case, service in cases:
                with (
                    self.subTest(case=case),
                    patch.object(
                        service,
                        "_read_snapshot",
                        return_value=no_focus,
                    ),
                    patch(
                        "branespace.app.services.relevance.spatial_neighborhoods.candidates.SpatialCandidateAccess.require_disclosure"
                    ),
                ):
                    result = service.query(query)

                self.assertEqual(result.state, "unavailable")
                self.assertEqual(result.reason_code, "provider_unavailable")
                self.assertIsNone(result.provider.provider_plugin_id)
                self.assertEqual(result.edges, ())

    def test_early_empty_rejects_generic_route_without_exact_sidecar_artifact_binding(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            source_roots, runtime = _activated_local_lexical_runtime(app_home)
            provider_invocations: list[object] = []
            mismatched_revision = "sha256:" + ("0" * 64)
            malformed_runtimes = (
                (
                    "missing exact provider contract sidecar",
                    replace(runtime, provider_contract_sidecars=()),
                ),
                (
                    "activation artifact no longer matches the exact sidecar",
                    replace(
                        runtime,
                        activated_manifest_digests=tuple(
                            replace(
                                activation,
                                runtime_artifact_revision=mismatched_revision,
                            )
                            if activation.plugin_id
                            == SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID
                            else activation
                            for activation in runtime.activated_manifest_digests
                        ),
                    ),
                ),
            )
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(),
                candidate_records=(),
            )

            def unexpected_provider(**kwargs: object) -> CapabilityProviderInvocationResult:
                provider_invocations.append(kwargs)
                raise AssertionError("an unsealed provider route must not be invoked")

            for case, malformed_runtime in malformed_runtimes:
                with self.subTest(case=case):
                    generic = inspect_capability_invocation_preflight(
                        home=app_home,
                        caller_plugin_id=(SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID),
                        capability_name=(SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME),
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                        provider_id=(SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID),
                        plugin_source_roots=source_roots,
                        runtime_loading_result=malformed_runtime,
                    )
                    self.assertEqual(generic.preflight_state, "ready")
                    self.assertTrue(generic.handler_ready)

                    service = SpatialSemanticNeighborhoodService(
                        storage_provider=_spatial_storage(app_home, malformed_runtime),
                        app_home=app_home,
                        plugin_source_roots=source_roots,
                        runtime_loading_result=malformed_runtime,
                        provider_invoker=unexpected_provider,
                    )
                    with (
                        patch.object(service, "_read_snapshot", return_value=snapshot),
                        patch(
                            "branespace.app.services.relevance.spatial_neighborhoods.candidates.SpatialCandidateAccess.require_disclosure"
                        ),
                    ):
                        result = service.query(
                            SpatialSemanticNeighborhoodQuery(
                                focus_session_id=_id(1),
                                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                            )
                        )

                    self.assertEqual(result.state, "unavailable")
                    self.assertEqual(result.reason_code, "provider_unavailable")
                    self.assertEqual(
                        result.provider.provider_plugin_id,
                        SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
                    )
                    self.assertEqual(result.edges, ())

        self.assertEqual(provider_invocations, [])

    def test_mounted_runtime_generation_replacement_during_provider_call_fails_closed(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            source_roots, runtime = _activated_local_lexical_runtime(app_home)
            mounted = mount_plugin_runtime(
                home=app_home,
                loading_result=runtime,
                source_roots=source_roots,
            )
            replacement = replace(runtime)
            focus_session_id = _id(1)
            focus_record = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text="Shared graph semantics",
                output_text="Focus answer",
            )
            candidate = _stored_record(
                app_home,
                identity=20,
                session_id=_id(2),
                submitted_text="Shared graph semantics",
                output_text="Candidate answer",
            )
            relation = (
                focus_record.submitted_message_id,
                candidate.session_id,
                candidate.submitted_message_id,
                1_000_000,
            )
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
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(candidate,),
            )
            with (
                patch.object(service, "_read_snapshot", return_value=snapshot),
                patch(
                    "branespace.app.services.relevance.spatial_neighborhoods.candidates.SpatialCandidateAccess.require_disclosure"
                ),
            ):
                result = service.query(
                    SpatialSemanticNeighborhoodQuery(
                        focus_session_id=focus_session_id,
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    )
                )

        self.assertEqual(len(provider_calls), 1)
        self.assertIs(provider_calls[0]["runtime_loading_result"], runtime)
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason_code, "provider_runtime_drifted")
        self.assertEqual(
            result.provider.provider_plugin_id,
            SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
        )
        self.assertEqual(result.edges, ())

    def test_out_of_process_disable_revokes_loaded_route_until_durable_readmission(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            source_roots, runtime = _activated_local_lexical_runtime(app_home)
            focus_session_id = _id(1)
            focus_record = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text="John von Neumann architecture",
                output_text="Stored-program semantics",
            )
            candidate = _stored_record(
                app_home,
                identity=20,
                session_id=_id(2),
                submitted_text="von Neumann stored program",
                output_text="Related architecture",
            )
            relation = (
                focus_record.submitted_message_id,
                candidate.session_id,
                candidate.submitted_message_id,
                1_000_000,
            )
            provider_calls: list[object] = []
            successful_provider = _provider_returning(relation)

            def recording_provider(**kwargs: object) -> CapabilityProviderInvocationResult:
                provider_calls.append(kwargs)
                return successful_provider(**kwargs)

            service = SpatialSemanticNeighborhoodService(
                storage_provider=_spatial_storage(app_home, runtime),
                app_home=app_home,
                plugin_source_roots=source_roots,
                runtime_loading_result=runtime,
                provider_invoker=recording_provider,
            )
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(candidate,),
            )
            query = SpatialSemanticNeighborhoodQuery(
                focus_session_id=focus_session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )

            with (
                patch.object(service, "_read_snapshot", return_value=snapshot),
                patch(
                    "branespace.app.services.relevance.spatial_neighborhoods.candidates.SpatialCandidateAccess.require_disclosure"
                ),
            ):
                admitted = service.query(query)
                disabled = _run_branespace_cli(
                    "plugins",
                    "disable",
                    "--home",
                    str(app_home),
                    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
                )
                revoked = service.query(query)
                enabled = _run_branespace_cli(
                    "plugins",
                    "enable",
                    "--home",
                    str(app_home),
                    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
                )
                reactivated = _run_branespace_cli(
                    "plugins",
                    "activate",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(source_roots[0]),
                    "--plugin-source-root",
                    str(source_roots[1]),
                    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
                )
                still_stale = service.query(query)
                reloaded = load_plugin_runtime_providers(
                    home=app_home,
                    plugin_source_roots=source_roots,
                    storage_provider=service._storage.provider,
                )
                remounted = SpatialSemanticNeighborhoodService(
                    storage_provider=service._storage.provider,
                    app_home=app_home,
                    plugin_source_roots=source_roots,
                    runtime_loading_result=reloaded,
                    provider_invoker=recording_provider,
                )
                with (
                    patch.object(remounted, "_read_snapshot", return_value=snapshot),
                ):
                    readmitted = remounted.query(query)

        self.assertEqual(admitted.state, "ready")
        self.assertIn("Disabled plugin", disabled.stdout)
        self.assertEqual(revoked.state, "unavailable")
        # The selected preflight observes durable disablement before route invocation.
        self.assertEqual(revoked.reason_code, "provider_unavailable")
        self.assertIn("Enabled plugin", enabled.stdout)
        self.assertIn("activated: yes", reactivated.stdout)
        self.assertEqual(still_stale.state, "unavailable")
        self.assertEqual(readmitted.state, "ready")
        self.assertEqual(len(provider_calls), 2)

    def test_provider_deadline_is_bounded_and_late_result_is_not_published(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            focus_session_id = _id(1)
            focus_record = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text="Shared graph semantics",
                output_text="Focus answer",
            )
            candidate = _stored_record(
                app_home,
                identity=20,
                session_id=_id(2),
                submitted_text="Shared graph semantics",
                output_text="Candidate answer",
            )
            relation = (
                focus_record.submitted_message_id,
                candidate.session_id,
                candidate.submitted_message_id,
                1_000_000,
            )
            release = Event()
            provider_started = Event()
            provider_calls: list[object] = []
            successful_provider = _provider_returning(relation)

            def blocked_provider(**kwargs: object) -> CapabilityProviderInvocationResult:
                provider_calls.append(kwargs)
                provider_started.set()
                release.wait(5.0)
                return successful_provider(**kwargs)

            service = _service_with_admitted_test_provider(
                app_home=app_home,
                plugin_source_roots=(),
                provider_invoker=blocked_provider,
                provider_deadline_seconds=0.02,
            )
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(candidate,),
            )
            query = SpatialSemanticNeighborhoodQuery(
                focus_session_id=focus_session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )

            try:
                started_at = monotonic()
                with (
                    patch.object(service, "_read_snapshot", return_value=snapshot),
                    patch(
                        "branespace.app.services.relevance.spatial_neighborhoods.candidates.SpatialCandidateAccess.require_disclosure"
                    ),
                ):
                    timed_out = service.query(query)
                    still_settling = service.query(query)
                elapsed = monotonic() - started_at
            finally:
                release.set()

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
            focus_record = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text="Shared graph semantics",
                output_text="Focus answer",
            )
            candidate = _stored_record(
                app_home,
                identity=20,
                session_id=_id(2),
                submitted_text="Shared graph semantics",
                output_text="Candidate answer",
            )
            relation = (
                focus_record.submitted_message_id,
                candidate.session_id,
                candidate.submitted_message_id,
                1_000_000,
            )
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(candidate,),
            )
            archived = SpatialSemanticCandidateSnapshot(
                focus_archived=True,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(candidate,),
            )
            later_completion = _stored_record(
                app_home,
                identity=30,
                session_id=_id(3),
                submitted_text="A newly completed related turn",
                output_text="A newly completed answer",
            )
            completed = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(candidate, later_completion),
            )
            query = SpatialSemanticNeighborhoodQuery(
                focus_session_id=focus_session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
            archival_service = _service_with_admitted_test_provider(
                app_home=app_home,
                plugin_source_roots=(),
                provider_invoker=_provider_returning(relation),
            )
            with (
                patch.object(
                    archival_service,
                    "_read_snapshot",
                    side_effect=(snapshot, snapshot, archived),
                ),
                patch(
                    "branespace.app.services.relevance.spatial_neighborhoods.candidates.SpatialCandidateAccess.require_disclosure"
                ),
            ):
                archival_result = archival_service.query(query)

            completion_service = _service_with_admitted_test_provider(
                app_home=app_home,
                plugin_source_roots=(),
                provider_invoker=_provider_returning(relation),
            )
            with (
                patch.object(
                    completion_service,
                    "_read_snapshot",
                    side_effect=(snapshot, snapshot, completed),
                ),
                patch(
                    "branespace.app.services.relevance.spatial_neighborhoods.candidates.SpatialCandidateAccess.require_disclosure"
                ),
            ):
                completion_result = completion_service.query(query)

            content_id = candidate.submitted_content_object_id
            content_path = app_home / "objects" / "sha256" / content_id[:2] / content_id
            successful_provider = _provider_returning(relation)

            def corrupting_provider(**kwargs: object) -> CapabilityProviderInvocationResult:
                result = successful_provider(**kwargs)
                content_path.write_bytes(b"post-provider-content-drift")
                return result

            content_service = _service_with_admitted_test_provider(
                app_home=app_home,
                plugin_source_roots=(),
                provider_invoker=corrupting_provider,
            )
            with (
                patch.object(content_service, "_read_snapshot", return_value=snapshot),
                patch(
                    "branespace.app.services.relevance.spatial_neighborhoods.candidates.SpatialCandidateAccess.require_disclosure"
                ),
            ):
                content_result = content_service.query(query)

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
