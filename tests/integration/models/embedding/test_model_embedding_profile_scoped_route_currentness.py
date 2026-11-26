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
from uuid import uuid4

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelProviderOptionsResolverReference,
    PluginRuntimeLoadResult,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
    mount_plugin_runtime,
)
from branespace.app.services.models.embedding import bindings
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from tests.support.models.embedding_provider import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_PROVIDER_ID,
    FIXTURE_PROVIDER_PLUGIN_ID,
    ModelEmbeddingProviderFixture,
)
from tests.support.models.embedding_routes import (
    _UNRELATED_PLUGIN_ID,
    _build_profile_embedding_fixture,
    _registry_with_selected,
    _runtime,
    _selected_provider,
    _with_unrelated_route_noise,
)


class _LoggedPropertyNoise:
    def __init__(self, calls: list[str]) -> None:
        self._calls = calls

    def _read(self, field_name: str) -> str:
        self._calls.append(field_name)
        return "ai.branespace.fixture.dynamic_noise"

    @property
    def plugin_id(self) -> str:
        return self._read("plugin_id")

    @property
    def provider_id(self) -> str:
        return self._read("provider_id")

    @property
    def provider_plugin_id(self) -> str:
        return self._read("provider_plugin_id")

    @property
    def capability_name(self) -> str:
        return self._read("capability_name")

    @property
    def steward_plugin_id(self) -> str:
        return self._read("steward_plugin_id")

    @property
    def contract_id(self) -> str:
        return self._read("contract_id")

    @property
    def contract_digest(self) -> str:
        return self._read("contract_digest")


class _LoggedGetattributeNoise:
    def __init__(self, calls: list[str]) -> None:
        object.__setattr__(self, "_calls", calls)

    def __getattribute__(self, field_name: str) -> Any:
        calls = object.__getattribute__(self, "_calls")
        calls.append(field_name)
        return "ai.branespace.fixture.dynamic_noise"


