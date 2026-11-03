"""Projection dispatch bookkeeping must follow admission, not precede it."""

import asyncio
import json
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.services.extensions.management.lifecycle.commands import (
    disable_plugin,
    enable_plugin,
)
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
        provider_source = fixture_module._provider_runtime_source
        self.model_revision_path = Path(temporary.name) / "model-revision.txt"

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
        self.assertEqual(len(reads), len(released))
        self.assertEqual(len(reads), 2)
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

    def test_mounted_child_rechecks_model_space_after_outer_revalidation(self):
        def change_remote_model():
            self.model_revision_path.write_text("fixture.embedding.weights.v2")

        with patch.object(
            bound_invocations, "load_plugin_runtime_providers", side_effect=AssertionError
        ) as load:
            result = self.invoke(revalidate=change_remote_model)
        load.assert_not_called()
        self.assertEqual(result.invocation_state, "unavailable")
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
