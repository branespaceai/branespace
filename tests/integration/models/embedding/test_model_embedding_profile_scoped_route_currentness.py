from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from branespace.app.services.extensions.runtime import (
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_handoff
from branespace.app.services.models.embedding import bindings
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from tests.support.models.embedding_provider import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_PROVIDER_ID,
    ModelEmbeddingProviderFixture,
)
from tests.support.models.embedding_routes import (
    _build_profile_embedding_fixture,
    _runtime,
    _with_unrelated_route_noise,
)


@contextmanager
def _profile_fixture():
    with tempfile.TemporaryDirectory() as tmpdir:
        yield _build_profile_embedding_fixture(Path(tmpdir))


@contextmanager
def _profile_runtime():
    with _profile_fixture() as fixture, _runtime(fixture) as runtime:
        yield fixture, runtime


@contextmanager
def _mounted_runtime(fixture):
    runtime = _runtime(fixture)
    with runtime_result_handoff(runtime, owned=True):
        mounted = mount_plugin_runtime(
            home=fixture.app_home,
            loading_result=runtime,
            source_roots=(fixture.plugin_source_root,),
        )
    try:
        yield mounted
    finally:
        asyncio.run(mounted.stop())


class ProfileScopedModelEmbeddingRouteCurrentnessTests(unittest.TestCase):
    def test_unrelated_valid_and_hostile_runtime_entries_do_not_deny(self) -> None:
        with _profile_runtime() as (fixture, runtime):
            noisy_runtime = _with_unrelated_route_noise(runtime)
            _, seal = _resolve_profile(fixture, noisy_runtime)

            bindings._revalidate_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=(fixture.plugin_source_root,),
                runtime_snapshot=noisy_runtime,
                seal=seal,
            )
            _assert_revalidation_denied(self, fixture, replace(noisy_runtime), seal)


class EmbeddingPreparationOwnerTests(unittest.TestCase):
    def setUp(self):
        self.fixture = self.enterContext(_profile_fixture())
        self.mounted = self.enterContext(_mounted_runtime(self.fixture))
        self.runtime = self.mounted.loading_result
        self.inputs = _profile_inputs(self.fixture, self.runtime)
        self.roots = self.inputs["plugin_source_roots"]
        self.provider = self.runtime._publication_metadata.storage_provider

    def capture(self):
        return bindings._capture_profile_scoped_model_embedding_route_currentness(
            **self.inputs,
            mounted_runtime=self.mounted,
        )

    def resolved(self):
        return bindings._resolve_profile_scoped_model_embedding_operation_binding(
            **self.inputs,
            host_revalidate=lambda: None,
            mounted_runtime=self.mounted,
        )

    def seal(self, binding, previous):
        return bindings._seal_profile_scoped_model_embedding_operation_binding(
            plugin_source_roots=self.roots,
            runtime_snapshot=self.runtime,
            binding=binding,
            route=previous._route,
        )

    def _cleanup_refusal(self, *, sealing, close_mount=False):
        prepared = self.resolved() if sealing else None
        original = type(self.provider).phase_session
        exits = []

        @contextmanager
        def fail_after_cleanup(provider, **options):
            with original(provider, **options) as owner:
                yield owner
            exits.append(True)
            if close_mount:
                asyncio.run(self.mounted.stop())
            else:
                owner._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

        with (
            patch.object(type(self.provider), "phase_session", fail_after_cleanup),
            self.assertRaises(bindings.ModelEmbeddingBindingError),
        ):
            self.seal(*prepared) if sealing else self.capture()
        self.assertEqual(exits, [True])
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_seal_withholds_result_after_false_cleanup_receipt(self):
        self._cleanup_refusal(sealing=True)

    def test_capture_withholds_result_when_mount_closes_during_cleanup(self):
        self._cleanup_refusal(sealing=False, close_mount=True)


def _profile_inputs(fixture: ModelEmbeddingProviderFixture, runtime: Any):
    return dict(
        home=fixture.app_home,
        plugin_source_roots=(fixture.plugin_source_root,),
        runtime_snapshot=runtime,
        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
        provider_id=FIXTURE_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
    )


