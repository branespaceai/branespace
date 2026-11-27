"""Mounted legacy embedding provider callbacks, revocation and lease lifetime."""

import asyncio
from dataclasses import replace
from unittest.mock import Mock, patch

from branespace.app.services.models.embedding import bound_invocations
from branespace.kernel.domain.models.model_embedding_invocations import (
    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
)
from tests.support.models.embedding_invocations import (
    embedding_event_types,
    revoke_embedding_authority,
)


class LegacyDispatchCallbackContract:
    def _legacy_dispatch_change(self, change=None, *, callback_state=None):
        import inspect
        import sys

        from branespace.app.services.models.embedding.bound_operation import (
            _BoundEmbeddingOperation,
        )
        from branespace.data_layer.common.transactions.connections import ConnectionOwner
        from tests.support.models.embedding_invocations import all_events

        runtime = self.mounted.loading_result
        handlers, resolvers = runtime.provider_handlers, runtime.model_provider_option_resolvers
        handler = next(value for value in handlers if value.capability_name == "model.embed")
        resolver = next(value for value in resolvers if value.provider_id == handler.provider_id)
        lease = ConnectionOwner.lease
        metadata_code = inspect.unwrap(resolver.resolver).__code__
        handler_code = inspect.unwrap(handler.handler).__code__
        metadata_calls, handler_calls, checkpoints, inspections, results, owners = (
            [],
            [],
            [],
            [],
            [],
            set(),
        )
        inspect_child = bound_invocations._inspect_current_embedding_child
        invoke_typed = bound_invocations._invoke_typed_model_embedding_provider
        parent = Mock(return_value=None)

        def owned(owner, *arguments, **options):
            owners.add(owner)
            return lease(owner, *arguments, **options)

        def active_leases():
            return sum(owner.state().active for owner in owners)

        def observed(frame, event, argument):
            if event == "call" and frame.f_code is metadata_code:
                metadata_calls.append(active_leases())
            if event == "call" and frame.f_code is handler_code:
                handler_calls.append(active_leases())

        def inspect_current(**options):
            inspections.append(bool(checkpoints))
            return inspect_child(**options)

        def typed(*arguments, **options):
            result = invoke_typed(*arguments, **options)
            results.append(result)
            return result

        def checkpoint():
            self.assertEqual(active_leases(), 0)
            self.assertEqual(
                embedding_event_types(self.fixture), (MODEL_EMBEDDING_STARTED_EVENT_TYPE,)
            )
            self.assertEqual(handler_calls, [])
            checkpoints.append(True)
            if change in {"handler", "resolver"}:
                name, references, selected = (
                    ("provider_handlers", handlers, handler)
                    if change == "handler"
                    else ("model_provider_option_resolvers", resolvers, resolver)
                )
                replacement = replace(selected)
                object.__setattr__(
                    runtime,
                    name,
                    tuple(replacement if value is selected else value for value in references),
                )
            elif change == "grant":
                revoke_embedding_authority(self.fixture)
            elif change == "mount":
                asyncio.run(self.mounted.stop())
            return callback_state

        profile = sys.getprofile()
        try:
            sys.setprofile(observed)
            with (
                patch.object(ConnectionOwner, "lease", owned),
                patch.object(
                    _BoundEmbeddingOperation, "claim", side_effect=AssertionError("owned path")
                ),
                patch.object(
                    bound_invocations, "_inspect_current_embedding_child", inspect_current
                ),
                patch.object(bound_invocations, "_invoke_typed_model_embedding_provider", typed),
            ):
                result = self.invoke(revalidate=parent, checkpoint=checkpoint)
        finally:
            sys.setprofile(profile)
            object.__setattr__(runtime, "provider_handlers", handlers)
            object.__setattr__(runtime, "model_provider_option_resolvers", resolvers)
        succeeded = change is None and callback_state is None
        self.assertEqual(result.invocation_state, "succeeded" if succeeded else "unavailable")
        self.assertEqual(parent.call_count, 3)
        self.assertEqual(checkpoints, [True])
        self.assertEqual(metadata_calls, [0])
        self.assertEqual(handler_calls, [0] if succeeded else [])
        self.assertEqual(self.fixture.provider_call_count, int(succeeded))
        self.assertEqual(active_leases(), 0)
        self.assertEqual(len(results), 1)
        if callback_state is not None:
            self.assertEqual(inspections.count(True), 0)
            self.assertEqual(results[0].invocation_state, "admission_denied")
            self.assertEqual(
                results[0].invocation_reason, "pre-handler authority revalidation denied."
            )
        terminal = (
            ()
            if change == "mount"
            else (
                "kernel.model.embedding.completed"
                if succeeded
                else "kernel.model.embedding.failed",
            )
        )
        self.assertEqual(
            embedding_event_types(self.fixture), (MODEL_EMBEDDING_STARTED_EVENT_TYPE, *terminal)
        )
        traces = tuple(
            event
            for event in all_events(self.fixture)
            if event.event_type == "kernel.capability.invocation.traced"
        )
        # Retiring the mount already withholds terminal/trace publication on the
        # original path; it must now also withhold the model handler itself.
        self.assertEqual(len(traces), 0 if change == "mount" else 1)
        if traces:
            self.assertEqual(traces[0].payload["invocation_state"], result.invocation_state)

    def test_legacy_dispatch_handler_reference_change_blocks_handler(self):
        self._legacy_dispatch_change("handler")

    def test_legacy_dispatch_resolver_reference_change_blocks_handler(self):
        self._legacy_dispatch_change("resolver")

    def test_legacy_dispatch_child_grant_revocation_blocks_handler(self):
        self._legacy_dispatch_change("grant")

    def test_legacy_dispatch_mount_retirement_blocks_handler(self):
        self._legacy_dispatch_change("mount")

    def test_legacy_dispatch_preserves_callback_denial(self):
        self._legacy_dispatch_change(callback_state="authority_denied")

    def test_legacy_dispatch_does_not_replay_parent_or_metadata_callbacks(self):
        self._legacy_dispatch_change()