class ProfileScopedModelEmbeddingRouteCurrentnessTests(unittest.TestCase):
    def test_replaced_options_resolver_is_rejected_before_any_callback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = self.enterContext(_runtime(fixture))
            selected = _selected_options_resolver(runtime)
            original_capture = bindings._capture_profile_scoped_model_embedding_route_currentness
            replacement_calls = 0

            def replacement_resolver(_query: Any, _context: Any) -> Any:
                nonlocal replacement_calls
                replacement_calls += 1
                raise AssertionError("replacement options resolver must not run")

            def capture_then_replace(**kwargs: Any) -> Any:
                route = original_capture(**kwargs)
                replacement = replace(selected, resolver=replacement_resolver)
                object.__setattr__(
                    runtime,
                    "model_provider_option_resolvers",
                    tuple(
                        replacement if candidate is selected else candidate
                        for candidate in runtime.model_provider_option_resolvers
                    ),
                )
                return route

            with (
                patch.object(
                    bindings,
                    "_capture_profile_scoped_model_embedding_route_currentness",
                    side_effect=capture_then_replace,
                ),
                self.assertRaises(bindings.ModelEmbeddingBindingError) as raised,
            ):
                _resolve_profile(fixture, runtime)

            self.assertEqual(
                str(raised.exception),
                bindings.MODEL_EMBED_BINDING_UNAVAILABLE_REASON,
            )
            self.assertEqual(replacement_calls, 0)
            self.assertEqual(fixture.provider_call_count, 0)

    def test_route_is_captured_before_the_single_options_callback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = self.enterContext(_runtime(fixture))
            original_resolver = _selected_options_resolver(runtime)
            selected_handler = _selected_handler(runtime)
            calls: list[str] = []

            def mutate_route_during_options(query: Any, context: Any) -> Any:
                calls.append("options")
                replacement = replace(selected_handler)
                object.__setattr__(
                    runtime,
                    "provider_handlers",
                    tuple(
                        replacement if item is selected_handler else item
                        for item in runtime.provider_handlers
                    ),
                )
                return original_resolver.resolve(query, context)

            runtime = _with_options_resolver(
                runtime,
                resolver=mutate_route_during_options,
            )

            with self.assertRaises(bindings.ModelEmbeddingBindingError) as raised:
                _resolve_profile(fixture, runtime)

            self.assertEqual(
                str(raised.exception),
                bindings.MODEL_EMBED_BINDING_UNAVAILABLE_REASON,
            )
            self.assertEqual(calls, ["options"])

    def test_success_invokes_options_once_and_revalidation_invokes_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = self.enterContext(_runtime(fixture))
            original_resolver = _selected_options_resolver(runtime)
            calls: list[str] = []

            def counting_resolver(query: Any, context: Any) -> Any:
                calls.append("options")
                return original_resolver.resolve(query, context)

            runtime = _with_options_resolver(runtime, resolver=counting_resolver)
            binding, seal = _resolve_profile(fixture, runtime)

            self.assertEqual(binding.provider_id, FIXTURE_PROVIDER_ID)
            self.assertEqual(calls, ["options"])

            bindings._revalidate_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=(fixture.plugin_source_root,),
                runtime_snapshot=runtime,
                seal=seal,
            )

            self.assertEqual(calls, ["options"])

            # The resolved definition belongs to the pre-callback configuration
            # frontier. A later same-value settings write still retires it.
            from branespace.kernel.domain.extensions.plugin_settings import (
                PLUGIN_SETTINGS_EVENT_SOURCE,
                PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
            )
            from tests.support.substrate.home import sqlite_storage_provider

            provider = sqlite_storage_provider(
                fixture.app_home, expected_history=runtime._publication_metadata.history
            )
            observation = seal._route._metadata_observation
            self.assertIsNotNone(observation.cursor)
            for plugin_id in (
                _UNRELATED_PLUGIN_ID,
                FIXTURE_PROVIDER_PLUGIN_ID,
                FIXTURE_PROVIDER_PLUGIN_ID,
            ):
                with provider.session() as session, session.transaction() as scope:
                    session.events.append_in_current_transaction(
                        scope=scope,
                        event_type=PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
                        source=PLUGIN_SETTINGS_EVENT_SOURCE,
                        actor_id="synthetic.operator",
                        payload={"plugin_id": plugin_id, "schema_version": 1},
                    )
                with (
                    provider.phase_session(readonly=True) as owner,
                    owner.admitted_read() as (session, _),
                ):
                    if plugin_id == _UNRELATED_PLUGIN_ID:
                        observation.require_current(session, seal._route)
                    else:
                        with self.assertRaises(bindings.ModelEmbeddingBindingError):
                            observation.require_current(session, seal._route)
            self.assertEqual(calls, ["options"])

    def test_selected_handler_and_options_resolver_callable_drift_fails(self) -> None:
        cases = ("handler", "options_resolver")
        for case in cases:
            with (
                self.subTest(case=case),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_profile_embedding_fixture(Path(tmpdir))
                runtime = self.enterContext(_runtime(fixture))
                _, seal = _resolve_profile(fixture, runtime)

                if case == "handler":
                    selected = _selected_handler(runtime)

                    def replacement_handler(_request: Any, _context: Any) -> Any:
                        raise AssertionError("replacement handler must not run")

                    object.__setattr__(selected, "handler", replacement_handler)
                else:
                    selected = _selected_options_resolver(runtime)

                    def replacement_resolver(_query: Any, _context: Any) -> Any:
                        raise AssertionError("replacement resolver must not run")

                    object.__setattr__(selected, "resolver", replacement_resolver)

                _assert_revalidation_denied(self, fixture, runtime, seal)

    def test_selected_handler_and_options_equal_reference_replacement_fails(self) -> None:
        cases = ("handler", "options_resolver")
        for case in cases:
            with (
                self.subTest(case=case),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_profile_embedding_fixture(Path(tmpdir))
                runtime = self.enterContext(_runtime(fixture))
                _, seal = _resolve_profile(fixture, runtime)

                if case == "handler":
                    selected = _selected_handler(runtime)
                    replacement = replace(selected)
                    runtime = replace(
                        runtime,
                        provider_handlers=tuple(
                            replacement if item is selected else item
                            for item in runtime.provider_handlers
                        ),
                    )
                else:
                    selected = _selected_options_resolver(runtime)
                    replacement = replace(selected)
                    runtime = replace(
                        runtime,
                        model_provider_option_resolvers=tuple(
                            replacement if item is selected else item
                            for item in runtime.model_provider_option_resolvers
                        ),
                    )

                _assert_revalidation_denied(self, fixture, runtime, seal)

    def test_selected_static_runtime_route_replacement_fails(self) -> None:
        cases = (
            "provider",
            "authority",
            "caller_activation",
            "provider_activation",
            "sidecar",
            "load_result",
        )
        for case in cases:
            with (
                self.subTest(case=case),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_profile_embedding_fixture(Path(tmpdir))
                runtime = self.enterContext(_runtime(fixture))
                _, seal = _resolve_profile(fixture, runtime)

                if case == "provider":
                    selected = _selected_provider(runtime)
                    runtime = replace(
                        runtime,
                        active_capabilities=_registry_with_selected(
                            replace(selected),
                        ),
                    )
                elif case == "authority":
                    selected = _selected_authority(runtime)
                    runtime = replace(
                        runtime,
                        model_embedding_authorities=tuple(
                            replace(selected) if item is selected else item
                            for item in runtime.model_embedding_authorities
                        ),
                    )
                elif case in {"caller_activation", "provider_activation"}:
                    selected_plugin_id = (
                        FIXTURE_CALLER_PLUGIN_ID
                        if case == "caller_activation"
                        else FIXTURE_PROVIDER_PLUGIN_ID
                    )
                    selected = _selected_activation(runtime, selected_plugin_id)
                    runtime = replace(
                        runtime,
                        activated_manifest_digests=tuple(
                            replace(selected) if item is selected else item
                            for item in runtime.activated_manifest_digests
                        ),
                    )
                elif case == "sidecar":
                    selected = _selected_sidecar(runtime)
                    runtime = replace(
                        runtime,
                        provider_contract_sidecars=tuple(
                            replace(selected) if item is selected else item
                            for item in runtime.provider_contract_sidecars
                        ),
                    )
                else:
                    selected = _selected_load_result(runtime)
                    runtime = replace(
                        runtime,
                        plugin_results=tuple(
                            replace(selected) if item is selected else item
                            for item in runtime.plugin_results
                        ),
                    )

                _assert_revalidation_denied(self, fixture, runtime, seal)

    def test_unpublished_runtime_cannot_resolve_profile_options(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = replace(self.enterContext(_runtime(fixture)), _publication_metadata=None)
            calls = []
            runtime = _with_options_resolver(
                runtime, resolver=lambda _query, _context: calls.append("options")
            )
            with self.assertRaises(bindings.ModelEmbeddingBindingError):
                _resolve_profile(fixture, runtime)
            self.assertEqual(calls, [])

    def test_unrelated_valid_and_hostile_runtime_entries_do_not_deny(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = self.enterContext(_runtime(fixture))
            noisy_runtime = _with_unrelated_route_noise(runtime)
            _, seal = _resolve_profile(fixture, noisy_runtime)

            bindings._revalidate_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=(fixture.plugin_source_root,),
                runtime_snapshot=noisy_runtime,
                seal=seal,
            )
            _assert_revalidation_denied(self, fixture, replace(noisy_runtime), seal)

    def test_wrong_type_runtime_noise_is_only_inspected_statically(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = self.enterContext(_runtime(fixture))
            mounted = mount_plugin_runtime(
                home=fixture.app_home,
                loading_result=runtime,
                source_roots=(fixture.plugin_source_root,),
            )
            self.assertIsNone(mounted._published_currentness)
            calls: list[str] = []
            noise = (_LoggedPropertyNoise(calls), _LoggedGetattributeNoise(calls))
            tuple_fields = (
                "activated_manifest_digests",
                "provider_contract_sidecars",
                "provider_handlers",
                "plugin_results",
                "model_embedding_authorities",
                "model_provider_option_resolvers",
            )
            originals = {
                field_name: object.__getattribute__(runtime, field_name)
                for field_name in tuple_fields
            }
            selected_load_result = next(
                result
                for result in runtime.plugin_results
                if result.plugin_id == FIXTURE_PROVIDER_PLUGIN_ID
            )
            original_nested_sidecars = selected_load_result.provider_contract_sidecars
            try:
                for field_name in tuple_fields:
                    object.__setattr__(
                        runtime,
                        field_name,
                        (*originals[field_name], *noise),
                    )
                object.__setattr__(
                    selected_load_result,
                    "provider_contract_sidecars",
                    (*original_nested_sidecars, *noise),
                )

                _, seal = bindings._resolve_profile_scoped_model_embedding_operation_binding(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.plugin_source_root,),
                    runtime_snapshot=runtime,
                    caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                    provider_id=FIXTURE_PROVIDER_ID,
                    model_id=FIXTURE_MODEL_ID,
                    host_revalidate=lambda: None,
                    mounted_runtime=mounted,
                )
                bindings._revalidate_profile_scoped_model_embedding_operation_binding(
                    plugin_source_roots=(fixture.plugin_source_root,),
                    runtime_snapshot=runtime,
                    seal=seal,
                )
            finally:
                for field_name, original in originals.items():
                    object.__setattr__(runtime, field_name, original)
                object.__setattr__(
                    selected_load_result,
                    "provider_contract_sidecars",
                    original_nested_sidecars,
                )
                asyncio.run(mounted.stop())

            self.assertEqual(calls, [])
            self.assertEqual(fixture.provider_call_count, 0)

    def test_global_source_uncertainty_denies_revalidation(self) -> None:
        for field_name in ("source_error_count", "source_conflict_count"):
            with (
                self.subTest(field_name=field_name),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_profile_embedding_fixture(Path(tmpdir))
                runtime = self.enterContext(_runtime(fixture))
                _, seal = _resolve_profile(fixture, runtime)
                uncertain = replace(runtime, **{field_name: 1})

                _assert_revalidation_denied(self, fixture, uncertain, seal)

    def test_duplicate_selected_provider_id_across_plugins_denies_before_callback(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = self.enterContext(_runtime(fixture))
            original_resolver = _selected_options_resolver(runtime)
            calls: list[str] = []

            def counting_resolver(query: Any, context: Any) -> Any:
                calls.append("options")
                return original_resolver.resolve(query, context)

            runtime = _with_options_resolver(runtime, resolver=counting_resolver)
            registry = _registry_with_selected(
                _selected_provider(runtime),
                unrelated_provider_id="ai.branespace.fixture.decoy",
            )
            duplicate = ActiveCapabilityProviderDescriptor(
                provider_id=FIXTURE_PROVIDER_ID,
                provider_plugin_id=_UNRELATED_PLUGIN_ID,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
            )
            registry._descriptors_by_capability[MODEL_EMBED_CAPABILITY_NAME].add(  # noqa: SLF001
                duplicate
            )
            runtime = replace(runtime, active_capabilities=registry)

            with self.assertRaises(bindings.ModelEmbeddingBindingError):
                _resolve_profile(fixture, runtime)

            self.assertEqual(calls, [])

    def test_generic_bindings_preserve_the_selected_profile_target_without_effects(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            runtime = self.enterContext(_runtime(fixture))
            expected, _ = _resolve_profile(fixture, runtime)
            arguments = dict(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                runtime_snapshot=runtime,
                caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                provider_id=FIXTURE_PROVIDER_ID,
                model_id=FIXTURE_MODEL_ID,
                storage_provider=runtime._publication_metadata.storage_provider,
            )
            resolved = bindings.resolve_model_embedding_binding(**arguments)
            operation = bindings.resolve_model_embedding_operation_binding(**arguments)
            self.assertEqual(resolved.binding.digest, expected.digest)
            self.assertEqual(operation.digest, expected.digest)
            self.assertEqual(fixture.provider_call_count, 0)


class EmbeddingPreparationOwnerTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.fixture = _build_profile_embedding_fixture(Path(temporary))
        self.runtime = self.enterContext(_runtime(self.fixture))
        self.roots = (self.fixture.plugin_source_root,)
        self.provider = self.runtime._publication_metadata.storage_provider
        self.mounted = mount_plugin_runtime(
            home=self.fixture.app_home,
            loading_result=self.runtime,
            source_roots=self.roots,
        )
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))

    def capture(self):
        return bindings._capture_profile_scoped_model_embedding_route_currentness(
            home=self.fixture.app_home,
            plugin_source_roots=self.roots,
            runtime_snapshot=self.runtime,
            caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
            provider_id=FIXTURE_PROVIDER_ID,
            model_id=FIXTURE_MODEL_ID,
            mounted_runtime=self.mounted,
        )

    def resolved(self):
        return bindings._resolve_profile_scoped_model_embedding_operation_binding(
            home=self.fixture.app_home,
            plugin_source_roots=self.roots,
            runtime_snapshot=self.runtime,
            caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
            provider_id=FIXTURE_PROVIDER_ID,
            model_id=FIXTURE_MODEL_ID,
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

    def test_capture_withholds_result_after_false_cleanup_receipt(self):
        self._cleanup_refusal(sealing=False)

    def test_seal_withholds_result_after_false_cleanup_receipt(self):
        self._cleanup_refusal(sealing=True)

    def test_capture_withholds_result_when_mount_closes_during_cleanup(self):
        self._cleanup_refusal(sealing=False, close_mount=True)

    def test_seal_withholds_result_when_mount_closes_during_cleanup(self):
        self._cleanup_refusal(sealing=True, close_mount=True)

    def test_capture_rejects_foreign_original_history_before_resolver(self):
        publication = self.runtime._publication_metadata
        identity = replace(publication.history.identity, history_id=str(uuid4()))
        history = replace(publication.history, identity=identity, history_id=identity.history_id)
        object.__setattr__(
            self.runtime, "_publication_metadata", replace(publication, history=history)
        )
        with self.assertRaises(bindings.ModelEmbeddingBindingError):
            self.capture()
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_capture_rejects_publication_replacement_during_acquisition(self):
        original = bindings._resolve_profile_scoped_model_embedding_route_currentness
        publication = self.runtime._publication_metadata

        def replace_after_read(**values):
            result = original(**values)
            object.__setattr__(self.runtime, "_publication_metadata", replace(publication))
            return result

        with (
            patch.object(
                bindings,
                "_resolve_profile_scoped_model_embedding_route_currentness",
                side_effect=replace_after_read,
            ),
            self.assertRaises(bindings.ModelEmbeddingBindingError),
        ):
            self.capture()

    def test_capture_refuses_native_transaction_control_during_validation(self):
        original = bindings._resolve_profile_scoped_model_embedding_route_currentness
        attempted = []

        def replace_before_validation(**values):
            session = values["storage_session"]
            self.assertIsNotNone(session)
            attempted.append(True)
            session._connection.execute("ROLLBACK")
            session._connection.execute("BEGIN")
            return original(**values)

        with (
            patch.object(
                bindings,
                "_resolve_profile_scoped_model_embedding_route_currentness",
                side_effect=replace_before_validation,
            ),
            self.assertRaises(bindings.ModelEmbeddingBindingError),
        ):
            self.capture()
        self.assertEqual(attempted, [True])
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_capture_rejects_committed_revocation_before_static_validation(self):
        from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin

        disable_plugin(
            home=self.fixture.app_home,
            plugin_source_roots=self.roots,
            plugin_id=FIXTURE_PROVIDER_PLUGIN_ID,
            command_origin="local.cli",
        )
        with self.assertRaises(bindings.ModelEmbeddingBindingError):
            self.capture()
        self.assertEqual(self.fixture.provider_call_count, 0)


def _resolve_profile(fixture: ModelEmbeddingProviderFixture, runtime: Any):
    return bindings._resolve_profile_scoped_model_embedding_operation_binding(
        home=fixture.app_home,
        plugin_source_roots=(fixture.plugin_source_root,),
        runtime_snapshot=runtime,
        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
        provider_id=FIXTURE_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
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


def _selected_authority(runtime: Any) -> ModelEmbeddingProviderAuthorityDescriptor:
    return next(
        item
        for item in runtime.model_embedding_authorities
        if item.provider_id == FIXTURE_PROVIDER_ID
    )


def _selected_activation(
    runtime: Any,
    plugin_id: str,
) -> ActivatedPluginManifestDigest:
    return next(item for item in runtime.activated_manifest_digests if item.plugin_id == plugin_id)


def _selected_sidecar(runtime: Any) -> ProviderContractSidecarResult:
    return next(
        item
        for item in runtime.provider_contract_sidecars
        if item.provider_id == FIXTURE_PROVIDER_ID
    )


def _selected_handler(runtime: Any) -> ProviderHandlerReference:
    return next(
        item
        for item in runtime.provider_handlers
        if item.provider_id == FIXTURE_PROVIDER_ID
        and item.capability_name == MODEL_EMBED_CAPABILITY_NAME
    )


def _selected_options_resolver(runtime: Any) -> ModelProviderOptionsResolverReference:
    return next(
        item
        for item in runtime.model_provider_option_resolvers
        if item.provider_id == FIXTURE_PROVIDER_ID
        and item.capability_name == MODEL_EMBED_CAPABILITY_NAME
    )


def _selected_load_result(runtime: Any) -> PluginRuntimeLoadResult:
    return next(
        item for item in runtime.plugin_results if item.plugin_id == FIXTURE_PROVIDER_PLUGIN_ID
    )


def _with_options_resolver(runtime: Any, *, resolver: Any):
    selected = _selected_options_resolver(runtime)
    replacement = ModelProviderOptionsResolverReference(
        provider_id=selected.provider_id,
        provider_plugin_id=selected.provider_plugin_id,
        capability_name=selected.capability_name,
        resolver=resolver,
    )
    return replace(
        runtime,
        model_provider_option_resolvers=tuple(
            replacement if item is selected else item
            for item in runtime.model_provider_option_resolvers
        ),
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