def _resolve_profile(fixture: ModelEmbeddingProviderFixture, runtime: Any):
    return bindings._resolve_profile_scoped_model_embedding_operation_binding(
        **_profile_inputs(fixture, runtime),
        host_revalidate=lambda: None,
    )


def _assert_revalidation_denied(
    test_case: unittest.TestCase,
    fixture: ModelEmbeddingProviderFixture,
    runtime: Any,
    seal: Any,
) -> None:
    with test_case.assertRaises(bindings.ModelEmbeddingBindingError) as raised:
        bindings._revalidate_profile_scoped_model_embedding_operation_binding(
            plugin_source_roots=(fixture.plugin_source_root,),
            runtime_snapshot=runtime,
            seal=seal,
        )
    test_case.assertEqual(
        str(raised.exception),
        bindings.MODEL_EMBED_BINDING_UNAVAILABLE_REASON,
    )


class OwnedEmbeddingMetadataCurrentnessTests(unittest.TestCase):
    @contextmanager
    def worker(self):
        from branespace.app.services.relevance.maintenance import worker_protocol
        from tests.integration.relevance.runtime.test_selected_worker_reporting import (
            SQLiteSelectedWorkerReportingTests,
        )

        case = SQLiteSelectedWorkerReportingTests(
            "test_embedding_claim_orders_started_bookkeeping_and_settles_exact_facts"
        )
        try:
            case.setUp()
            service, authorization = case._embedding_apply()
            # These controls exercise the callback-bearing metadata path. The
            # separately covered sealed-parent handoff does not call this resolver.
            with patch.object(worker_protocol, "claim_inputs", return_value=None):
                yield case, service, authorization
        finally:
            case.doCleanups()

    @contextmanager
    def after_resolver(self, case, mutate):
        import inspect
        import sys

        selected = next(
            item
            for item in case.mounted.loading_result.model_provider_option_resolvers
            if item.capability_name == "model.embed"
        )
        code = inspect.unwrap(selected.resolver).__code__
        previous = sys.getprofile()
        entered, completed = [], []
        in_progress = False
        errors = []

        def observe(frame, event, argument):
            nonlocal in_progress
            if previous is not None:
                previous(frame, event, argument)
            if event == "return" and frame.f_code is code and not entered and not in_progress:
                entered.append(True)
                in_progress = True
                try:
                    mutate()
                except Exception as error:
                    errors.append(error)
                    raise
                finally:
                    in_progress = False
                completed.append(True)

        sys.setprofile(observe)
        try:
            yield completed
        finally:
            sys.setprofile(previous)
        if errors:
            raise AssertionError("Metadata fault injection did not complete") from errors[0]
        self.assertEqual(entered, completed)
        self.assertFalse(in_progress)

    def withheld(self, case, attempt):
        self.assertEqual(str(attempt.state), "retry", attempt)
        self.assertFalse(case.call_log.exists())
        counts, traces, journal, vectors = case._embedding_facts(attempt.job_id)
        self.assertEqual((counts, traces, journal, vectors), ((0, 0, 0), 0, ("reserved",), 0))

    def test_equal_handler_and_resolver_replacements_after_metadata_callback_refuse(self):
        for field in ("provider_handlers", "model_provider_option_resolvers"):
            with self.subTest(field=field), self.worker() as (case, service, _):
                runtime = case.mounted.loading_result
                originals = getattr(runtime, field)
                selected = next(item for item in originals if item.capability_name == "model.embed")

                def mutate(runtime=runtime, field=field, selected=selected, originals=originals):
                    object.__setattr__(
                        runtime,
                        field,
                        tuple(replace(item) if item is selected else item for item in originals),
                    )

                try:
                    with self.after_resolver(case, mutate) as calls:
                        attempt = service.run_once()
                    self.assertEqual(calls, [True])
                    self.withheld(case, attempt)
                finally:
                    object.__setattr__(runtime, field, originals)

    def test_mount_stop_request_after_metadata_callback_refuses(self):
        from branespace.app.services.extensions.runtime.mounted.scopes import (
            PluginRuntimeOperationScopeUnavailable,
        )

        with self.worker() as (case, service, _):

            def mutate():
                # Stop closes preparation custody but cannot synchronously
                # finish revoking this same thread's active worker callback.
                with self.assertRaises(PluginRuntimeOperationScopeUnavailable):
                    asyncio.run(case.mounted.stop())
                self.assertTrue(case.mounted._profile_preparations_closed)
                with self.assertRaises(PluginRuntimeOperationScopeUnavailable):
                    case.mounted.open_operation_scope()

            with self.after_resolver(case, mutate) as calls:
                attempt = service.run_once()
            self.assertEqual(calls, [True])
            self.withheld(case, attempt)

    def test_equal_settings_republication_after_metadata_callback_refuses(self):
        from branespace.app.services.extensions.management.settings.commands import (
            replace_plugin_settings,
        )
        from tests.integration.relevance.runtime.test_selected_planner import VECTOR

        with self.worker() as (case, service, _):

            def mutate():
                original = case.settings.settings
                first = replace_plugin_settings(
                    home=case.home,
                    plugin_source_roots=(case.catalog,),
                    plugin_id=VECTOR,
                    settings=original,
                    expected_revision=case.settings.revision,
                    command_origin="local.cli",
                    storage_provider=case.storage,
                )
                second = replace_plugin_settings(
                    home=case.home,
                    plugin_source_roots=(case.catalog,),
                    plugin_id=VECTOR,
                    settings=original,
                    expected_revision=first.revision,
                    command_origin="local.cli",
                    storage_provider=case.storage,
                )
                self.assertNotEqual(first.revision, case.settings.revision)
                self.assertNotEqual(second.revision, first.revision)
                self.assertEqual(second.settings, original)

            with self.after_resolver(case, mutate) as calls:
                attempt = service.run_once()
            self.assertEqual(calls, [True])
            self.withheld(case, attempt)

    def test_exact_grant_revocation_after_metadata_callback_refuses(self):
        from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_REQUIRED_RISK_CLASS
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        with self.worker() as (case, service, authorization):
            child = authorization.embedding_preplan.document_embedding_child

            def mutate():
                authority = child.authority_scope
                with case.storage.session() as session, session.transaction() as scope:
                    ScopedPermissionGrantService(
                        grants=session.scoped_permissions,
                        events=session.events,
                        transactions=session,
                    ).revoke_in_current_transaction(
                        scope=scope,
                        caller_plugin_id=child.binding.caller_plugin_id,
                        capability_name=MODEL_EMBED_CAPABILITY_NAME,
                        risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
                        authority_scope_schema_id=authority.schema_id,
                        authority_scope_digest=authority.digest,
                        actor_id=None,
                    )

            with self.after_resolver(case, mutate) as calls:
                attempt = service.run_once()
            self.assertEqual(calls, [True])
            self.withheld(case, attempt)

    def test_unreadable_grant_in_post_metadata_snapshot_withholds_ready(self):
        from branespace.app.services.models.embedding import bound_storage

        with self.worker() as (case, service, _):
            original = bound_storage.read_exact_embedding_grant
            returned, failed = [], []

            def read(**options):
                if returned:
                    failed.append(options.get("_session") is not None)
                    raise RuntimeError("grant reader unavailable")
                return original(**options)

            with (
                self.after_resolver(case, lambda: returned.append(True)) as calls,
                patch.object(bound_storage, "read_exact_embedding_grant", read),
            ):
                attempt = service.run_once()
            self.assertEqual(calls, [True])
            self.assertEqual(failed, [True])
            self.withheld(case, attempt)

    def test_post_metadata_cleanup_loss_withholds_ready_and_does_not_replay(self):
        with self.worker() as (case, service, _):
            original = type(case.storage).phase_session
            returned, lost = [], []

            @contextmanager
            def unconfirmed(provider, **options):
                with original(provider, **options) as owner:
                    yield owner
                if returned and not lost:
                    lost.append(True)
                    owner._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

            with (
                self.after_resolver(case, lambda: returned.append(True)) as calls,
                patch.object(type(case.storage), "phase_session", unconfirmed),
            ):
                attempt = service.run_once()
            self.assertEqual(calls, [True])
            self.assertEqual(lost, [True])
            self.withheld(case, attempt)
            case._no_embedding_replay(service)


if __name__ == "__main__":
    unittest.main()
