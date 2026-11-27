from __future__ import annotations

import asyncio
import shutil
import tempfile
import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.runtime import (
    AppLifecycleHookDescriptor,
    AppLifecycleHookHandlerReference,
    ProviderHandlerReference,
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.mounted.lifecycle import (
    deliver_app_lifecycle_signal,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_provider_handler_membrane,
)
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.operational_failures.reporting_health import (
    require_reporting_complete,
)
from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    CapabilityProviderFailure,
    CapabilityProviderFailureCode,
)
from branespace.kernel.domain.substrate.operational_failures import OperationalStatusUnavailable
from tests.support.extensions.runtime_loading import (
    append_activation_success,
    install_enabled,
    load_manifest,
    write_manifest,
    write_runtime_module,
)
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

    def test_invocation_reporter_uses_captured_history_without_opening_storage(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(session.admitted_history)
        provider_type = type(self.provider)
        with (
            patch.object(provider_type, "session", side_effect=AssertionError("reporter read")),
            patch.object(
                provider_type, "phase_session", side_effect=AssertionError("reporter phase")
            ),
        ):
            result = self.invoke(lambda request: {"ok": True}, history=history)
        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(self.active(), ())

    def test_invocation_failure_still_admits_the_captured_reporting_history(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(session.admitted_history)

        def failure(request):
            return CapabilityProviderFailure(CapabilityProviderFailureCode.TIMEOUT)

        result = self.invoke(failure, history=history)
        self.assertEqual(result.invocation_state, "provider_failed")
        self.assertEqual(len(self.active()), 1)
        foreign = replace(history, identity=replace(history.identity, store_id=str(uuid4())))
        with patch(
            "branespace.app.services.operational_failures.commands.mark_reporting_unavailable"
        ) as unavailable:
            result = self.invoke(failure, history=foreign)
        self.assertEqual(result.invocation_state, "provider_failed")
        unavailable.assert_called_once()
        self.assertEqual(unavailable.call_args.args, (self.home,))
        self.assertEqual(unavailable.call_args.kwargs["stage"], "observation")
        self.assertEqual(len(self.active()), 1)

    def test_contract_owner_reports_once_after_normalization(self):
        seen = []
        result = self.invoke(
            lambda request: CapabilityProviderFailure(CapabilityProviderFailureCode.TIMEOUT),
            reporter=lambda state, code: seen.append((state, code)),
        )
        self.assertEqual(result.invocation_state, "provider_failed")
        self.assertEqual(seen, [("provider_failed", "timeout")])
        self.assertEqual(self.active(), ())
        require_reporting_complete(self.home)

    def test_broken_contract_reporter_preserves_unknown_provider_outcome(self):
        def thrown(request):
            raise RuntimeError("private reporter or provider details")

        result = self.invoke(thrown, unknown=True, reporter=lambda state, code: thrown(None))
        self.assertEqual(result.invocation_state, "outcome_unknown")
        with self.assertRaises(OperationalStatusUnavailable):
            require_reporting_complete(self.home)

    def test_declared_thrown_and_invalid_results_share_safe_envelope(self) -> None:
        def thrown(request):
            raise RuntimeError("secret-must-never-be-recorded")

        for count, (handler, code) in enumerate(
            (
                (
                    lambda request: CapabilityProviderFailure(
                        CapabilityProviderFailureCode.TIMEOUT
                    ),
                    "timeout",
                ),
                (thrown, "provider_failed"),
                (lambda request: object(), "response_invalid"),
            ),
            start=1,
        ):
            with self.subTest(code=code):
                self.invoke(handler)
                failures = self.active()
                self.assertEqual(len(failures), count)
                self.assertIn(code, {failure.diagnostic_code for failure in failures})
        self.assertTrue(all(failure.revision == 1 for failure in self.active()))
        with SQLiteDatabaseSessionFactory(database_path(self.home)).readonly() as connection:
            events = SQLiteEventStore(connection).list_events()
        recorded = repr(events)
        self.assertNotIn("secret-must-never-be-recorded", recorded)
        self.assertNotIn("request-must-never-be-recorded", recorded)

    def test_exact_invocation_duplicate_is_idempotent_and_unrelated_success_never_resolves(
        self,
    ) -> None:
        def handler(request):
            return CapabilityProviderFailure(CapabilityProviderFailureCode.TIMEOUT)

        self.invoke(handler, invocation_id="same-invocation")
        first = self.active()[0]
        self.invoke(handler, invocation_id="same-invocation")
        self.assertEqual(self.active()[0].revision, first.revision)
        self.invoke(lambda request: {})
        self.assertEqual(self.active(), (first,))
        self.invoke(handler)
        self.assertEqual(len(self.active()), 2)
        self.assertTrue(all(failure.previous_failure_id is None for failure in self.active()))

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

    def test_owned_model_capture_keeps_exact_prior_revision_without_another_session(self):
        self.model_report(published_history=True, owned_capture=True)("response_invalid")
        late = self.model_report(published_history=True, owned_capture=True)
        self.model_report(published_history=True, owned_capture=True)("response_invalid")
        late("succeeded")
        self.assertEqual(self.active()[0].revision, 2)
        self.model_report(published_history=True, owned_capture=True)("succeeded")
        self.assertEqual(self.active(), ())

    def test_owned_model_prior_read_failure_still_reports_new_failures(self):
        self.model_report(published_history=True, owned_capture=True)("response_invalid")
        with patch.object(SQLiteOperationalFailureStore, "get_active", side_effect=RuntimeError):
            report = self.model_report(published_history=True, owned_capture=True)
        report("succeeded")
        self.assertEqual(self.active()[0].revision, 1)
        report("provider_failed", "timeout")
        self.assertEqual(self.active()[0].revision, 2)

    def test_published_model_capture_preserves_exact_scope_and_prior_revision(self):
        self.model_report(published_history=True)("response_invalid")
        late = self.model_report(published_history=True)
        self.model_report(published_history=True)("response_invalid")
        late("succeeded")
        self.assertEqual(self.active()[0].revision, 2)
        self.model_report(published_history=True, binding_revision="f")("succeeded")
        self.assertEqual(len(self.active()), 1)
        self.model_report(published_history=True)("succeeded")
        self.assertEqual(self.active(), ())

    def test_published_model_optional_read_failure_still_reports_new_failure(self):
        self.model_report(published_history=True)("response_invalid")
        with patch.object(SQLiteOperationalFailureStore, "get_active", side_effect=RuntimeError):
            report = self.model_report(published_history=True)
        report("succeeded")
        self.assertEqual(self.active()[0].revision, 1)
        report("provider_failed", "timeout")
        self.assertEqual(self.active()[0].revision, 2)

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

    def test_prior_admission_failure_loses_no_report_and_preserves_failure_writer(self):
        from branespace.app.services.operational_failures.fallback import _capture_prior_in_history

        self.model_report(published_history=True)("response_invalid")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        with (
            patch.object(type(self.provider), "phase_session", side_effect=RuntimeError("busy")),
            patch.object(
                type(self.provider), "session", side_effect=AssertionError("extra admission")
            ),
        ):
            self.assertEqual(
                _capture_prior_in_history(self.provider, history, "problem"), (history, None)
            )
        require_reporting_complete(self.home)
        with patch.object(type(self.provider), "phase_session", side_effect=RuntimeError("busy")):
            report = self.model_report(published_history=True)
        report("succeeded")
        self.assertEqual(self.active()[0].revision, 1)
        require_reporting_complete(self.home)
        report("provider_failed", "timeout")
        self.assertEqual(self.active()[0].revision, 2)
        require_reporting_complete(self.home)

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

    def test_model_profiles_and_runtime_releases_do_not_resolve_each_other(self) -> None:
        self.model_report()("response_invalid")
        failed = self.active()[0]
        self.model_report(schema="model.infer.request.structured.v1")("succeeded")
        self.model_report(schema="model.infer.request.contextual.v1")("succeeded")
        self.model_report(runtime_revision="e")("succeeded")
        self.model_report(binding_revision="f")("succeeded")
        self.assertEqual(self.active(), (failed,))
        self.model_report()("succeeded")
        self.assertEqual(self.active(), ())
        self.model_report()("response_invalid")
        self.assertEqual(self.active()[0].previous_failure_id, failed.failure_id)

    def test_nonrecoverable_diagnoses_cannot_be_overwritten_by_recoverable_failure(self) -> None:
        for code in ("request_rejected", "access_denied", "provider_failed"):
            self.model_report()("provider_failed", code)
        unresolved = self.active()
        self.model_report()("response_invalid")
        self.model_report()("succeeded")
        self.assertEqual(self.active(), unresolved)
        self.assertEqual(len(unresolved), 3)

    def test_v1_scope_history_survives_narrow_success_and_projection_rebuild(self) -> None:
        from branespace.app.services.operational_failures.commands import record_observation
        from branespace.app.services.operational_failures.fallback import _key
        from branespace.kernel.domain.substrate.operational_failures import (
            FailureEvidence,
            FailureObservation,
        )

        old_scope = _key(
            "capability-scope",
            "ai.branespace.fixture.caller",
            PLUGIN,
            PLUGIN,
            "model.infer",
            "none",
            "same-model",
        )
        old_failure = record_observation(
            self.home,
            FailureObservation(
                _key("capability", old_scope),
                PLUGIN,
                "model.infer",
                old_scope,
                "response_invalid",
                (FailureEvidence("object", "capability-invocation:v1"),),
            ),
            storage_provider=self.provider,
        )
        self.model_report()("succeeded")
        self.model_report()("response_invalid")
        self.model_report()("succeeded")
        self.assertEqual(self.active(), (old_failure,))
        with SQLiteDatabaseSessionFactory(database_path(self.home)).existing() as connection:
            store = SQLiteOperationalFailureStore(connection)
            history = store.history(old_failure.failure_id)
            connection.execute("BEGIN IMMEDIATE")
            store.rebuild()
            connection.commit()
            self.assertEqual(store.list_active(), (old_failure,))
            self.assertEqual(store.history(old_failure.failure_id), history)

    def test_unknown_invocations_are_independent_and_success_never_settles_them(self) -> None:
        def thrown(request):
            raise RuntimeError("uncertain external call")

        self.invoke(thrown, unknown=True)
        self.invoke(thrown, unknown=True)
        self.invoke(lambda request: {})
        self.assertEqual(len(self.active()), 2)
        self.assertTrue(all(failure.outcome == "outcome_unknown" for failure in self.active()))

    def test_typed_model_validation_failure_and_proved_success(self) -> None:
        from branespace.app.services.governance.capabilities.invocations import membrane
        from branespace.app.services.models.inference import invoke_model_inference
        from tests.support.models.inference_provider import model_request
        from tests.support.models.scoped_authority import (
            SCOPED_MODEL_CALLER_PLUGIN_ID,
            SCOPED_MODEL_PROVIDER_ID,
            grant_scoped_model_infer,
            scoped_fixture,
        )

        with patch(
            "tests.support.models.scoped_authority.initialized_home", return_value=self.home
        ):
            _, source_root, _ = scoped_fixture(self.root)
        grant_scoped_model_infer(self.home, model_id="deterministic.echo")

        def invoke():
            return invoke_model_inference(
                home=self.home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                command_origin="local.cli",
                payload=model_request("private-model-input"),
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                plugin_source_roots=(source_root,),
            )

        normalize = membrane.result_from_provider_return

        def malformed(**kwargs):
            # A JSON object passes the generic membrane, but not the typed owner.
            return normalize(**{**kwargs, "provider_return": {"raw": "private-output"}})

        with patch.object(membrane, "result_from_provider_return", side_effect=malformed):
            for revision in (1, 2):
                result = invoke()
                self.assertEqual(result.invocation_state, "response_invalid")
                self.assertIsNone(result.response_envelope)
                self.assertEqual(len(self.active()), 1)
                failure = self.active()[0]
                self.assertEqual(failure.diagnostic_code, "response_invalid")
                self.assertEqual(failure.revision, revision)
                self.assertIsNone(failure.previous_failure_id)
        self.assertEqual(invoke().invocation_state, "succeeded")
        self.assertEqual(self.active(), ())
        with SQLiteDatabaseSessionFactory(database_path(self.home)).readonly() as connection:
            events = SQLiteEventStore(connection).list_events()
        self.assertNotIn("private-model-input", repr(events))
        self.assertNotIn("private-output", repr(events))

    def test_embedding_typed_validation_and_unknown_are_observed(self) -> None:
        from branespace.app.services.governance.capabilities.invocations import membrane
        from branespace.app.services.models.embedding import invoke_model_embedding
        from tests.support.models.embedding_invocations import grant_embedding_authority
        from tests.support.models.embedding_provider import (
            FIXTURE_CALLER_PLUGIN_ID,
            FIXTURE_PROVIDER_ID,
            build_model_embedding_fixture,
            model_embedding_request,
        )

        with patch(
            "tests.support.models.embedding_provider.initialized_home", return_value=self.home
        ):
            fixture = build_model_embedding_fixture(self.root)
        grant_embedding_authority(fixture)

        def invoke(purpose="retrieval_query"):
            return invoke_model_embedding(
                home=self.home,
                caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                command_origin="local.cli",
                payload=model_embedding_request("private-embedding-input", purpose=purpose),
                provider_id=FIXTURE_PROVIDER_ID,
                plugin_source_roots=(fixture.plugin_source_root,),
            )

        normalize = membrane.result_from_provider_return

        def malformed(**kwargs):
            return normalize(**{**kwargs, "provider_return": {"schema_version": 1}})

        with patch.object(membrane, "result_from_provider_return", side_effect=malformed):
            self.assertEqual(invoke().invocation_state, "response_invalid")
        self.assertEqual(len(self.active()), 1)
        self.assertEqual(self.active()[0].diagnostic_code, "response_invalid")
        query_failure = self.active()[0]
        self.assertEqual(invoke("retrieval_document").invocation_state, "succeeded")
        self.assertEqual(self.active(), (query_failure,))
        self.assertEqual(invoke().invocation_state, "succeeded")
        self.assertEqual(self.active(), ())
        with patch.object(
            membrane, "result_from_provider_return", side_effect=RuntimeError("private-failure")
        ):
            result = invoke()
            self.assertEqual(result.invocation_state, "provider_failed")
            self.assertEqual(
                result.provider_error_reason, "model_embedding_provider_outcome_unknown"
            )
        self.assertEqual(invoke().invocation_state, "succeeded")
        self.assertEqual(len(self.active()), 1)
        self.assertEqual(self.active()[0].outcome, "outcome_unknown")

    def test_failed_model_observer_capture_does_not_prevent_execution(self) -> None:
        from branespace.app.services.operational_failures.fallback import capture_bound_invocation

        class BrokenPrepared:
            preparation = SimpleNamespace(app_home=self.home)

            @property
            def request_envelope(self):
                raise RuntimeError("private-binding-diagnostic")

        prepared = BrokenPrepared()
        with patch(
            "branespace.app.services.operational_failures.commands.mark_reporting_unavailable"
        ) as mark:
            report = capture_bound_invocation(prepared)
            report("succeeded", None)
        mark.assert_not_called()
        self.assertEqual(self.active(), ())

    def test_reporting_failure_preserves_original_normalized_result(self) -> None:
        for marker_error in (None, OSError("synthetic unwritable local marker")):
            with (
                self.subTest(marker_available=marker_error is None),
                patch(
                    "branespace.app.services.operational_failures.commands.record_observation",
                    side_effect=RuntimeError("storage unavailable"),
                ),
                patch(
                    "branespace.app.services.operational_failures.commands.mark_reporting_unavailable",
                    side_effect=marker_error,
                ) as mark,
            ):
                result = self.invoke(lambda request: object())
            self.assertEqual(result.invocation_state, "response_invalid")
            mark.assert_called_once_with(self.home)

    def test_failed_lifecycle_hook_is_visible_and_next_hook_still_runs(self) -> None:
        reached = []

        async def broken(context):
            raise RuntimeError("private hook failure")

        async def healthy(context):
            reached.append(context.hook_id)

        descriptors = tuple(
            AppLifecycleHookDescriptor(name, PLUGIN, "app.lifecycle.ready")
            for name in ("a-broken", "b-healthy")
        )
        handlers = tuple(
            AppLifecycleHookHandlerReference(
                descriptor.hook_id, PLUGIN, descriptor.signal_name, handler
            )
            for descriptor, handler in zip(descriptors, (broken, healthy), strict=True)
        )
        result = asyncio.run(
            deliver_app_lifecycle_signal(
                storage_provider=self.provider,
                home=self.home,
                signal_name="app.lifecycle.ready",
                descriptors=descriptors,
                handlers=handlers,
            )
        )
        self.assertEqual(result.failed_count, 1)
        self.assertEqual(reached, ["b-healthy"])
        self.assertEqual(len(self.active()), 1)
        self.assertEqual(self.active()[0].operation, "app.lifecycle.ready")

    def test_skipped_optional_hook_neither_creates_nor_resolves_a_failure(self) -> None:
        descriptor = AppLifecycleHookDescriptor("same-hook", PLUGIN, "app.lifecycle.ready")

        def skip():
            result = asyncio.run(
                deliver_app_lifecycle_signal(
                    storage_provider=self.provider,
                    home=self.home,
                    signal_name=descriptor.signal_name,
                    descriptors=(descriptor,),
                    handlers=(),
                )
            )
            self.assertEqual(result.failed_count, 0)
            return self.active()

        self.assertEqual(skip(), ())

        async def broken(context):
            raise RuntimeError("private hook failure")

        asyncio.run(self.deliver_lifecycle_hook(broken))
        prior = self.active()
        self.assertEqual(len(prior), 1)
        self.assertEqual(skip(), prior)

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

    def test_failed_prior_lookup_still_records_newer_lifecycle_failure(self) -> None:
        async def broken(context):
            raise RuntimeError("private hook failure")

        self.assertEqual(asyncio.run(self.deliver_lifecycle_hook(broken)).failed_count, 1)
        prior = self.active()[0]
        concurrent_results = []

        async def succeeds_after_new_failure(context):
            # A newer delivery finishes while the older successful hook is in flight.
            concurrent_results.append(await self.deliver_lifecycle_hook(broken))

        with patch(
            "branespace.app.services.operational_failures.commands.read_active_failure",
            side_effect=RuntimeError("optional prior lookup unavailable"),
        ):
            result = asyncio.run(self.deliver_lifecycle_hook(succeeds_after_new_failure))
        self.assertEqual(result.delivered_count, 1)
        self.assertEqual(result.failed_count, 0)
        self.assertEqual(concurrent_results[0].failed_count, 1)
        self.assertEqual(concurrent_results[0].delivered_count, 0)
        (current,) = self.active()
        self.assertEqual(current.failure_id, prior.failure_id)
        self.assertEqual(current.revision, prior.revision + 1)
        self.assertEqual(current.diagnostic_code, "plugin_unavailable")
        require_reporting_complete(self.home)

    def test_repeated_runtime_load_failure_deduplicates_and_other_plugins_load(self) -> None:
        root = self.root / "plugins"
        for name, body in (
            ("broken", "def register(context):\n    raise RuntimeError('secret')\n"),
            ("healthy", "def register(context):\n    pass\n"),
        ):
            directory = root / name
            write_runtime_module(directory, f"{name}_runtime", body)
            manifest = write_manifest(
                directory / "plugin.json",
                plugin_id=f"ai.branespace.fixture.{name}",
                entrypoint=f"{name}_runtime:register",
            )
            with closing(connect_database(database_path(self.home))) as connection:
                install_enabled(SQLitePluginLifecycleStore(connection), manifest)
                append_activation_success(
                    SQLiteEventStore(connection), manifest, load_manifest(manifest)
                )
        for _ in range(2):
            with load_plugin_runtime_providers(
                home=self.home, plugin_source_roots=(root,)
            ) as result:
                states = [item.state.value for item in result.plugin_results]
                self.assertEqual(states, ["failed_entrypoint", "loaded"])
        (issue,) = self.active()
        self.assertEqual(issue.revision, 1)
        self.assertEqual(issue.operation, "plugin.runtime.load")


if __name__ == "__main__":
    unittest.main()
