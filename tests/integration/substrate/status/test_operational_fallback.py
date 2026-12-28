from __future__ import annotations

import asyncio
import shutil
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.runtime import (
    AppLifecycleHookDescriptor,
    AppLifecycleHookHandlerReference,
    ProviderHandlerReference,
)
from branespace.app.services.extensions.runtime.mounted.lifecycle import (
    deliver_app_lifecycle_signal,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_provider_handler_membrane,
)
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    database_path,
)
from branespace.data_layer.sqlite.operational_failures.reporting_health import (
    require_reporting_complete,
)
from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.substrate.operational_failures import OperationalStatusUnavailable
from tests.support.plugins.lifecycle import initialized_home
from tests.support.substrate.home import sqlite_storage_provider

PLUGIN = "ai.branespace.fixture.provider"
CAPABILITY = "fixture.operation"


class OperationalFallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        baseline = tempfile.TemporaryDirectory()
        cls.addClassCleanup(baseline.cleanup)
        cls.baseline = initialized_home(Path(baseline.name))

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.home = self.root / ".branespace"
        shutil.copytree(self.baseline, self.home)
        self.provider = sqlite_storage_provider(self.home)

    def active(self):
        with SQLiteDatabaseSessionFactory(database_path(self.home)).readonly() as connection:
            return SQLiteOperationalFailureStore(connection).list_active()

    def invoke(self, handler, *, unknown=False, invocation_id=None, reporter=None, history=None):
        request = CapabilityInvocationRequestEnvelope(
            invocation_id=invocation_id or uuid4().hex,
            command_name="capability.invoke",
            command_origin="local.cli",
            caller_plugin_id="ai.branespace.fixture.caller",
            capability_name=CAPABILITY,
            requested_provider_id=PLUGIN,
            selected_provider_id=PLUGIN,
            selected_provider_plugin_id=PLUGIN,
            selected_capability_name=CAPABILITY,
            selected_risk_class="low",
            payload={"private": "request-must-never-be-recorded"},
        )
        preparation = SimpleNamespace(
            app_home=self.home,
            command_name=request.command_name,
            command_origin=request.command_origin,
            command_allowed=True,
            command_reason="allowed",
            caller_plugin_id=request.caller_plugin_id,
            capability_name=CAPABILITY,
            requested_provider_id=PLUGIN,
            preflight=SimpleNamespace(
                runtime_loading_result=SimpleNamespace(
                    _publication_metadata=SimpleNamespace(history=history),
                )
            ),
        )
        return _invoke_provider_handler_membrane(
            storage_provider=self.provider,
            preparation=preparation,
            request_envelope=request,
            handler_ref=ProviderHandlerReference(PLUGIN, PLUGIN, CAPABILITY, handler),
            plugin_source_roots=(),
            vault=None,
            provider_exception_is_outcome_unknown=unknown,
            _operational_result_reporter=reporter,
        )

    def test_broken_contract_reporter_preserves_unknown_provider_outcome(self):
        def thrown(request):
            raise RuntimeError("private reporter or provider details")

        result = self.invoke(thrown, unknown=True, reporter=lambda state, code: thrown(None))
        self.assertEqual(result.invocation_state, "outcome_unknown")
        with self.assertRaises(OperationalStatusUnavailable):
            require_reporting_complete(self.home)

    def model_report(
        self,
        *,
        schema="model.infer.request.v1",
        runtime_revision="a",
        binding_revision="c",
        published_history=False,
        owned_capture=False,
    ):
        from branespace.app.services.models.inference.invocation_events import (
            ModelInvocationEventContext,
            capture_operational_failure,
        )

        request = CapabilityInvocationRequestEnvelope(
            invocation_id=uuid4().hex,
            command_name="capability.invoke",
            command_origin="local.cli",
            caller_plugin_id="ai.branespace.fixture.caller",
            capability_name="model.infer",
            requested_provider_id=PLUGIN,
            selected_provider_id=PLUGIN,
            selected_provider_plugin_id=PLUGIN,
            selected_capability_name="model.infer",
            selected_risk_class="high",
            payload={"private": "not-part-of-scope"},
        )
        context = ModelInvocationEventContext(
            request.invocation_id,
            request.command_name,
            request.command_origin,
            request.caller_plugin_id,
            request.capability_name,
            PLUGIN,
            PLUGIN,
            "same-model",
            schema,
            "deterministic_test",
            "none",
            None,
            "model.infer.authority_scope.v1",
            "sha256:" + "b" * 64,
        )
        prepared = SimpleNamespace(
            _storage_provider=self.provider,
            preparation=SimpleNamespace(app_home=self.home),
            request_envelope=request,
            operation_binding_context=SimpleNamespace(
                binding_digest="sha256:" + binding_revision * 64,
                bindings=(SimpleNamespace(provider_plugin_id=PLUGIN),),
            ),
            runtime_loading_result=SimpleNamespace(
                activated_manifest_digests=tuple(
                    SimpleNamespace(
                        plugin_id=plugin,
                        manifest_digest="sha256:" + "d" * 64,
                        runtime_artifact_revision="sha256:" + runtime_revision * 64,
                    )
                    for plugin in (request.caller_plugin_id, PLUGIN)
                ),
            ),
        )
        if published_history:
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                history = session.history.require_current(session.admitted_history)
            prepared.runtime_loading_result._publication_metadata = SimpleNamespace(history=history)
        if owned_capture:
            from branespace.app.services.operational_failures.fallback import (
                capture_bound_invocation,
            )

            with (
                self.provider.phase_session(expected_history=history) as owner,
                owner.admitted_transaction() as (session, _, _),
                patch.object(type(self.provider), "phase_session", side_effect=AssertionError),
                patch.object(type(self.provider), "session", side_effect=AssertionError),
            ):
                report = capture_bound_invocation(
                    prepared,
                    storage_session=session,
                    operation_scope_digest="sha256:" + binding_revision * 64,
                    resolvable_diagnostics=frozenset({"response_invalid", "timeout"}),
                )
            return report
        return capture_operational_failure(prepared, context)

    def test_published_model_cleanup_failure_discards_optional_recovery_proof(self):
        self.model_report(published_history=True)("response_invalid")
        provider_type = type(self.provider)
        original = provider_type.phase_session

        @contextmanager
        def failed_cleanup(provider, **options):
            with original(provider, **options) as owner:
                yield owner
            raise RuntimeError("synthetic read cleanup failure")

        with patch.object(provider_type, "phase_session", failed_cleanup):
            report = self.model_report(published_history=True)
        report("succeeded")
        self.assertEqual(self.active()[0].revision, 1)
        report("provider_failed", "timeout")
        self.assertEqual(self.active()[0].revision, 2)

    def test_foreign_captured_destination_cannot_supply_recovery_or_write_authority(self):
        from branespace.app.services.operational_failures.commands import record_observation
        from branespace.app.services.operational_failures.fallback import _capture_prior_in_history
        from branespace.kernel.domain.substrate.operational_failures import (
            FailureEvidence,
            FailureObservation,
        )

        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(session.admitted_history)
        foreign = replace(history, identity=replace(history.identity, store_id=str(uuid4())))
        destination, prior = _capture_prior_in_history(self.provider, foreign, None)
        self.assertEqual(destination, foreign)
        self.assertIsNone(prior)
        require_reporting_complete(self.home)
        self.assertIsNone(
            record_observation(
                self.home,
                FailureObservation(
                    "foreign",
                    PLUGIN,
                    "model.infer",
                    "scope",
                    "timeout",
                    (FailureEvidence("object", "invocation:foreign"),),
                ),
                storage_provider=self.provider,
                expected_history=destination,
            )
        )
        self.assertEqual(self.active(), ())
        with self.assertRaises(OperationalStatusUnavailable):
            require_reporting_complete(self.home)

    def test_missing_reporter_fences_only_an_actual_failed_result(self):
        from branespace.app.services.operational_failures.fallback import capture_bound_invocation

        prepared = SimpleNamespace(preparation=SimpleNamespace(app_home=self.home))
        report = capture_bound_invocation(prepared)
        report("succeeded")
        require_reporting_complete(self.home)
        report("outcome_unknown")
        with self.assertRaises(OperationalStatusUnavailable):
            require_reporting_complete(self.home)

    def test_late_typed_success_cannot_clear_a_newer_observation(self) -> None:
        self.model_report()("response_invalid")
        late_success = self.model_report()
        self.model_report()("response_invalid")
        late_success("succeeded")
        self.assertEqual(len(self.active()), 1)
        self.assertEqual(self.active()[0].revision, 2)

    def test_nonrecoverable_diagnoses_cannot_be_overwritten_by_recoverable_failure(self) -> None:
        for code in ("request_rejected", "access_denied", "provider_failed"):
            self.model_report()("provider_failed", code)
        unresolved = self.active()
        self.model_report()("response_invalid")
        self.model_report()("succeeded")
        self.assertEqual(self.active(), unresolved)
        self.assertEqual(len(unresolved), 3)

    async def deliver_lifecycle_hook(self, handler):
        descriptor = AppLifecycleHookDescriptor("same-hook", PLUGIN, "app.lifecycle.ready")
        return await deliver_app_lifecycle_signal(
            storage_provider=self.provider,
            home=self.home,
            signal_name=descriptor.signal_name,
            descriptors=(descriptor,),
            handlers=(
                AppLifecycleHookHandlerReference(
                    descriptor.hook_id, PLUGIN, descriptor.signal_name, handler
                ),
            ),
        )

    def test_failed_prior_lookup_preserves_success_and_unresolved_lifecycle_failure(self) -> None:
        async def broken(context):
            raise RuntimeError("private hook failure")

        async def healthy(context):
            return None

        self.assertEqual(asyncio.run(self.deliver_lifecycle_hook(broken)).failed_count, 1)
        prior = self.active()[0]
        with patch(
            "branespace.app.services.operational_failures.commands.read_active_failure",
            side_effect=RuntimeError("optional prior lookup unavailable"),
        ):
            result = asyncio.run(self.deliver_lifecycle_hook(healthy))
        self.assertEqual(result.delivered_count, 1)
        self.assertEqual(result.failed_count, 0)
        self.assertEqual(self.active(), (prior,))
        require_reporting_complete(self.home)


if __name__ == "__main__":
    unittest.main()
