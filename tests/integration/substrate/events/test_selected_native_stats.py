"""Optional statistics retain the admitted destination across actual callbacks."""

import fcntl
import shutil
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import (
    capture_native_statistics_repository,
    initialize_selected_core,
    select_core_storage,
)
from branespace.app.server.features.models.composition import AppModelTokenUsageReader
from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_provider_handler_membrane,
)
from branespace.bootstrap.storage.maintenance import CoreStorageMaintenance, stage_maintenance
from branespace.data_layer.sqlite.database.manager import connect_existing_database
from branespace.data_layer.sqlite.runtime.provider_selection import (
    maintain_personal_selection,
    migration_manifest_digest,
)
from branespace.data_layer.sqlite.substrate.statistics.repository import SQLiteNativeStatsRepository
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.substrate.native_stats import (
    INPUT_TOKENS,
    OUTPUT_TOKENS,
    AgentRunStatsScope,
    NativeStatsAggregate,
)
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.services.substrate.events.token_usage import token_usage_summary
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.substrate.events.test_native_stats import observation
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService


class SelectedNativeStatisticsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "personal"
        initialize_selected_core(self.home)
        self.selected = select_core_storage(self.home)
        self.addCleanup(self.selected.close)
        self.path = self.selected.home / self.selected.binding.destination
        self.repository = self.selected.native_statistics_repository()
        self.today = datetime.now(UTC).date()

    def invoke(self, handler, **keywords):
        request = CapabilityInvocationRequestEnvelope(
            str(uuid4()),
            "model.infer",
            "local.cli",
            "caller.plugin",
            "model.infer",
            None,
            "provider.first",
            "provider.first.plugin",
            "model.infer",
            "high",
            {},
        )
        result = _invoke_provider_handler_membrane(
            preparation=SimpleNamespace(
                app_home=self.home,
                command_name="model.infer",
                command_origin="local.cli",
                command_allowed=True,
                command_reason="allowed",
                caller_plugin_id="caller.plugin",
                capability_name="model.infer",
                requested_provider_id=None,
            ),
            request_envelope=request,
            handler_ref=ProviderHandlerReference(
                "provider.first",
                "provider.first.plugin",
                "model.infer",
                handler,
                True,
            ),
            plugin_source_roots=(),
            vault=None,
            **keywords,
        )
        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(dict(result.response_envelope.data), {"output": "fixture result"})

    def report(self, request, context):
        context.record_native_stats({INPUT_TOKENS: 10, OUTPUT_TOKENS: 5})
        return {"output": "fixture result"}

    def http(self):
        return TestClient(
            create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(KernelStatus(checks=())),
                    local_http_command_authority_verifier=FakeAuthorityVerifier(),
                    model_token_usage_reader=AppModelTokenUsageReader(repository=self.repository),
                )
            )
        )

    def test_selected_callback_records_and_normal_authenticated_overview_reads(self):
        self.invoke(self.report)
        with self.http() as client:
            self.assertEqual(client.get("/api/v1/model-token-usage").status_code, 401)
            response = client.get(
                "/api/v1/model-token-usage", headers={"Authorization": "Bearer test"}
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["total_tokens"], 15)
        self.assertEqual(response.json()["reported_calls"], 1)
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_optional_selection_failure_preserves_provider_result_and_no_counts(self):
        with patch(
            "branespace.app.services.governance.capabilities.invocations.native_stats."
            "capture_native_statistics_repository",
            side_effect=CoreStorageUnavailable("unavailable"),
        ):
            self.invoke(self.report)
        self.assertEqual(
            token_usage_summary(self.repository, days=30, today=self.today).reported_calls, 0
        )

    def test_busy_binding_is_nonblocking_and_does_not_create_an_observation(self):
        with (self.home / "config/core-storage.lock").open("r+") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            started = monotonic()
            self.invoke(self.report)
            self.assertLess(monotonic() - started, 0.2)
        self.assertEqual(
            token_usage_summary(self.repository, days=30, today=self.today).reported_calls, 0
        )

    def test_busy_native_writer_cannot_block_pre_effect_selection(self):
        called = []
        with closing(connect_existing_database(self.path)) as connection:
            connection.execute("BEGIN EXCLUSIVE")
            started = monotonic()

            def handler(request, context):
                called.append(monotonic() - started)
                return self.report(request, context)

            try:
                self.invoke(handler)
                self.assertLess(called[0], 0.2)
                self.assertLess(monotonic() - started, 0.5)
            finally:
                connection.rollback()
        self.assertEqual(
            token_usage_summary(self.repository, days=30, today=self.today).reported_calls, 0
        )

    def test_mid_effect_foreign_store_replacement_cannot_retarget_counts(self):
        foreign = self.root / "foreign"
        initialize_selected_core(foreign)
        foreign_path = foreign / self.selected.binding.destination
        previous = self.root / "previous.sqlite3"

        def handler(request, context):
            self.path.rename(previous)
            shutil.copy2(foreign_path, self.path)
            return self.report(request, context)

        self.invoke(handler)
        for path in (previous, self.path, foreign_path):
            self.assertEqual(
                token_usage_summary(
                    SQLiteNativeStatsRepository(path), days=30, today=self.today
                ).reported_calls,
                0,
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.repository.record(observation())
        with self.http() as client:
            response = client.get(
                "/api/v1/model-token-usage", headers={"Authorization": "Bearer test"}
            )
        self.assertEqual(response.status_code, 503)

    def test_retained_repository_refuses_a_later_canonical_artifact_revision(self):
        before = self.selected.binding
        after = replace(before, artifact_digest="1" * 64, selection_revision=2)
        maintain_personal_selection(
            self.path,
            before=before.admitted_revision,
            after=after.admitted_revision,
            migration_digest=migration_manifest_digest(),
        )
        for operation in (
            lambda: self.repository.record(observation()),
            lambda: token_usage_summary(self.repository, days=30, today=self.today),
            lambda: self.repository.read_agent_runs(
                (AgentRunStatsScope(*(str(uuid4()) for _ in range(3))),)
            ),
        ):
            with self.assertRaises(CoreStorageUnavailable):
                operation()
        self.assertEqual(
            token_usage_summary(
                SQLiteNativeStatsRepository(self.path), days=30, today=self.today
            ).reported_calls,
            0,
        )

    def test_admitted_usage_reads_the_whole_run_page_in_one_statement(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        scopes = tuple(AgentRunStatsScope(*(str(uuid4()) for _ in range(3))) for _ in range(3))
        expected = {scope.invocation_id: NativeStatsAggregate({}, 0, 0, 0) for scope in scopes}
        self.assertEqual(self.repository.read_agent_runs(scopes), expected)
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with meter.enabled(), meter.measure("run_page"):
            self.assertEqual(self.repository.read_agent_runs(scopes), expected)
        self.assertEqual(meter.report()["windows"]["run_page"]["product"]["execute"], 1)

    def test_unsettled_maintenance_is_not_a_reporting_admission(self):
        before = self.selected.binding
        stage_maintenance(
            self.home,
            CoreStorageMaintenance(
                before,
                replace(before, artifact_digest="1" * 64, selection_revision=2),
                migration_manifest_digest(),
            ),
        )
        with (
            self.assertRaises(CoreStorageUnavailable),
            capture_native_statistics_repository(self.home),
        ):
            pass
        self.invoke(self.report)
        self.assertEqual(
            token_usage_summary(self.repository, days=30, today=self.today).reported_calls, 0
        )

    def test_explicit_falsy_repository_is_used_without_default_selection(self):
        class FalsyRepository:
            def __bool__(self):
                return False

            record = Mock()

        repository = FalsyRepository()
        with patch(
            "branespace.app.services.governance.capabilities.invocations.native_stats."
            "capture_native_statistics_repository",
            side_effect=AssertionError("unexpected fallback"),
        ):
            self.invoke(self.report, native_stats_repository=repository)
        repository.record.assert_called_once()
        self.assertEqual(
            token_usage_summary(self.repository, days=30, today=self.today).reported_calls, 0
        )
