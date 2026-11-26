"""Published Profile embedding routes retain release facts and exact live custody."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import stat
import sys
import tempfile
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Event
from unittest.mock import patch

from branespace.app.runtime.plugins.artifact_filesystem import PluginRuntimeArtifactError
from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
)
from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _capture_published_runtime_participant,
    _require_mounted_runtime_current,
)
from branespace.app.services.extensions.runtime.mounted.publication_metadata import (
    RuntimePublicationMetadata,
)
from branespace.app.services.models.embedding import binding_evidence, bindings
from branespace.app.services.models.embedding.bound_invocations import _PresealedModelEmbeddingChild
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events import profile_preparation_changes as changes
from branespace.data_layer.sqlite.substrate.events import store as event_store
from branespace.data_layer.sqlite.transactions import resources
from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.data_layer.sqlite.transactions.write_queue import SQLiteWriterAdmissionTimeout
from branespace.kernel.domain.extensions.plugins import PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_DOCUMENT_PURPOSE,
    MODEL_EMBED_QUERY_PURPOSE,
    ModelEmbeddingVectorSpace,
)
from branespace.kernel.domain.models.model_embedding_authority import ModelEmbeddingAuthorityScope
from branespace.kernel.domain.models.model_embedding_invocations import (
    MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from tests.integration.models.embedding.test_bound_model_embedding_invocations import _invoke
from tests.integration.models.embedding.test_model_embedding_provider_artifact_compatibility import (
    _replace_provider_release,
)
from tests.support.models.embedding_invocations import (
    embedding_event_types,
    grant_embedding_authority,
)
from tests.support.models.embedding_provider import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_PROVIDER_ID,
    FIXTURE_PROVIDER_PLUGIN_ID,
)
from tests.support.models.embedding_routes import _build_profile_embedding_fixture, _runtime


class PublishedEmbeddingRouteTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="embedding-published-test-")
        self.addCleanup(temporary.cleanup)
        for target in ("socket.getaddrinfo", "socket.socket.connect", "socket.socket.bind"):
            self.enterContext(patch(target, side_effect=AssertionError("network prohibited")))
        self.fixture = _build_profile_embedding_fixture(Path(temporary.name))
        self.roots = (self.fixture.plugin_source_root,)
        self.use_runtime(_runtime(self.fixture))
        self.assertIs(type(self.runtime._publication_metadata), RuntimePublicationMetadata)

    def use_runtime(self, runtime):
        self.runtime = runtime
        self.mounted = mount_plugin_runtime(
            home=self.fixture.app_home,
            loading_result=runtime,
            source_roots=self.roots,
        )
        mounted = self.mounted

        def stop():
            if mounted is getattr(self, "failed_cleanup_mount", None):
                with self.assertRaises(CoreStorageUnavailable):
                    asyncio.run(mounted.stop())
                self.assertEqual(self.failed_cleanup_owner.state().owned, 0)
            else:
                asyncio.run(mounted.stop())

        self.addCleanup(stop)

    def host_current(self):
        self.assertIs(
            self.mounted.loading_result_for_host(
                app_home=self.fixture.app_home, source_roots=self.roots
            ),
            self.runtime,
        )

    def resolve(self):
        return bindings._resolve_profile_scoped_model_embedding_operation_binding(
            home=self.fixture.app_home,
            plugin_source_roots=self.roots,
            runtime_snapshot=self.runtime,
            caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
            provider_id=FIXTURE_PROVIDER_ID,
            model_id=FIXTURE_MODEL_ID,
            host_revalidate=self.host_current,
            mounted_runtime=self.mounted,
        )

    def revalidate(self, seal):
        self.assertIsNone(
            bindings._revalidate_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=self.roots, runtime_snapshot=self.runtime, seal=seal
            )
        )

    def event_head(self):
        with closing(connect_readonly_database(database_path(self.fixture.app_home))) as database:
            return tuple(database.execute("SELECT COUNT(*), MAX(sequence) FROM events").fetchone())

    @contextmanager
    def work_counts(self):
        subjects = {
            DeclaredCapabilityContractCatalog.from_source_records.__func__.__code__: "catalog_compilation",
            binding_evidence.declared_contract_catalog.__code__: "catalog_lookup",
            discover_source_plugins.__code__: "discovery",
            verify_plugin_runtime_artifact_stage.__code__: "stage",
            RuntimePublicationMetadata.source_discovery.__code__: "source_materializer",
            RuntimePublicationMetadata.materialize_activation_candidates.__code__: "activation_materializer",
            bindings._resolve_model_provider_option_with_captured_resolver.__code__: "options",
            bindings._resolve_model_embedding_static_evidence.__code__: "static",
            binding_evidence._contract_package_integrity_matches.__code__: "package_integrity",
            binding_evidence.manifest_contract_digest.__code__: "manifest_digest",
        }
        counts = Counter()
        previous = sys.getprofile()

        def profile(frame, event, argument):
            if event == "call" and frame.f_code in subjects:
                counts[subjects[frame.f_code]] += 1
            if previous is not None:
                previous(frame, event, argument)

        sys.setprofile(profile)
        try:
            yield counts
        finally:
            sys.setprofile(previous)

    def assert_no_effect(self, before):
        self.assertEqual(self.event_head(), before)
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_warm_reuse_preserves_static_checks_and_rejects_selected_mutations(self):
        with self.work_counts() as cold:
            first, first_seal = self.resolve()
            second, second_seal = self.resolve()
        self.assertEqual(cold["options"], 2)
        self.assertEqual(first.digest, second.digest)
        before = self.event_head()
        with self.work_counts() as warm:
            for seal in (first_seal, second_seal):
                self.revalidate(seal)
        self.assertEqual(warm["static"], 2)
        self.assertEqual(warm["catalog_compilation"], 0)
        self.assertEqual(warm["catalog_lookup"], 0)
        self.assertEqual(warm["package_integrity"], 0)
        self.assertEqual(warm["manifest_digest"], 0)
        for key in (
            "discovery",
            "stage",
            "source_materializer",
            "activation_materializer",
            "options",
        ):
            self.assertEqual(warm[key], 0, key)

        route = first_seal._route
        handler = next(
            item
            for item in self.runtime.provider_handlers
            if item.provider_id == FIXTURE_PROVIDER_ID
        )

        def forbidden_callback(*_args, **_kwargs):
            raise AssertionError("mutated callback was invoked")

        source_package = next(
            package
            for record in route._static.source_records
            for package in record.manifest.capabilities.contracts
            if package.contract_id == route._static.package.contract_id
        )
        required = source_package.request_schema.schema["required"]
        retained_required = route._static.package.request_schema["required"]
        changes = (
            (retained_required, "_values", (*retained_required._values, "changed_output")),
            (route._static.caller_reference, "reference_resolved", False),
            (route._static.caller_reference, "reference_resolved", 1),
            (route, "_definition", None),
            (route._static.package, "request_schema", dict(route._static.package.request_schema)),
            (route._static.provider_reference, "manifest_path", "changed-reference-path"),
            (route._static.source_records[0].manifest, "name", "changed-source-name"),
            (required, "_values", (*required._values, "unexpected_required_field")),
            *(
                (route._static.package, field, "sha256:" + "0" * 64)
                for field in (
                    "semantic_profile_digest",
                    "request_schema_digest",
                    "response_schema_digest",
                    "contract_digest",
                )
            ),
            (route._static.authority, "data_egress_class", "changed-egress"),
            (route.options_resolver, "resolver", forbidden_callback),
            (handler, "handler", forbidden_callback),
            (
                route._static.package,
                "semantic_profile_document",
                route._static.package.semantic_profile_document + "\nchanged semantics",
            ),
        )
        with self.work_counts() as mutation_work:
            for target, field, value in changes:
                with self.subTest(field=field):
                    original = getattr(target, field)
                    try:
                        object.__setattr__(target, field, value)
                        with self.assertRaises(bindings.ModelEmbeddingBindingError):
                            self.revalidate(first_seal)
                    finally:
                        object.__setattr__(target, field, original)
                    self.revalidate(first_seal)
            self.assertEqual(mutation_work["options"], 0)
        self.assertEqual(first.digest, second.digest)
        self.assert_no_effect(before)

    def test_changeback_at_final_publication_rejects_new_and_retained_seals(self):
        _, retained = self.resolve()
        original_seal = bindings._seal_profile_scoped_model_embedding_operation_binding
        publications = []

        def change_before_final_seal(**kwargs):
            arguments = {
                "home": self.fixture.app_home,
                "plugin_source_roots": self.roots,
                "plugin_id": FIXTURE_PROVIDER_PLUGIN_ID,
                "command_origin": "local.cli",
            }
            disable_plugin(**arguments)
            enable_plugin(**arguments)
            self.assertTrue(activate_plugin(**arguments).activated)
            publications.append(True)
            return original_seal(**kwargs)

        with (
            patch.object(
                bindings,
                "_seal_profile_scoped_model_embedding_operation_binding",
                side_effect=change_before_final_seal,
            ),
            self.assertRaises(bindings.ModelEmbeddingBindingError),
        ):
            self.resolve()
        self.assertEqual(publications, [True])
        before = self.event_head()
        for _ in range(2):
            with self.assertRaises(bindings.ModelEmbeddingBindingError):
                self.revalidate(retained)
        self.assert_no_effect(before)

    def test_loaded_source_and_stage_edits_are_inert_but_fresh_stage_verification_fails(self):
        binding, seal = self.resolve()
        activation = seal._route._static.provider_activation
        stage = verify_plugin_runtime_artifact_stage(
            app_home=self.fixture.app_home,
            plugin_id=activation.plugin_id,
            runtime_artifact_revision=activation.runtime_artifact_revision,
        )
        manifest_path = self.fixture.provider_manifest_path
        stage_path = stage.root_path / stage.artifacts[0].path
        original_manifest, original_stage = manifest_path.read_bytes(), stage_path.read_bytes()
        original_mode = stat.S_IMODE(stage_path.stat().st_mode)
        before = self.event_head()
        try:
            manifest = json.loads(original_manifest)
            manifest["name"] += " changed outside lifecycle"
            manifest_path.write_text(json.dumps(manifest))
            self.revalidate(seal)
            prepared_after_edit, prepared_seal = self.resolve()
            self.assertEqual(prepared_after_edit.digest, binding.digest)
            self.revalidate(prepared_seal)
            os.chmod(stage_path, 0o600)
            stage_path.write_bytes(original_stage + b"\n# changed outside lifecycle\n")
            os.chmod(stage_path, original_mode)
            with self.work_counts() as warm:
                self.revalidate(seal)
            self.assertEqual(warm["discovery"], 0)
            self.assertEqual(warm["stage"], 0)
            with self.assertRaises(PluginRuntimeArtifactError):
                verify_plugin_runtime_artifact_stage(
                    app_home=self.fixture.app_home,
                    plugin_id=activation.plugin_id,
                    runtime_artifact_revision=activation.runtime_artifact_revision,
                )
        finally:
            manifest_path.write_bytes(original_manifest)
            os.chmod(stage_path, 0o600)
            stage_path.write_bytes(original_stage)
            os.chmod(stage_path, original_mode)
        self.assertIs(binding, seal.binding)
        self.assert_no_effect(before)

    def test_unpublished_runtime_cannot_acquire_profile_authority(self):
        self.use_runtime(replace(self.runtime, _publication_metadata=None))
        before = self.event_head()
        with self.assertRaises(bindings.ModelEmbeddingBindingError):
            self.resolve()
        self.assert_no_effect(before)

    def test_publication_proof_custody_and_foreign_roots_fail_closed(self):
        _, seal = self.resolve()
        route = seal._route
        original_proof = route._publication
        self.assertIsNotNone(original_proof)
        self.assertIs(route._publication_identity, original_proof)
        before = self.event_head()
        caller_only = _capture_published_runtime_participant(
            home=self.fixture.app_home,
            plugin_source_roots=self.roots,
            runtime_snapshot=self.runtime,
            selected_plugin_ids=(FIXTURE_CALLER_PLUGIN_ID,),
        )
        self.assertIsNotNone(caller_only)
        for substitute in (None, caller_only):
            with self.subTest(substitute="missing" if substitute is None else "caller-only"):
                try:
                    object.__setattr__(route, "_publication", substitute)
                    with self.assertRaises(bindings.ModelEmbeddingBindingError):
                        self.revalidate(seal)
                finally:
                    object.__setattr__(route, "_publication", original_proof)
                self.revalidate(seal)

        foreign_root = self.fixture.plugin_source_root.parent / "empty-unrelated-root"
        foreign_root.mkdir()
        with self.assertRaises(bindings.ModelEmbeddingBindingError):
            bindings._capture_profile_scoped_model_embedding_route_currentness(
                home=self.fixture.app_home,
                plugin_source_roots=(foreign_root,),
                runtime_snapshot=self.runtime,
                caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                provider_id=FIXTURE_PROVIDER_ID,
                model_id=FIXTURE_MODEL_ID,
            )
        self.revalidate(seal)
        publication = self.runtime._publication_metadata
        try:
            object.__setattr__(self.runtime, "_publication_metadata", None)
            with self.assertRaises(bindings.ModelEmbeddingBindingError):
                self.revalidate(seal)
        finally:
            object.__setattr__(self.runtime, "_publication_metadata", publication)
        with self.assertRaises(bindings.ModelEmbeddingBindingError):
            self.revalidate(seal)
        self.assert_no_effect(before)

    def test_mounted_reader_is_shared_without_standalone_downgrade(self):
        self.assertIsNone(self.mounted._published_currentness)
        _, first = self.resolve()
        _, second = self.resolve()
        proof = first._route._publication
        other = second._route._publication
        owner = self.mounted._published_currentness
        self.assertIsNot(proof._state, other._state)
        for participant in (proof, other):
            self.assertIs(participant._mounted, self.mounted)
            self.assertIs(participant._reader_owner, owner)
            self.assertIs(participant._state.reader, owner.reader)
            self.assertFalse(participant._state.owns_reader)
        self.assertTrue(owner._namespace_pending)
        self.assertIs(owner.cursor, owner.publication.cursor)
        before = self.event_head()
        transport = owner.reader._connection_owner
        cursors = (proof._state.cursor, other._state.cursor)
        with patch.object(owner.reader, "read", wraps=owner.reader.read) as reads:
            for participant in (proof, other):
                participant._require_current(
                    runtime_snapshot=self.runtime,
                    home=self.fixture.app_home,
                    plugin_source_roots=self.roots,
                )
        self.assertEqual(reads.call_count, 2)
        for call, cursor in zip(reads.call_args_list, cursors, strict=True):
            self.assertIs(call.kwargs["cursor"], cursor)
        self.assertEqual(transport.state().active, 0)
        for drop_owner in (False, True):
            with self.subTest(drop_owner=drop_owner):
                try:
                    object.__setattr__(proof, "_mounted", None)
                    if drop_owner:
                        object.__setattr__(proof, "_reader_owner", None)
                    with self.assertRaises(bindings.ModelEmbeddingBindingError):
                        self.revalidate(first)
                finally:
                    object.__setattr__(proof, "_mounted", self.mounted)
                    object.__setattr__(proof, "_reader_owner", owner)
                self.revalidate(first)
        self.assertIs(
            _require_mounted_runtime_current(
                home=self.fixture.app_home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                selected_plugin_ids=(FIXTURE_CALLER_PLUGIN_ID, FIXTURE_PROVIDER_PLUGIN_ID),
                require_unchanged_activation_namespace=True,
            ),
            self.runtime,
        )
        self.assertFalse(owner._namespace_pending)
        self.assertIsNotNone(owner.source_inputs)
        self.assertTrue(owner.dependencies)
        proof._state.close()
        self.assertFalse(owner.reader._closed)
        self.revalidate(second)
        with (
            patch.object(
                owner.reader, "read", side_effect=OSError("fixture snapshot fault")
            ) as failed,
            self.assertRaises(bindings.ModelEmbeddingBindingError),
        ):
            self.revalidate(second)
        failed.assert_called_once()
        self.assertEqual(transport.state().active, 0)
        self.revalidate(second)
        self.assertIs(owner.reader._connection_owner, transport)
        asyncio.run(self.mounted.stop())
        self.assertTrue(owner.reader._closed)
        with self.assertRaises(bindings.ModelEmbeddingBindingError):
            self.revalidate(second)
        self.assert_no_effect(before)

    def compatible_route(self):
        old_binding, _ = self.resolve()
        asyncio.run(self.mounted.stop())
        _replace_provider_release(self.fixture, change_included_artifact=False)
        self.use_runtime(_runtime(self.fixture))
        current, seal = self.resolve()
        compatible, seal = (
            bindings._resolve_compatible_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=self.roots,
                runtime_snapshot=self.runtime,
                binding=current,
                seal=seal,
                expected_vector_space_digest=old_binding.vector_space_digest,
            )
        )
        self.assertEqual(compatible.vector_space, old_binding.vector_space)
        return old_binding, compatible, seal

    def test_new_seals_reuse_transport_but_verify_history_and_stage_bytes(self):
        old_binding, compatible, seal = self.compatible_route()

        def reverify():
            return bindings._seal_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=self.roots,
                runtime_snapshot=self.runtime,
                binding=compatible,
                route=seal._route,
            )

        before = self.event_head()
        proof = seal._route._publication
        reader = proof._state.reader
        transport, borrowed = reader._connection_owner, []
        borrow = reader._borrow

        @contextmanager
        def observe_borrow(path, **options):
            with borrow(path, **options) as connection:
                borrowed.append(connection)
                yield connection

        reverify()  # Warm both native read profiles before measuring reuse.
        with (
            patch.object(reader, "_borrow", observe_borrow),
            patch.object(
                resources, "connect_readonly_database", wraps=resources.connect_readonly_database
            ) as opens,
            patch.object(
                changes,
                "read_distinct_plugin_runtime_fallback_events",
                wraps=event_store.read_distinct_plugin_runtime_fallback_events,
            ) as histories,
        ):
            reverify()
            reverify()
        self.assertEqual(opens.call_count, 0)
        self.assertEqual(histories.call_count, 2)
        self.assertEqual(len(borrowed), 2)
        for call, connection in zip(histories.call_args_list, borrowed, strict=True):
            self.assertIs(call.kwargs["connection"], connection)
            with self.assertRaises(TransactionScopeError):
                connection.execute("SELECT 1")
        self.assertEqual(transport.state().active, 0)

        path = database_path(self.fixture.app_home)
        with closing(connect_existing_database(path)) as database:
            trigger = database.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = 'events_no_update'"
            ).fetchone()[0]
            # Disposable corruption fixture only: normal writers cannot edit history.
            database.execute("DROP TRIGGER events_no_update")
            row = database.execute(
                "SELECT sequence, payload_json FROM events WHERE "
                "json_extract(payload_json, '$.plugin_id') = ? AND "
                "json_extract(payload_json, '$.runtime_artifact_revision') = ? "
                "AND event_type = ? ORDER BY sequence LIMIT 1",
                (
                    FIXTURE_PROVIDER_PLUGIN_ID,
                    old_binding.provider_runtime_artifact_revision,
                    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                ),
            ).fetchone()
            self.assertIsNotNone(row)
            corrupted = json.loads(row["payload_json"])
            corrupted["manifest_digest"] = "invalid"
            database.execute(
                "UPDATE events SET payload_json = ? WHERE sequence = ?",
                (json.dumps(corrupted), row["sequence"]),
            )
            database.commit()
            try:
                self.assertEqual(self.event_head(), before)
                self.revalidate(seal)
                with self.assertRaises(bindings.ModelEmbeddingBindingError):
                    reverify()
                self.assertEqual(reader._connection_owner.state().active, 0)
            finally:
                database.execute(
                    "UPDATE events SET payload_json = ? WHERE sequence = ?",
                    (row["payload_json"], row["sequence"]),
                )
                database.execute(trigger)
                database.commit()
        reverify()
        stage = verify_plugin_runtime_artifact_stage(
            app_home=self.fixture.app_home,
            plugin_id=FIXTURE_PROVIDER_PLUGIN_ID,
            runtime_artifact_revision=old_binding.provider_runtime_artifact_revision,
        )
        staged_file = stage.root_path / "runtime.py"
        raw, mode = staged_file.read_bytes(), stat.S_IMODE(staged_file.stat().st_mode)
        try:
            staged_file.chmod(mode | stat.S_IWUSR)
            staged_file.write_bytes(raw + b"\n# historical corruption\n")
            self.revalidate(seal)
            with self.assertRaises(bindings.ModelEmbeddingBindingError):
                reverify()
        finally:
            staged_file.write_bytes(raw)
            staged_file.chmod(mode)
        reverify()
        with (
            patch.object(
                changes,
                "read_distinct_plugin_runtime_fallback_events",
                side_effect=sqlite3.OperationalError("fixture read fault"),
            ),
            self.assertRaises(bindings.ModelEmbeddingBindingError),
        ):
            reverify()
        self.assertEqual(reader._connection_owner.state().active, 0)
        reverify()
        selectors = dict(histories.call_args.kwargs)
        selectors.pop("connection")
        cursor = proof._state.cursor
        with self.assertRaises(changes.ProfilePreparationChangesUnavailable):
            reader.read_runtime_history(
                cursor=replace(cursor, history_id="00000000-0000-4000-8000-000000000001"),
                **selectors,
            )
        self.assertEqual(reader._connection_owner.state().active, 0)
        reverify()
        publication = self.runtime._publication_metadata
        read_history = changes.read_distinct_plugin_runtime_fallback_events

        def lose_publication(*args, **kwargs):
            result = read_history(*args, **kwargs)
            object.__setattr__(self.runtime, "_publication_metadata", None)
            return result

        try:
            with (
                patch.object(
                    changes, "read_distinct_plugin_runtime_fallback_events", lose_publication
                ),
                self.assertRaises(ValueError),
            ):
                proof._read_runtime_history(**selectors)
        finally:
            object.__setattr__(self.runtime, "_publication_metadata", publication)
        self.assertTrue(proof._state.invalidate_all)
        with self.assertRaises(bindings.ModelEmbeddingBindingError):
            reverify()
        proof._state.close()
        with self.assertRaises(ValueError):
            proof._read_runtime_history(plugin_id=FIXTURE_PROVIDER_PLUGIN_ID)
        self.assertFalse(reader._closed)
        asyncio.run(self.mounted.stop())
        self.assertTrue(reader._closed)
        self.assert_no_effect(before)

    def test_history_rollback_failure_retires_transport_and_fences_the_owner(self):
        _, compatible, seal = self.compatible_route()
        proof = seal._route._publication
        reader, failed = proof._state.reader, []
        self.failed_cleanup_mount, self.failed_cleanup_owner = (
            self.mounted,
            reader._connection_owner,
        )
        read_history = changes.read_distinct_plugin_runtime_fallback_events

        def fail_rollback(*args, **kwargs):
            result = read_history(*args, **kwargs)
            native = native_sqlite_connection(kwargs["connection"])
            failed.append(native)
            native.set_authorizer(
                lambda operation, argument, *_: (
                    sqlite3.SQLITE_DENY
                    if operation == sqlite3.SQLITE_TRANSACTION and argument == "ROLLBACK"
                    else sqlite3.SQLITE_OK
                )
            )
            return result

        with (
            patch.object(changes, "read_distinct_plugin_runtime_fallback_events", fail_rollback),
            self.assertRaises(bindings.ModelEmbeddingBindingError),
        ):
            bindings._seal_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=self.roots,
                runtime_snapshot=self.runtime,
                binding=compatible,
                route=seal._route,
            )
        self.assertEqual(len(failed), 1)
        self.assertEqual(reader._connection_owner.state().active, 0)
        with self.assertRaises(sqlite3.ProgrammingError):
            failed[0].execute("SELECT 1")
        with self.assertRaises(bindings.ModelEmbeddingBindingError):
            self.revalidate(seal)

    def test_retained_compatibility_does_not_hold_writer_for_stage_verification(self):
        _, _, seal = self.compatible_route()
        before = self.event_head()
        path = database_path(self.fixture.app_home)
        entered, release = Event(), Event()
        compatibility = bindings.resolve_compatible_model_embedding_vector_space
        calls = []

        def slow_stage_proof(**kwargs):
            calls.append(True)
            entered.set()
            if not release.wait(3):
                raise AssertionError("fixture proof was not released")
            return compatibility(**kwargs)

        def currentness_writer():
            with (
                closing(connect_existing_database(path)) as connection,
                SQLiteUnitOfWork(connection).transaction(),
            ):
                self.revalidate(seal)
            entered.set()

        with (
            patch.object(
                bindings, "resolve_compatible_model_embedding_vector_space", slow_stage_proof
            ),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            pending = pool.submit(currentness_writer)
            try:
                self.assertTrue(entered.wait(3))
                with (
                    closing(connect_existing_database(path, busy_timeout_ms=50)) as connection,
                    SQLiteUnitOfWork(connection).transaction(),
                ):
                    self.assertTrue(connection.in_transaction)
            except SQLiteWriterAdmissionTimeout:
                self.fail("retained compatibility proof blocked an unrelated writer")
            finally:
                release.set()
                pending.result(timeout=3)
        self.assertEqual(calls, [])
        self.assert_no_effect(before)

    def test_compatible_currentness_concurrent_with_durable_writes_and_reads(self):
        old_binding, _ = self.resolve()
        asyncio.run(self.mounted.stop())
        _replace_provider_release(self.fixture, change_included_artifact=False)
        self.use_runtime(_runtime(self.fixture))
        seals = []
        for _ in range(3):
            current, seal = self.resolve()
            _, seal = bindings._resolve_compatible_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=self.roots,
                runtime_snapshot=self.runtime,
                binding=current,
                seal=seal,
                expected_vector_space_digest=old_binding.vector_space_digest,
            )
            seals.append(seal)
        path = database_path(self.fixture.app_home)
        start = Barrier(5)

        def check_currentness(seal):
            with closing(connect_existing_database(path, busy_timeout_ms=1000)) as connection:
                start.wait(3)
                for _ in range(3):
                    with SQLiteUnitOfWork(connection).transaction():
                        self.revalidate(seal)
            return 3

        def write_events():
            with closing(connect_existing_database(path, busy_timeout_ms=1000)) as connection:
                start.wait(3)
                for ordinal in range(5):
                    with SQLiteUnitOfWork(connection).transaction():
                        event_store.SQLiteEventStore(connection).append(
                            event_type="fixture.currentness_probe",
                            actor_id=None,
                            source="fixture",
                            payload={"ordinal": ordinal},
                        )

        def read_events():
            with closing(connect_readonly_database(path)) as connection:
                start.wait(3)
                return tuple(
                    len(
                        event_store.SQLiteEventStore(connection).list_events_by_type(
                            event_types=("fixture.currentness_probe",),
                        )
                    )
                    for _ in range(5)
                )

        with (
            patch.object(
                bindings,
                "resolve_compatible_model_embedding_vector_space",
                side_effect=AssertionError("cold compatibility proof during currentness"),
            ),
            ThreadPoolExecutor(max_workers=5) as pool,
        ):
            checks = [pool.submit(check_currentness, seal) for seal in seals]
            writer = pool.submit(write_events)
            reader = pool.submit(read_events)
            self.assertEqual(sum(task.result(timeout=5) for task in checks), 9)
            self.assertIsNone(writer.result(timeout=5))
            self.assertTrue(all(0 <= count <= 5 for count in reader.result(timeout=5)))
        with closing(connect_readonly_database(path)) as connection:
            recorded = event_store.SQLiteEventStore(connection).list_events_by_type(
                event_types=("fixture.currentness_probe",),
            )
        self.assertEqual([event.payload["ordinal"] for event in recorded], list(range(5)))
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_retained_compatibility_rejects_changed_binding_and_lifecycle_changeback(self):
        _, compatible, seal = self.compatible_route()
        payload = dict(compatible.vector_space.payload)
        payload["revision_id"] += "-changed"
        substitute = replace(
            compatible, vector_space=ModelEmbeddingVectorSpace.from_payload(payload)
        )
        for field, value in (
            ("binding", substitute),
            ("_verified_binding_digest", None),
            ("_verified_binding_digest", substitute.digest),
        ):
            original = getattr(seal, field)
            try:
                object.__setattr__(seal, field, value)
                with (
                    self.subTest(field=field),
                    self.assertRaises(bindings.ModelEmbeddingBindingError),
                ):
                    self.revalidate(seal)
            finally:
                object.__setattr__(seal, field, original)
            self.revalidate(seal)
        arguments = dict(
            home=self.fixture.app_home,
            plugin_source_roots=self.roots,
            plugin_id=FIXTURE_PROVIDER_PLUGIN_ID,
            command_origin="local.cli",
        )
        disable_plugin(**arguments)
        enable_plugin(**arguments)
        self.assertTrue(activate_plugin(**arguments).activated)
        for _ in range(2):
            with self.assertRaises(bindings.ModelEmbeddingBindingError):
                self.revalidate(seal)
        self.assertEqual(self.fixture.provider_call_count, 0)

    def test_mounted_reader_owner_generation_and_database_identity_fail_closed(self):
        before = self.event_head()
        _, original = self.resolve()
        foreign_roots = (self.fixture.plugin_source_root.parent / "foreign-roots",)
        foreign_roots[0].mkdir()
        foreign_mount = mount_plugin_runtime(
            home=self.fixture.app_home, loading_result=self.runtime, source_roots=foreign_roots
        )
        self.addCleanup(lambda: asyncio.run(foreign_mount.stop()))
        with self.work_counts() as cold_work:
            for roots, mounted in ((foreign_roots, self.mounted), (self.roots, foreign_mount)):
                with (
                    self.subTest(roots=roots),
                    self.assertRaises(bindings.ModelEmbeddingBindingError),
                ):
                    bindings._capture_profile_scoped_model_embedding_route_currentness(
                        home=self.fixture.app_home,
                        plugin_source_roots=roots,
                        runtime_snapshot=self.runtime,
                        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                        provider_id=FIXTURE_PROVIDER_ID,
                        model_id=FIXTURE_MODEL_ID,
                        mounted_runtime=mounted,
                    )
        self.assertEqual(cold_work["options"], 0)
        self.revalidate(original)
        other_mount = mount_plugin_runtime(
            home=self.fixture.app_home, loading_result=self.runtime, source_roots=self.roots
        )
        self.addCleanup(lambda: asyncio.run(other_mount.stop()))
        other_proof = _capture_published_runtime_participant(
            home=self.fixture.app_home,
            plugin_source_roots=self.roots,
            runtime_snapshot=self.runtime,
            selected_plugin_ids=(FIXTURE_CALLER_PLUGIN_ID, FIXTURE_PROVIDER_PLUGIN_ID),
            mounted_runtime=other_mount,
        )
        mutations = (
            ("_loading_result", replace(self.runtime)),
            ("_published_currentness", other_proof._reader_owner),
        )
        for field, replacement in mutations:
            with self.subTest(field=field):
                _, seal = self.resolve()
                previous = getattr(self.mounted, field)
                try:
                    object.__setattr__(self.mounted, field, replacement)
                    with self.assertRaises(bindings.ModelEmbeddingBindingError):
                        self.revalidate(seal)
                finally:
                    object.__setattr__(self.mounted, field, previous)
                with self.assertRaises(bindings.ModelEmbeddingBindingError):
                    self.revalidate(seal)
                self.assertTrue(seal._route._publication._state.invalidate_all)
        self.revalidate(original)
        _, replaced_database_seal = self.resolve()
        reader = self.mounted._published_currentness.reader
        transport = reader._connection_owner
        path = database_path(self.fixture.app_home)
        previous_identity = (path.stat().st_dev, path.stat().st_ino)
        replacement_path = path.with_name("replacement.sqlite3")
        with (
            closing(connect_readonly_database(path)) as source,
            closing(sqlite3.connect(replacement_path)) as target,
        ):
            source.backup(target)
        original_path = path.with_name("original.sqlite3")
        path.rename(original_path)
        replacement_path.replace(path)
        self.assertNotEqual((path.stat().st_dev, path.stat().st_ino), previous_identity)
        for attempt in range(2):
            with (
                self.subTest(attempt=attempt),
                self.assertRaises(bindings.ModelEmbeddingBindingError),
            ):
                self.revalidate(replaced_database_seal)
        original_path.replace(path)
        self.assertEqual((path.stat().st_dev, path.stat().st_ino), previous_identity)
        # Restoring the old inode cannot revive a changed physical owner.
        with self.assertRaises(bindings.ModelEmbeddingBindingError):
            self.revalidate(replaced_database_seal)
        self.assertIs(reader._connection_owner, transport)
        self.assertEqual(transport.state().active, 0)
        self.assert_no_effect(before)

    def test_profile_seal_hands_query_and_document_children_to_real_provider(self):
        grant_embedding_authority(self.fixture)
        binding, seal = self.resolve()
        scope = ModelEmbeddingAuthorityScope.from_parts(
            provider_id=binding.provider_id,
            provider_plugin_id=binding.provider_plugin_id,
            provider_class=binding.provider_class,
            model_id=binding.model_id,
            vector_space_digest=binding.vector_space_digest,
            data_egress_class=binding.data_egress_class,
            connection_type_id=binding.connection_type_id,
        )
        self.assertEqual(self.fixture.provider_call_count, 0)
        self.assertEqual(embedding_event_types(self.fixture), ())
        callback_work = []

        def revalidate_profile_route():
            with self.work_counts() as work:
                self.revalidate(seal)
            callback_work.append(work)

        purposes = (MODEL_EMBED_QUERY_PURPOSE, MODEL_EMBED_DOCUMENT_PURPOSE)
        for completed_count, purpose in enumerate(purposes, start=1):
            with self.subTest(purpose=purpose):
                child = _PresealedModelEmbeddingChild(
                    binding=binding,
                    authority_scope=scope,
                    purpose=purpose,
                )
                callbacks_before = len(callback_work)
                result = _invoke(
                    self.fixture,
                    child=child,
                    text_inputs=("local fixture",),
                    pre_provider_revalidation=revalidate_profile_route,
                )
                self.assertEqual(result.invocation_state, "succeeded")
                self.assertIsNotNone(result.response)
                assert result.response is not None
                self.assertEqual(
                    result.response.float_vectors,
                    ((1.0, 13.0, float(completed_count), 1.0),),
                )
                self.assertEqual(self.fixture.provider_call_count, completed_count)
                self.assertGreater(len(callback_work), callbacks_before)
                for work in callback_work[callbacks_before:]:
                    self.assertEqual(work["options"], 0)
                    self.assertEqual(work["static"], 1)
                self.assertEqual(
                    embedding_event_types(self.fixture),
                    (
                        MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                        MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
                    )
                    * completed_count,
                )

        arguments = {
            "home": self.fixture.app_home,
            "plugin_source_roots": self.roots,
            "plugin_id": FIXTURE_CALLER_PLUGIN_ID,
            "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
        }
        denial_checkpoints = []

        def change_caller_before_profile_checkpoint():
            denial_checkpoints.append(self.fixture.provider_call_count)
            disable_plugin(**arguments)
            enable_plugin(**arguments)
            self.revalidate(seal)

        events_before_denial = embedding_event_types(self.fixture)
        result = _invoke(
            self.fixture,
            child=child,
            text_inputs=("must not reach provider",),
            pre_provider_revalidation=change_caller_before_profile_checkpoint,
        )
        self.assertEqual(result.invocation_state, "unavailable")
        self.assertIsNone(result.response)
        self.assertEqual(denial_checkpoints, [len(purposes)])
        self.assertEqual(self.fixture.provider_call_count, len(purposes))
        self.assertEqual(
            embedding_event_types(self.fixture),
            events_before_denial
            + (MODEL_EMBEDDING_STARTED_EVENT_TYPE, MODEL_EMBEDDING_FAILED_EVENT_TYPE),
        )
        with self.assertRaises(bindings.ModelEmbeddingBindingError):
            self.revalidate(seal)


if __name__ == "__main__":
    unittest.main(verbosity=2)
