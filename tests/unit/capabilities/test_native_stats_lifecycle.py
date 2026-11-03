"""Optional statistics borrow injected storage or close their exact temporary owner."""

import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.storage import selection
from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.app.services.governance.capabilities.invocations import native_stats
from branespace.app.services.governance.capabilities.invocations.membrane import (
    _invoke_provider_handler_membrane,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _prepare_untyped_capability_provider_invocation,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.substrate.native_stats import INPUT_TOKENS


class NativeStatisticsLifetimeTests(unittest.TestCase):
    def setUp(self):
        self.home = Path("/synthetic/statistics")
        self.request = CapabilityInvocationRequestEnvelope(
            str(uuid4()),
            "model.infer",
            "local.cli",
            "caller.plugin",
            "model.infer",
            None,
            "provider.first",
            "provider.plugin",
            "model.infer",
            "high",
            {},
        )
        self.preparation = SimpleNamespace(
            app_home=self.home,
            command_name="model.infer",
            command_origin="local.cli",
            command_allowed=True,
            command_reason="allowed",
            caller_plugin_id="caller.plugin",
            capability_name="model.infer",
            requested_provider_id=None,
        )

    def invoke(self, handler, *, accepts_context=True, **options):
        return _invoke_provider_handler_membrane(
            preparation=self.preparation,
            request_envelope=self.request,
            handler_ref=ProviderHandlerReference(
                "provider.first",
                "provider.plugin",
                "model.infer",
                handler,
                accepts_context,
            ),
            plugin_source_roots=(),
            vault=Mock(),
            **options,
        )

    def test_capture_closes_the_same_owner_after_the_pinned_repository_is_used(self):
        owner = Mock()
        provider = Mock(compose=Mock(return_value=owner))
        with (
            patch.object(selection, "resolve_home", return_value=self.home),
            patch.object(selection, "capture_settled_binding", return_value=Mock()),
            patch.object(selection, "_selected_provider", return_value=provider),
        ):
            with selection.capture_native_statistics_repository(self.home) as repository:
                self.assertIs(repository, owner.statistics)
                owner.close.assert_not_called()
            owner.close.assert_called_once_with()
        provider.compose.assert_called_once()

    def test_temporary_owner_closes_after_recording_and_never_reselects_after_effect(self):
        events = []
        repository = Mock(record=Mock(side_effect=lambda value: events.append("record")))

        @contextmanager
        def capture(home):
            self.assertEqual(home, self.home)
            events.append("capture")
            try:
                yield repository
            finally:
                events.append("close")

        def handler(request, context):
            events.append("effect")
            context.record_native_stats({INPUT_TOKENS: 3})
            return {"output": "completed"}

        with patch.object(native_stats, "capture_native_statistics_repository", capture):
            result = self.invoke(handler)
        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(events, ["capture", "effect", "record", "close"])
        repository.record.assert_called_once()

    def test_injected_repository_never_selects_or_closes_shared_storage(self):
        repository = Mock()
        with (
            patch.object(native_stats, "capture_native_statistics_repository") as capture,
            native_stats.invocation_native_stats(
                self.home, self.request, repository=repository
            ) as statistics,
        ):
            statistics.record({INPUT_TOKENS: 3})
        capture.assert_not_called()
        repository.record.assert_called_once()
        repository.close.assert_not_called()

    def test_unused_temporary_owner_closes_for_context_free_or_failed_setup(self):
        for accepts_context in (False, True):
            closed = Mock()

            @contextmanager
            def capture(home, closed=closed):
                try:
                    yield Mock()
                finally:
                    closed()

            with (
                self.subTest(accepts_context=accepts_context),
                patch.object(native_stats, "capture_native_statistics_repository", capture),
                patch(
                    "branespace.app.services.governance.capabilities.invocations.membrane."
                    "ProviderInvocationContext",
                    side_effect=ValueError("setup"),
                ),
            ):
                handler = (
                    (lambda request, context: {"output": "completed"})
                    if accepts_context
                    else (lambda request: {"output": "completed"})
                )
                result = self.invoke(handler, accepts_context=accepts_context)
            self.assertEqual(
                result.invocation_state, "provider_failed" if accepts_context else "succeeded"
            )
            closed.assert_called_once_with()

    def test_failed_optional_close_does_not_rewrite_success_or_expose_native_detail(self):
        @contextmanager
        def capture(home):
            yield Mock()
            raise RuntimeError("private-native-close-detail")

        with (
            patch.object(native_stats, "capture_native_statistics_repository", capture),
            self.assertLogs(native_stats.__name__, level="WARNING") as logged,
        ):
            result = self.invoke(lambda request: {"output": "completed"}, accepts_context=False)
        self.assertEqual(result.invocation_state, "succeeded")
        self.assertNotIn("private-native-close-detail", "".join(logged.output))
        self.assertIn("cleanup could not be confirmed", "".join(logged.output))

    def test_preparation_uses_statistics_only_from_the_matching_runtime_provider(self):
        provider, repository = Mock(), Mock()
        runtime = SimpleNamespace(
            _publication_metadata=SimpleNamespace(
                storage_provider=provider,
                native_stats_repository=repository,
            )
        )
        self.preparation.preflight = None
        self.preparation.preparation_state = "unavailable"
        self.preparation.request_envelope = None
        for supplied, expected in ((None, repository), (provider, repository), (Mock(), None)):
            with patch(
                "branespace.app.services.governance.capabilities.invocations.queries."
                "prepare_capability_invocation_envelope",
                return_value=self.preparation,
            ):
                prepared = _prepare_untyped_capability_provider_invocation(
                    home=self.home,
                    caller_plugin_id="caller.plugin",
                    capability_name="model.infer",
                    command_origin="local.cli",
                    payload={},
                    runtime_loading_result=runtime,
                    storage_provider=supplied,
                )
            self.assertIs(prepared._native_stats_repository, expected)
