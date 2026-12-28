"""Optional statistics retain the admitted destination across actual callbacks."""

import fcntl
import shutil
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import (
    initialize_selected_core,
    select_core_storage,
)
from branespace.app.server.features.models.composition import AppModelTokenUsageReader
from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_provider_handler_membrane,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database
from branespace.data_layer.sqlite.substrate.statistics.repository import SQLiteNativeStatsRepository
from branespace.kernel.domain.substrate.native_stats import (
    INPUT_TOKENS,
    OUTPUT_TOKENS,
)
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.services.substrate.events.token_usage import token_usage_summary
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.substrate.events.test_native_stats import invocation_inputs, observation
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
from tests.support.substrate.home import initialized_home


class SelectedNativeStatisticsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = initialized_home(self.root)
        self.selected = select_core_storage(self.home)
        self.addCleanup(self.selected.close)
        self.path = self.selected.home / self.selected.binding.destination
        self.repository = self.selected.native_statistics_repository()
        self.today = datetime.now(UTC).date()

    def invoke(self, handler, **keywords):
        request, preparation = invocation_inputs(self.home, str(uuid4()), "model.infer")
        result = _invoke_provider_handler_membrane(
            preparation=preparation,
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
