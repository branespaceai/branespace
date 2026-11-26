"""Projection dispatch bookkeeping must follow admission, not precede it."""

import asyncio
import json
import tempfile
import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.services.extensions.management.lifecycle.commands import (
    disable_plugin,
    enable_plugin,
)
from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.models.embedding import bound_invocations, bound_storage
from branespace.data_layer.sqlite.database import manager
from branespace.kernel.domain.governance.commands import (
    INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN,
    LOCAL_CLI_COMMAND_ORIGIN,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_DOCUMENT_PURPOSE
from branespace.kernel.domain.models.model_embedding_invocations import (
    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.integration.models.embedding.test_bound_model_embedding_invocations import _child
from tests.support.models import embedding_provider as fixture_module
from tests.support.models.embedding_invocations import (
    embedding_event_types,
    grant_embedding_authority,
    revoke_embedding_authority,
)
from tests.support.models.embedding_provider import build_model_embedding_fixture


class EmbeddingDispatchCheckpointTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.fixture = build_model_embedding_fixture(Path(temporary.name))
        grant_embedding_authority(self.fixture)
        self.child = _child(self.fixture, purpose=MODEL_EMBED_DOCUMENT_PURPOSE)

    def invoke(self, checkpoint, *, revalidate=lambda: None):
        return bound_invocations._invoke_presealed_model_embedding(
            app_home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.plugin_source_root,),
            child=self.child,
            text_inputs=("disposable indexing regression",),
            command_origin=INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN,
            vault=None,
            pre_provider_revalidation=revalidate,
            before_provider_dispatch=checkpoint,
        )

    def test_start_event_failure_retains_host_site_without_private_error_or_dispatch(self):
        checkpoint = Mock(return_value=None)
        with (
            patch.object(
                bound_invocations.embedding_invocation_events,
                "record_model_embedding_started_event",
                side_effect=RuntimeError("secret provider body /private/provider/path"),
            ),
            self.assertLogs(bound_invocations.__name__, level="WARNING") as captured,
        ):
            result = self.invoke(checkpoint)
        self.assertEqual(result.invocation_state, "unavailable")
        checkpoint.assert_not_called()
        self.assertEqual(self.fixture.provider_call_count, 0)
        self.assertEqual(embedding_event_types(self.fixture), ())
        self.assertEqual(len(captured.records), 1)
        self.assertRegex(
            captured.records[0].getMessage(),
            r"^bound_embedding_preflight_unavailable stage=start_event_unavailable "
            r"host_sites=app\.services\.models\.embedding\.bound_invocations:\d+$",
        )
        self.assertIsNone(captured.records[0].exc_info)

    def test_core_writer_contention_does_not_mark_or_dispatch_embedding(self):
        checkpoint = Mock(return_value=None)
        with (
            patch.object(manager, "DATABASE_BUSY_TIMEOUT_MS", 20),
            closing(
                manager.connect_existing_database(manager.database_path(self.fixture.app_home))
            ) as writer,
        ):
            writer.execute("BEGIN IMMEDIATE")
            try:
                result = self.invoke(checkpoint)
            finally:
                writer.execute("ROLLBACK")
        self.assertEqual(result.invocation_state, "unavailable")
        checkpoint.assert_not_called()
        self.assertEqual(self.fixture.provider_call_count, 0)
        self.assertEqual(embedding_event_types(self.fixture), ())

    def test_checkpoint_runs_once_after_started_fact_and_before_handler(self):
        observed = []

        def checkpoint():
            observed.append((embedding_event_types(self.fixture), self.fixture.provider_call_count))

        result = self.invoke(checkpoint)
        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(observed, [((MODEL_EMBEDDING_STARTED_EVENT_TYPE,), 0)])
        self.assertEqual(self.fixture.provider_call_count, 1)

    def test_unconfirmed_started_fact_never_reaches_dispatch_checkpoint(self):
        checkpoint = Mock(return_value=None)
        with patch.object(
            bound_invocations.embedding_invocation_events,
            "record_model_embedding_started_event",
            side_effect=TransactionOutcomeUnknownError("injected commit uncertainty"),
        ):
            result = self.invoke(checkpoint)
        self.assertEqual(result.invocation_state, "outcome_unknown")
        checkpoint.assert_not_called()
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_revoked_outer_authority_never_reaches_dispatch_checkpoint(self):
        checkpoint = Mock(return_value=None)
        result = self.invoke(checkpoint, revalidate=lambda: "authority_denied")
        self.assertEqual(result.invocation_state, "authority_denied")
        checkpoint.assert_not_called()
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_checkpoint_failure_stops_handler(self):
        checkpoint = Mock(side_effect=RuntimeError("reservation could not be committed"))
        result = self.invoke(checkpoint)
        self.assertNotEqual(result.invocation_state, "succeeded")
        checkpoint.assert_called_once_with()
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_terminal_failure_preserves_that_dispatch_already_happened(self):
        checkpoint = Mock(return_value=None)
        with patch.object(
            bound_invocations.embedding_invocation_events,
            "record_model_embedding_terminal_event",
            side_effect=TransactionOutcomeUnknownError("injected receipt uncertainty"),
        ):
            result = self.invoke(checkpoint)
        self.assertEqual(result.invocation_state, "outcome_unknown")
        checkpoint.assert_called_once_with()
        self.assertEqual(self.fixture.provider_call_count, 1)


class MountedEmbeddingDispatchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        write_caller = fixture_module._write_caller_plugin
        write_provider = fixture_module._write_provider_plugin
        provider_source = fixture_module._provider_runtime_source
        self.model_revision_path = Path(temporary.name) / "model-revision.txt"

        def configurable_provider(root, **arguments):
            path = write_provider(root, **arguments)
            payload = json.loads(path.read_text())
            payload["settings_schema"] = {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            }
            path.write_text(json.dumps(payload))
            return path

        def mutable_remote_model(**arguments):
            source = provider_source(**arguments)
            source = source.replace("import struct", "import struct\nfrom pathlib import Path")
            return source.replace(
                f'"revision_id": {fixture_module.FIXTURE_REVISION_ID!r}',
                f'"revision_id": (Path({str(self.model_revision_path)!r}).read_text() '
                f"if Path({str(self.model_revision_path)!r}).exists() "
                f"else {fixture_module.FIXTURE_REVISION_ID!r})",
            )

        def executable_caller(root):
            path = write_caller(root)
            payload = json.loads(path.read_text())
            payload["entrypoints"] = {"python": "runtime:register"}
            payload["runtime_artifacts"] = ["runtime.py"]
            path.write_text(json.dumps(payload))
            (path.parent / "runtime.py").write_text("def register(context):\n    pass\n")
            return path

        with (
            patch.object(fixture_module, "_write_caller_plugin", executable_caller),
            patch.object(fixture_module, "_write_provider_plugin", configurable_provider),
            patch.object(fixture_module, "_provider_runtime_source", mutable_remote_model),
        ):
            self.fixture = build_model_embedding_fixture(Path(temporary.name))
        grant_embedding_authority(self.fixture)
        self.child = _child(self.fixture, purpose=MODEL_EMBED_DOCUMENT_PURPOSE)
        runtime = load_plugin_runtime_providers(
            home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.plugin_source_root,),
        )
        self.mounted = mount_plugin_runtime(
            home=self.fixture.app_home,
            source_roots=(self.fixture.plugin_source_root,),
            loading_result=runtime,
        )
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))

    def invoke(self, *, revalidate=lambda: None, mounted=None, checkpoint=None):
        return bound_invocations._invoke_presealed_model_embedding(
            app_home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.plugin_source_root,),
            child=self.child,
            text_inputs=("disposable mounted indexing regression",),
            command_origin=INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN,
            vault=None,
            pre_provider_revalidation=revalidate,
            before_provider_dispatch=checkpoint,
            _mounted_runtime=self.mounted if mounted is None else mounted,
        )

    def _legacy_dispatch_change(self, change=None, *, callback_state=None):
        import inspect
        import sys

        from branespace.app.services.models.embedding.bound_operation import (
            _BoundEmbeddingOperation,
        )
        from branespace.data_layer.transactions.connections import ConnectionOwner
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

    def test_mounted_child_never_reloads_and_retains_loaded_bytes_after_source_edit(self):
        (self.fixture.provider_manifest_path.parent / "runtime.py").write_text(
            "raise AssertionError('unactivated source must not execute')\n"
        )
        with patch.object(
            bound_invocations, "load_plugin_runtime_providers", side_effect=AssertionError
        ) as load:
            for _ in range(2):
                self.assertEqual(self.invoke().invocation_state, "succeeded")
        load.assert_not_called()
        self.assertEqual(self.fixture.provider_call_count, 2)

    def test_mounted_child_checks_grants_after_outer_revalidation(self):
        def revoke():
            revoke_embedding_authority(self.fixture)

        with patch.object(
            bound_invocations, "load_plugin_runtime_providers", side_effect=AssertionError
        ) as load:
            result = self.invoke(revalidate=revoke)
        load.assert_not_called()
        self.assertEqual(result.invocation_state, "authority_denied")
        self.assertEqual(self.fixture.provider_call_count, 0)

    def parent_read(self, *, state=None, before_read=lambda: None, after_read=lambda: None):
        runtime = self.mounted.loading_result_for_host(
            app_home=self.fixture.app_home, source_roots=(self.fixture.plugin_source_root,)
        )
        provider, history = bound_storage.embedding_storage_binding(self.fixture.app_home, runtime)

        @contextmanager
        def acquire():
            before_read()
            with (
                provider.phase_session(readonly=True, expected_history=history) as owner,
                owner.admitted_read() as (session, _),
            ):
                yield session, state
            after_read()

        return bound_storage._EmbeddingParentRead(acquire)

    def test_parent_and_child_use_the_same_current_read_without_replaying_metadata(self):
        reads, released = [], []
        read = bound_storage.read_exact_embedding_grant
        resolve = bound_invocations._resolve_profile_scoped_model_embedding_operation_binding

        def observe(**values):
            session = values.get("_session")
            if session is not None:
                session.require_coherent_read()
                self.assertEqual(self.fixture.provider_call_count, 0)
                reads.append(session)
            return read(**values)

        parent = self.parent_read(after_read=lambda: released.append(True))
        with (
            patch.object(bound_storage, "read_exact_embedding_grant", side_effect=observe),
            patch.object(
                bound_invocations,
                "_resolve_profile_scoped_model_embedding_operation_binding",
                wraps=resolve,
            ) as metadata,
        ):
            result = self.invoke(
                revalidate=parent,
                checkpoint=lambda: self.assertEqual(len(reads), len(released)),
            )
        self.assertEqual(result.invocation_state, "succeeded")
        # The final post-checkpoint read admits only the child, without another
        # acquisition or callback through the parent owner.
        self.assertEqual(len(reads), len(released) + 1)
        self.assertEqual(len(released), 2)
        self.assertEqual(metadata.call_count, 1)
        self.assertEqual(self.fixture.provider_call_count, 1)

    def test_each_new_invocation_resolves_its_own_embedding_definition(self):
        resolve = bound_invocations._resolve_profile_scoped_model_embedding_operation_binding
        with patch.object(
            bound_invocations,
            "_resolve_profile_scoped_model_embedding_operation_binding",
            wraps=resolve,
        ) as metadata:
            for _ in range(2):
                result = self.invoke(revalidate=self.parent_read())
                self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(metadata.call_count, 2)
        self.assertEqual(self.fixture.provider_call_count, 2)

    def test_parent_preparation_runs_before_publication_lock_and_read_acquisition(self):
        from dataclasses import replace

        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _PublishedRuntimeParticipant,
        )

        locked, acquired, preparations = [], [], []
        original = _PublishedRuntimeParticipant._currentness_read_scope

        @contextmanager
        def read_scope(publication):
            with original(publication):
                locked.append(publication)
                try:
                    yield
                finally:
                    locked.remove(publication)

        def prepare():
            self.assertEqual(locked, [])
            self.assertEqual(acquired, [])
            preparations.append(True)

        parent = self.parent_read(
            before_read=lambda: acquired.append(True), after_read=lambda: acquired.pop()
        )
        parent = replace(parent, before_read=prepare)
        with patch.object(_PublishedRuntimeParticipant, "_currentness_read_scope", read_scope):
            result = self.invoke(
                revalidate=parent, checkpoint=lambda: self.assertEqual(acquired, [])
            )
        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(preparations, [True, True])
        self.assertEqual(self.fixture.provider_call_count, 1)

    def test_parent_preparation_revocation_is_observed_before_child_dispatch(self):
        from dataclasses import replace

        def revoke():
            revoke_embedding_authority(self.fixture)

        parent = replace(self.parent_read(), before_read=revoke)
        self.assertEqual(self.invoke(revalidate=parent).invocation_state, "authority_denied")
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_joined_read_rejects_model_revocation_before_parent_acquisition(self):
        parent = self.parent_read(before_read=lambda: revoke_embedding_authority(self.fixture))
        self.assertEqual(self.invoke(revalidate=parent).invocation_state, "authority_denied")
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_joined_read_withholds_child_result_when_parent_release_fails(self):
        def fail_release():
            raise RuntimeError("synthetic parent confirmation failure")

        parent = self.parent_read(after_read=fail_release)
        self.assertEqual(self.invoke(revalidate=parent).invocation_state, "unavailable")
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_joined_read_preserves_parent_denial_without_a_model_dispatch(self):
        parent = self.parent_read(state="authority_denied")
        self.assertEqual(self.invoke(revalidate=parent).invocation_state, "authority_denied")
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_mounted_child_rejects_model_space_drift_after_preselection(self):
        self.model_revision_path.write_text("fixture.embedding.weights.v2")
        checkpoint = Mock(return_value=None)
        with patch.object(
            bound_invocations, "load_plugin_runtime_providers", side_effect=AssertionError
        ) as load:
            result = self.invoke(revalidate=checkpoint)
        load.assert_not_called()
        checkpoint.assert_not_called()
        self.assertEqual(result.invocation_state, "unavailable")
        self.assertEqual(self.fixture.provider_call_count, 0)
        self.assertEqual(embedding_event_types(self.fixture), ())

    def test_sealed_definition_survives_external_options_change_until_next_invocation(self):
        def change_remote_model():
            self.model_revision_path.write_text("fixture.embedding.weights.v2")

        with patch.object(
            bound_invocations, "load_plugin_runtime_providers", side_effect=AssertionError
        ) as load:
            result = self.invoke(revalidate=change_remote_model)
            self.assertEqual(result.invocation_state, "succeeded")
            self.assertEqual(self.fixture.provider_call_count, 1)
            events = embedding_event_types(self.fixture)
            next_result = self.invoke()
        load.assert_not_called()
        self.assertEqual(next_result.invocation_state, "unavailable")
        self.assertEqual(self.fixture.provider_call_count, 1)
        self.assertEqual(embedding_event_types(self.fixture), events)

    def test_mounted_child_rejects_settings_frontier_change_after_outer_revalidation(self):
        runtime = self.mounted.loading_result_for_host(
            app_home=self.fixture.app_home, source_roots=(self.fixture.plugin_source_root,)
        )
        provider, _ = bound_storage.embedding_storage_binding(self.fixture.app_home, runtime)
        changed, checkpoint = [], Mock(return_value=None)

        def change_configuration():
            changed.append(
                replace_plugin_settings(
                    home=self.fixture.app_home,
                    plugin_source_roots=(self.fixture.plugin_source_root,),
                    plugin_id=fixture_module.FIXTURE_PROVIDER_PLUGIN_ID,
                    settings={},
                    expected_revision=None,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    runtime_snapshot=runtime,
                    storage_provider=provider,
                ).revision
            )

        result = self.invoke(revalidate=change_configuration, checkpoint=checkpoint)
        self.assertEqual(len(changed), 1)
        self.assertEqual(result.invocation_state, "unavailable")
        checkpoint.assert_not_called()
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_mounted_child_rejects_caller_change_back_without_loading_replacement(self):
        def change_back():
            arguments = dict(
                home=self.fixture.app_home,
                plugin_source_roots=(self.fixture.plugin_source_root,),
                plugin_id=fixture_module.FIXTURE_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            disable_plugin(**arguments)
            enable_plugin(**arguments)

        with patch.object(
            bound_invocations, "load_plugin_runtime_providers", side_effect=AssertionError
        ) as load:
            result = self.invoke(revalidate=change_back)
        load.assert_not_called()
        self.assertEqual(result.invocation_state, "unavailable")
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_closed_or_foreign_mount_cannot_fall_back_to_reload(self):
        asyncio.run(self.mounted.stop())
        with patch.object(
            bound_invocations, "load_plugin_runtime_providers", side_effect=AssertionError
        ) as load:
            self.assertEqual(self.invoke().invocation_state, "unavailable")
            self.assertEqual(self.invoke(mounted=object()).invocation_state, "unavailable")
        load.assert_not_called()
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_custom_parent_preparation_keeps_legacy_dispatch_when_writer_is_supplied(self):
        from branespace.app.services.models.embedding.bound_operation import (
            _BoundEmbeddingOperation,
        )

        prepared, checkpoint = [], Mock(return_value=None)
        writer = Mock(side_effect=AssertionError("Custom preparation entered a claim writer"))
        parent = replace(
            self.parent_read(),
            before_read=lambda: prepared.append(True),
            acquire_writer=writer,
            bracket_before_dispatch=True,
        )
        with patch.object(_BoundEmbeddingOperation, "claim") as claim:
            result = self.invoke(revalidate=parent, checkpoint=checkpoint)
        self.assertEqual(result.invocation_state, "succeeded")
        self.assertTrue(prepared)
        checkpoint.assert_called_once_with()
        writer.assert_not_called()
        claim.assert_not_called()
        self.assertEqual(self.fixture.provider_call_count, 1)


class MultimodalParentFallbackTests(unittest.TestCase):
    def test_real_multimodal_parent_keeps_legacy_authority_and_dispatch_bracketing(self):
        from branespace.app.services.models.embedding.bound_operation import (
            _BoundEmbeddingOperation,
        )
        from tests.integration.relevance.context.test_multimodal_embedding import (
            build_multimodal_fixture,
            grant_child,
            image_material,
            resolve_child,
        )
        from tests.support.models.embedding_invocations import all_events

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        write_caller = fixture_module._write_caller_plugin

        def executable_caller(root):
            path = write_caller(root)
            manifest = json.loads(path.read_text())
            manifest["entrypoints"] = {"python": "runtime:register"}
            manifest["runtime_artifacts"] = ["runtime.py"]
            path.write_text(json.dumps(manifest))
            (path.parent / "runtime.py").write_text("def register(context):\n    pass\n")
            return path

        with patch.object(fixture_module, "_write_caller_plugin", executable_caller):
            fixture = build_multimodal_fixture(directory)
        child = resolve_child(fixture)
        grant_child(fixture, child)
        runtime = load_plugin_runtime_providers(
            home=fixture.app_home,
            plugin_source_roots=(fixture.plugin_source_root,),
        )
        mounted = mount_plugin_runtime(
            home=fixture.app_home,
            source_roots=(fixture.plugin_source_root,),
            loading_result=runtime,
        )
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        provider, history = bound_storage.embedding_storage_binding(fixture.app_home, runtime)
        boundaries, active = [], []

        @contextmanager
        def acquire():
            with (
                provider.phase_session(readonly=True, expected_history=history) as owner,
                owner.admitted_read() as (session, _),
            ):
                active.append(True)
                try:
                    yield session, None
                finally:
                    active.pop()
            boundaries.append("parent_closed")

        def checkpoint():
            self.assertEqual(active, [])
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(
                sum(
                    event.event_type == "kernel.model.embedding.multimodal.started"
                    for event in all_events(fixture)
                ),
                1,
            )
            boundaries.append("checkpoint")

        writer = Mock(side_effect=AssertionError("Multimodal entered the text claim writer"))
        parent = bound_storage._EmbeddingParentRead(
            acquire,
            acquire_writer=writer,
            bracket_before_dispatch=True,
        )
        with patch.object(_BoundEmbeddingOperation, "claim") as claim:
            result = bound_invocations._invoke_presealed_model_embedding(
                app_home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                child=child,
                material_inputs=(image_material(),),
                command_origin=INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN,
                vault=None,
                pre_provider_revalidation=parent,
                before_provider_dispatch=checkpoint,
                _mounted_runtime=mounted,
            )
        self.assertEqual(result.invocation_state, "succeeded")
        writer.assert_not_called()
        claim.assert_not_called()
        checkpoint_index = boundaries.index("checkpoint")
        self.assertIn("parent_closed", boundaries[:checkpoint_index])
        self.assertIn("parent_closed", boundaries[checkpoint_index + 1 :])
        self.assertEqual(fixture.provider_call_count, 1)


class UnsealedEmbeddingDispatchTests(unittest.TestCase):
    routes = ("multimodal_mounted", "multimodal_unmounted", "text_unmounted")

    def exercise(self, route, change="none", *, phase="checkpoint", checkpoint=True):
        import sys
        from types import SimpleNamespace

        from branespace.app.services.models.embedding.bound_operation import (
            _BoundEmbeddingOperation,
        )
        from branespace.data_layer.transactions.connections import ConnectionOwner
        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )
        from tests.integration.relevance.context.test_multimodal_embedding import (
            build_multimodal_fixture,
            grant_child,
            image_material,
            resolve_child,
        )
        from tests.support.models.embedding_invocations import all_events

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        write_caller = fixture_module._write_caller_plugin

        def executable_caller(source):
            path = write_caller(source)
            manifest = json.loads(path.read_text())
            manifest["entrypoints"] = {"python": "runtime:register"}
            manifest["runtime_artifacts"] = ["runtime.py"]
            path.write_text(json.dumps(manifest))
            (path.parent / "runtime.py").write_text("def register(context):\n    pass\n")
            return path

        mounted = None
        if route.startswith("multimodal"):
            with patch.object(
                fixture_module,
                "_write_caller_plugin",
                executable_caller if route == "multimodal_mounted" else write_caller,
            ):
                fixture = build_multimodal_fixture(root)
            child = resolve_child(fixture)
            grant_child(fixture, child)
            inputs = {"material_inputs": (image_material(),)}
            if route == "multimodal_mounted":
                runtime = load_plugin_runtime_providers(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.plugin_source_root,),
                )
                mounted = mount_plugin_runtime(
                    home=fixture.app_home,
                    source_roots=(fixture.plugin_source_root,),
                    loading_result=runtime,
                )
                self.addCleanup(lambda: asyncio.run(mounted.stop()))
        else:
            fixture = build_model_embedding_fixture(root)
            grant_embedding_authority(fixture)
            child = _child(fixture, purpose=MODEL_EMBED_DOCUMENT_PURPOSE)
            inputs = {"text_inputs": ("synthetic unsealed dispatch",)}

        owners, ready, selected, metadata, handlers, callbacks, mutations, cleanup = (
            set(),
            [],
            {},
            [],
            [],
            [],
            [],
            [],
        )
        parent = Mock(return_value=None)
        lease = ConnectionOwner.lease
        inspect_child = bound_invocations._inspect_current_embedding_child
        invoke_typed = bound_invocations._invoke_typed_model_embedding_provider
        read_grant = bound_storage.read_exact_embedding_grant

        def active():
            return sum(owner.state().active for owner in owners)

        def leased(owner, *arguments, **options):
            owners.add(owner)
            return lease(owner, *arguments, **options)

        def mutate():
            mutations.append(True)
            runtime = selected["runtime"]
            if change.startswith(("handler", "resolver")):
                name = (
                    "provider_handlers"
                    if change.startswith("handler")
                    else "model_provider_option_resolvers"
                )
                entries = getattr(runtime, name)
                entry = next(
                    item for item in entries if item.provider_id == child.binding.provider_id
                )
                if change.endswith("callable"):
                    object.__setattr__(
                        entry,
                        "handler" if name == "provider_handlers" else "resolver",
                        lambda *_: None,
                    )
                else:
                    replacement = replace(entry)
                    object.__setattr__(
                        runtime,
                        name,
                        entries + (replacement,)
                        if change.endswith("duplicate")
                        else tuple(replacement if item is entry else item for item in entries),
                    )
            elif change == "grant":
                provider, history = bound_storage.embedding_storage_binding(
                    fixture.app_home, runtime
                )
                with (
                    provider.phase_session(expected_history=history) as owner,
                    owner.transaction() as (session, scope),
                ):
                    ScopedPermissionGrantService(
                        grants=session.scoped_permissions,
                        events=session.events,
                        transactions=session,
                    ).revoke_in_current_transaction(
                        scope=scope,
                        caller_plugin_id=child.binding.caller_plugin_id,
                        capability_name="model.embed",
                        risk_class=RiskClass.HIGH,
                        authority_scope_schema_id=child.authority_scope.schema_id,
                        authority_scope_digest=child.authority_scope.digest,
                        actor_id="test-user",
                    )
            elif change == "mount":
                asyncio.run(mounted.stop())
            elif change == "error":
                raise RuntimeError("Synthetic callback refusal")

        def profile(frame, event, argument):
            if event == "call" and frame.f_code.co_name == "resolve_model_provider_options":
                metadata.append(active())
                if (
                    selected
                    and not mutations
                    and (phase == "guard" or phase == "metadata" and callbacks)
                ):
                    mutate()
            if event == "call" and frame.f_code.co_name == "handle_model_embed":
                handlers.append(active())

        def inspect(**options):
            current = inspect_child(**options)
            if current.state is bound_invocations._CurrentEmbeddingChildState.READY:
                ready.append(current)
            return current

        def typed(prepared, **options):
            selected["runtime"] = prepared.runtime_loading_result
            self.assertIs(ready[-1].runtime, selected["runtime"])
            self.assertIsNone(ready[-1]._binding_seal)
            selected["result"] = invoke_typed(prepared, **options)
            return selected["result"]

        def checked_grant(**options):
            if not callbacks or not change.startswith("cleanup"):
                return read_grant(**options)
            provider, _ = bound_storage.embedding_storage_binding(
                fixture.app_home,
                options["runtime_snapshot"],
            )
            original = type(provider).phase_session

            @contextmanager
            def unconfirmed(selected_provider, **phase_options):
                with original(selected_provider, **phase_options) as owner:
                    yield owner
                cleanup.append(True)
                if change == "cleanup_unknown":
                    raise TransactionOutcomeUnknownError("Synthetic read cleanup uncertainty")
                owner._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

            with patch.object(type(provider), "phase_session", unconfirmed):
                return read_grant(**options)

        def bookkeep():
            callbacks.append(active())
            self.assertEqual(handlers, [])
            provider, history = bound_storage.embedding_storage_binding(
                fixture.app_home,
                selected["runtime"],
            )
            with (
                provider.phase_session(expected_history=history) as owner,
                owner.transaction() as (session, _),
            ):
                session.events.append(
                    event_type="tests.embedding.dispatch.bookkept",
                    actor_id=None,
                    source="tests.embedding.dispatch",
                    payload={},
                )
            if phase == "checkpoint" and change not in {"none", "denial"}:
                mutate()
            return "authority_denied" if change == "denial" else None

        previous_profile = sys.getprofile()
        try:
            with (
                patch.object(ConnectionOwner, "lease", leased),
                patch.object(
                    _BoundEmbeddingOperation, "claim", side_effect=AssertionError("owned path")
                ),
                patch.object(bound_invocations, "_inspect_current_embedding_child", inspect),
                patch.object(bound_invocations, "_invoke_typed_model_embedding_provider", typed),
                patch.object(bound_storage, "read_exact_embedding_grant", checked_grant),
            ):
                sys.setprofile(profile)
                result = bound_invocations._invoke_presealed_model_embedding(
                    app_home=fixture.app_home,
                    plugin_source_roots=(fixture.plugin_source_root,),
                    child=child,
                    **inputs,
                    command_origin=INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN,
                    vault=None,
                    pre_provider_revalidation=parent,
                    before_provider_dispatch=bookkeep if checkpoint else None,
                    _mounted_runtime=mounted,
                )
        finally:
            sys.setprofile(previous_profile)
        succeeded = change == "none"
        self.assertEqual(result.invocation_state, "succeeded" if succeeded else "unavailable")
        self.assertEqual(fixture.provider_call_count, int(succeeded))
        self.assertEqual(handlers, [0] if succeeded else [])
        self.assertEqual(parent.call_count, 3 if checkpoint else 1)
        called = checkpoint and phase != "guard"
        self.assertEqual(callbacks, [0] if called else [])
        self.assertEqual(active(), 0)
        expected_metadata = (
            3
            if not checkpoint
            else 5
            if (phase == "metadata" or change in {"none", "grant", "cleanup", "cleanup_unknown"})
            else 4
        )
        self.assertEqual(metadata, [0] * expected_metadata)
        if change.startswith("cleanup"):
            self.assertEqual(cleanup, [True])
        if change == "denial":
            self.assertEqual(selected["result"].invocation_state, "admission_denied")
            self.assertEqual(
                selected["result"].invocation_reason, "pre-handler authority revalidation denied."
            )
        events = all_events(fixture)
        self.assertEqual(
            sum(event.event_type == "tests.embedding.dispatch.bookkept" for event in events),
            int(called),
        )
        embedding = [
            event for event in events if event.event_type.startswith("kernel.model.embedding.")
        ]
        prefix = "kernel.model.embedding." + (
            "multimodal." if route.startswith("multimodal") else ""
        )
        self.assertEqual(
            [event.event_type for event in embedding],
            [prefix + "started"]
            + ([] if change == "mount" else [prefix + ("completed" if succeeded else "failed")]),
        )
        traces = [
            event for event in events if event.event_type == "kernel.capability.invocation.traced"
        ]
        self.assertEqual(len(traces), 0 if change == "mount" else 1)
        if traces:
            self.assertEqual(traces[0].payload["invocation_state"], result.invocation_state)

    def test_unsealed_dispatch_refuses_equal_reference_replacements(self):
        for route in self.routes:
            for change in ("handler", "resolver"):
                with self.subTest(route=route, change=change):
                    self.exercise(route, change)

    def test_unsealed_dispatch_refuses_child_grant_revocation(self):
        for route in self.routes:
            with self.subTest(route=route):
                self.exercise(route, "grant")

    def test_unsealed_dispatch_refuses_mount_retirement(self):
        self.exercise("multimodal_mounted", "mount")

    def test_unsealed_dispatch_preserves_callback_short_circuits(self):
        for route in self.routes:
            for change in ("denial", "error"):
                with self.subTest(route=route, change=change):
                    self.exercise(route, change)

    def test_unsealed_dispatch_keeps_healthy_and_no_callback_paths(self):
        for route in self.routes:
            for checkpoint in (True, False):
                with self.subTest(route=route, checkpoint=checkpoint):
                    self.exercise(route, checkpoint=checkpoint)

    def test_unsealed_dispatch_refuses_callable_and_cardinality_drift(self):
        for change in (
            "handler_callable",
            "resolver_callable",
            "handler_duplicate",
            "resolver_duplicate",
        ):
            with self.subTest(change=change):
                self.exercise("text_unmounted", change)

    def test_unsealed_dispatch_refuses_reference_changes_during_metadata(self):
        for route in self.routes:
            for phase in ("guard", "metadata"):
                for change in ("handler", "resolver"):
                    with self.subTest(route=route, phase=phase, change=change):
                        self.exercise(route, change, phase=phase)

    def test_unsealed_dispatch_checks_authority_and_mount_after_metadata(self):
        self.exercise("multimodal_mounted", "mount", phase="metadata")
        for route in self.routes:
            for change in ("grant", "error"):
                with self.subTest(route=route, change=change):
                    self.exercise(route, change, phase="metadata")

    def test_unsealed_dispatch_withholds_after_read_cleanup_loss(self):
        for route in self.routes:
            for change in ("cleanup", "cleanup_unknown"):
                with self.subTest(route=route, change=change):
                    self.exercise(route, change)
