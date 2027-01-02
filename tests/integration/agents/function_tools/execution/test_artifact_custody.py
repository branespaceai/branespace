"""Bounded exact artifact custody using disposable SQLite and object storage."""

from __future__ import annotations

import base64
import copy
import os
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.tools.execution.artifact_custody import (
    ACQUIRED_ARTIFACT_RELATION,
    ARTIFACT_ACQUIRED_EVENT,
    ARTIFACT_DISCLOSURE_ADMITTED_EVENT,
    RunArtifactCustody,
    RunArtifactCustodyIdentity,
    RunArtifactCustodyUnavailable,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.identity.ownership import SQLiteResourceOwnershipStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sessions.session_turns import CORE_CONVERSATION_TURN_BRANE_TYPE
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.domain.models.model_inference_contextual import (
    MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.branes.service import BraneRegistryService
from tests.support.plugins.lifecycle import initialized_home
from tests.support.substrate.home import sqlite_session, sqlite_storage_provider

DIGEST = "sha256:" + "1" * 64


def private_artifact_authority(storage):
    identity = storage.local_identity.read()
    return (
        storage.ownership,
        PrincipalScope(identity.principal_id, identity.private_space_id),
    )


def _block(content=b"initial"):
    return {
        "type": "artifact",
        "artifact_id": str(uuid4()),
        "artifact_version_id": str(uuid4()),
        "content_object_id": ObjectId.from_bytes(content).value,
        "display_name": "initial.png",
        "media_type": "image/png",
        "size_bytes": len(content),
        "encoding": "base64",
        "data": base64.b64encode(content).decode("ascii"),
    }


class RunArtifactCustodyTests(unittest.TestCase):
    def setUp(self):
        self.home = initialized_home(Path(self.enterContext(tempfile.TemporaryDirectory())))
        self.connection = connect_database(database_path(self.home))
        self.addCleanup(self.connection.close)
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.storage = sqlite_session(self.connection, self.transactions)
        self.history = self.storage.history.current()
        self.run_storage = RunStorage(
            sqlite_storage_provider(self.home, expected_history=self.history), self.history
        )
        self.addCleanup(self.run_storage.close)
        self.events = SQLiteEventStore(self.connection)
        self.registry = BraneRegistryService(
            branes=SQLiteBraneStore(self.connection),
            relations=SQLiteRelationStore(self.connection),
            events=self.events,
            transactions=self.transactions,
        )
        turn = self.registry.create_brane(
            brane_type=CORE_CONVERSATION_TURN_BRANE_TYPE,
            actor_id="local.node.operator",
        )
        self.identity = RunArtifactCustodyIdentity(
            turn_id=turn.id,
            job_id=str(uuid4()),
            run_id=str(uuid4()),
            worker_generation_id=str(uuid4()),
            binding_digest=DIGEST,
            model_scope_schema_id="model.infer.tools.authority_scope.v1",
            model_scope_digest=DIGEST,
            actor_id="ai.example.agent",
        )
        self.current = True
        self.reads = set()
        self.disclosures = {}

    def custody(self, *, initial=(), identity=None):
        custody = RunArtifactCustody(
            home=self.home,
            identity=identity or self.identity,
            initial_artifacts=initial,
            require_current=self.require_current,
            require_acquisition=self.require_acquisition,
            require_disclosure=self.require_disclosure,
            require_artifact_authority=lambda phase: private_artifact_authority(phase.session),
            storage=self.run_storage,
            expected_history=self.history,
        )
        self.addCleanup(custody.close)
        return custody

    def require_current(self, scope, *, phase):
        self.run_storage.require_phase(phase, scope=scope)
        if not self.current:
            raise RunArtifactCustodyUnavailable("fixture_authority_revoked")

    def require_acquisition(
        self, scope, operation_id, source_digest, content_id, size_bytes, *, phase
    ):
        self.require_current(scope, phase=phase)
        if (operation_id, source_digest, content_id, size_bytes) not in self.reads:
            raise RunArtifactCustodyUnavailable("fixture_acquisition_unproved")

    def require_disclosure(self, scope, artifact, approval_id, *, phase):
        self.require_current(scope, phase=phase)
        if self.disclosures.get(artifact.artifact_version_id) != approval_id:
            raise RunArtifactCustodyUnavailable("fixture_disclosure_unproved")

    def acquire(self, custody, *, content=b"bounded image", operation_id=None):
        operation_id = operation_id or str(uuid4())
        self.reads.add((operation_id, DIGEST, ObjectId.from_bytes(content).value, len(content)))
        return custody.admit_acquired(
            content=content,
            display_name="image.png",
            media_type="image/png",
            acquisition_operation_id=operation_id,
            source_binding_digest=DIGEST,
        )

    def disclose(self, custody, artifact):
        approval_id = str(uuid4())
        self.disclosures[artifact.artifact_version_id] = approval_id
        custody.admit_disclosure(artifact.artifact_version_id, approval_id=approval_id)
        return approval_id

    def materialize(self, custody):
        with self.run_storage.write("test_materialize") as phase:
            return custody.materialize_for_model(phase=phase, scope=phase.scope)

    def backup_custody(self):
        from branespace.app.services.agents.conversations.messages.storage import (
            create_owned_conversation,
        )
        from branespace.kernel.domain.substrate.branes import (
            RelationParticipant,
            RelationTargetType,
        )

        with self.transactions.transaction() as scope:
            conversation = create_owned_conversation(
                self.storage, scope, actor_id=self.identity.actor_id
            )
            self.registry.create_relation_in_current_transaction(
                scope=scope,
                relation_type="core.conversation.has_turn",
                participants=(
                    RelationParticipant(
                        "conversation", RelationTargetType.BRANE, conversation.id, 1
                    ),
                    RelationParticipant("turn", RelationTargetType.BRANE, self.identity.turn_id, 2),
                ),
                actor_id=self.identity.actor_id,
            )
        return self.custody()

    @unittest.skipUnless(os.name == "posix", "personal archive custody currently requires POSIX")
    def test_backup_cannot_admit_an_acquisition_without_its_origin_conversation(self):
        self.acquire(self.custody())
        with self.assertRaisesRegex(CoreStorageUnavailable, "object link provenance"):
            self.create_backup()

    def create_backup(self, directory="archive"):
        from branespace.app.services.backups.personal import create_personal_backup

        return create_personal_backup(
            home=self.home,
            directory=self.home.parent / directory,
            admission_directory=self.home.parent / "admission",
        )

    @unittest.skipUnless(os.name == "posix", "personal archive custody currently requires POSIX")
    def test_backup_copies_undisclosed_acquisition_once_under_its_artifact_owner(self):
        from branespace.app.runtime.storage.backup_objects import (
            inspect_object_roster,
            restore_objects,
        )
        from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
        from branespace.bootstrap.home.paths import ensure_home

        content = b"acquired but not shared"
        artifact = self.acquire(self.backup_custody(), content=content)
        objects = self.create_backup().objects
        self.assertEqual((objects.object_count, objects.reference_count), (1, 1))
        directory = self.home.parent / "archive"
        self.assertEqual(
            list(inspect_object_roster(directory, objects)),
            [(artifact.artifact_id, artifact.content_object_id)],
        )
        restored = self.home.parent / "restored"
        ensure_home(restored)
        restore_objects(restored, directory, objects, excluded_resources=())
        self.assertEqual(
            LocalObjectStore(root=restored / "objects").get(ObjectId(artifact.content_object_id)),
            content,
        )

    @unittest.skipUnless(os.name == "posix", "personal archive custody currently requires POSIX")
    def test_backup_cannot_substitute_another_verified_file_for_the_acquired_version(self):
        custody = self.backup_custody()
        first = self.acquire(custody, content=b"one")
        other = self.acquire(custody, content=b"two")
        original = SQLiteRelationStore(self.connection).get_relation(first.relation_id)
        event = self.events.get_event(first.acquisition_event_id)
        # Both new events agree on the wrong digest. Only checking the canonical
        # version graph distinguishes this from another valid acquisition.
        wrong = replace(original.participants[-1], target_id=other.content_object_id)
        link = self.registry.create_relation(
            relation_type=ACQUIRED_ARTIFACT_RELATION,
            participants=(*original.participants[:-1], wrong),
            actor_id=event.actor_id,
        )
        metadata = dict(
            event.payload["artifact"],
            relation_id=link.id,
            content_object_id=other.content_object_id,
        )
        self.events.append(
            event_type=event.event_type,
            actor_id=event.actor_id,
            source=event.source,
            payload=dict(event.payload, artifact=metadata),
        )
        with self.assertRaisesRegex(CoreStorageUnavailable, "object link provenance"):
            self.create_backup()

    @unittest.skipUnless(os.name == "posix", "personal archive custody currently requires POSIX")
    def test_backup_requires_both_artifact_links_before_acquisition(self):
        artifact = self.acquire(self.backup_custody())
        acquired = self.events.get_event(artifact.acquisition_event_id)
        get_event = SQLiteEventStore.get_event
        for kind in ("core.artifact.has_version", "core.artifact.has_content_object"):
            (link,) = SQLiteRelationStore(self.connection).list_relations_for_target_by_types(
                target_type="brane",
                target_id=artifact.artifact_version_id,
                relation_types=(kind,),
                limit=2,
            )

            def later(store, event_id, delayed=link.source_event_id):
                event = get_event(store, event_id)
                if event_id == delayed:
                    return replace(event, sequence=acquired.sequence + 1)
                return event

            with (
                self.subTest(kind=kind),
                patch.object(SQLiteEventStore, "get_event", later),
                self.assertRaisesRegex(CoreStorageUnavailable, "object link provenance"),
            ):
                self.create_backup(directory=kind)

    @unittest.skipUnless(os.name == "posix", "personal archive custody currently requires POSIX")
    def test_backup_rejects_malformed_acquisition_source_identity(self):
        artifact = self.acquire(self.backup_custody())
        link = SQLiteRelationStore(self.connection).get_relation(artifact.relation_id)
        created = self.events.get_event(link.source_event_id)
        (row,) = self.events.read_results_after(after_sequence=created.sequence, limit=1)
        self.assertEqual(row.event.id, artifact.acquisition_event_id)
        for field, invalid in (
            ("acquisition_operation_id", "not-a-uuid"),
            ("source_binding_digest", "sha256:" + "x" * 64),
        ):
            metadata = dict(row.event.payload["artifact"])
            metadata[field] = invalid
            altered = replace(row.event, payload=dict(row.event.payload, artifact=metadata))
            with (
                self.subTest(field=field),
                patch.object(
                    SQLiteEventStore,
                    "read_results_after",
                    return_value=(replace(row, event=altered),),
                ),
                self.assertRaisesRegex(CoreStorageUnavailable, "object link provenance"),
            ):
                self.create_backup(directory=field)

    @unittest.skipUnless(os.name == "posix", "personal archive custody currently requires POSIX")
    def test_backup_refuses_acquisition_link_without_its_acquisition_event(self):
        artifact = self.acquire(self.backup_custody())
        original = SQLiteRelationStore(self.connection).get_relation(artifact.relation_id)
        self.registry.create_relation(
            relation_type=ACQUIRED_ARTIFACT_RELATION,
            participants=original.participants,
            actor_id=self.identity.actor_id,
        )
        with self.assertRaisesRegex(CoreStorageUnavailable, "object link provenance"):
            self.create_backup()

    @unittest.skipUnless(os.name == "posix", "personal archive custody currently requires POSIX")
    def test_acquisition_link_does_not_excuse_missing_file(self):
        from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
        from branespace.kernel.domain.substrate.objects import ObjectNotFoundError

        artifact = self.acquire(self.backup_custody())
        LocalObjectStore(root=self.home / "objects").delete(ObjectId(artifact.content_object_id))
        with self.assertRaises(CoreStorageUnavailable) as failure:
            self.create_backup()
        self.assertIsInstance(failure.exception.__context__, ObjectNotFoundError)
        self.assertFalse((self.home.parent / "archive" / "manifest.json").exists())

    def test_acquisition_records_private_ownership_with_its_canonical_graph(self):
        custody = self.custody()
        artifact = self.acquire(custody)
        ownership, principal = private_artifact_authority(self.storage)
        owned = ownership.get_owned(artifact.artifact_id, principal)
        self.assertIsNotNone(owned)
        self.assertLess(
            self.events.get_event(owned.source_event_id).sequence,
            self.events.get_event(artifact.acquisition_event_id).sequence,
        )

    def test_model_membership_changes_only_with_initial_or_disclosed_inputs(self):
        self.assertTrue(self.custody(initial=(_block(),)).has_model_inputs)
        custody = self.custody()
        self.assertFalse(custody.has_model_inputs)
        artifact = self.acquire(custody)
        self.assertFalse(custody.has_model_inputs)
        self.disclose(custody, artifact)
        self.assertTrue(custody.has_model_inputs)
        self.current = False
        # Membership does not claim current disclosure authority.
        self.assertTrue(custody.has_model_inputs)
        with self.assertRaisesRegex(RunArtifactCustodyUnavailable, "authority_revoked"):
            self.materialize(custody)

    def test_empty_membership_retains_custody_thread_and_close_fences(self):
        custody = self.custody()
        failures = []

        def inspect():
            try:
                _ = custody.has_model_inputs
            except RunArtifactCustodyUnavailable:
                failures.append(True)

        worker = Thread(target=inspect)
        worker.start()
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(failures, [True])
        custody.close()
        with self.assertRaisesRegex(RunArtifactCustodyUnavailable, "custody_unavailable"):
            _ = custody.has_model_inputs

    def test_owner_loss_after_disclosure_approval_withholds_model_bytes(self):
        custody = self.custody()
        artifact = self.acquire(custody)
        self.disclose(custody, artifact)
        self.connection.execute(
            "DELETE FROM resource_ownerships WHERE resource_id = ?", (artifact.artifact_id,)
        )
        self.connection.commit()
        with self.assertRaises(RunArtifactCustodyUnavailable):
            self.materialize(custody)

    def test_owner_publication_failure_rolls_back_graph_without_retrying_acquisition(self):
        custody = self.custody()
        operation = str(uuid4())
        before = self.events.list_events()
        with (
            patch.object(
                SQLiteResourceOwnershipStore,
                "create",
                side_effect=ResourceAuthorityError("synthetic ownership write failure"),
            ),
            self.assertRaises(ResourceAuthorityError),
        ):
            self.acquire(custody, operation_id=operation)
        self.assertEqual(self.events.list_events(), before)
        with self.assertRaisesRegex(RunArtifactCustodyUnavailable, "already_observed"):
            self.acquire(custody, operation_id=operation)
        self.assertEqual(self.materialize(custody), ())

    def test_unowned_origin_conversation_prevents_artifact_publication(self):
        from branespace.app.services.agents.sessions.lifecycle.completion import (
            _selected_artifact_authority,
        )
        from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore

        custody = self.custody()
        custody._require_artifact_authority = lambda: _selected_artifact_authority(
            self.storage, str(uuid4())
        )
        before = self.events.list_events()
        with (
            patch.object(
                LocalObjectStore, "put", side_effect=AssertionError("wrote unowned bytes")
            ),
            self.assertRaisesRegex(RunArtifactCustodyUnavailable, "owner_unavailable"),
        ):
            self.acquire(custody)
        self.assertEqual(self.events.list_events(), before)

    def test_acquisition_publishes_graph_but_no_model_input_until_distinct_disclosure(self):
        initial = _block()
        custody = self.custody(initial=(initial,))
        artifact = self.acquire(custody)
        self.assertEqual(self.materialize(custody), (initial,))
        self.assertEqual(artifact.position, 2)
        self.assertEqual(artifact.worker_metadata()["version_id"], artifact.artifact_version_id)
        relation = SQLiteRelationStore(self.connection).get_relation(artifact.relation_id)
        self.assertEqual(relation.relation_type, ACQUIRED_ARTIFACT_RELATION)
        self.assertEqual(
            [item.role for item in relation.participants],
            [
                "turn",
                "artifact",
                "version",
                "content",
            ],
        )
        acquisition = self.events.get_event(artifact.acquisition_event_id)
        self.assertEqual(acquisition.event_type, ARTIFACT_ACQUIRED_EVENT)
        self.assertEqual(acquisition.payload["run_id"], self.identity.run_id)
        self.assertNotIn("bounded image", repr(acquisition))
        self.disclose(custody, artifact)
        blocks = self.materialize(custody)
        self.assertEqual(blocks[0], initial)
        self.assertEqual(base64.b64decode(blocks[1]["data"]), b"bounded image")
        self.assertEqual(blocks[1]["content_object_id"], artifact.content_object_id)
        disclosure = self.events.list_events_by_type(
            event_types=(ARTIFACT_DISCLOSURE_ADMITTED_EVENT,)
        )
        self.assertEqual(len(disclosure), 1)
        self.assertEqual(disclosure[0].payload["model_scope_digest"], DIGEST)
        self.assertNotIn("data", disclosure[0].payload["artifact"])

    def assert_unproved_acquisition(self, custody, operation_id, content):
        before = len(self.events.list_events())
        with self.assertRaisesRegex(RunArtifactCustodyUnavailable, "acquisition_unproved"):
            custody.admit_acquired(
                content=content,
                display_name="x.png",
                media_type="image/png",
                acquisition_operation_id=operation_id,
                source_binding_digest=DIGEST,
            )
        self.assertEqual(len(self.events.list_events()), before)

    def test_unproved_read_does_not_publish_and_cannot_be_repeated(self):
        custody = self.custody()
        operation_id = str(uuid4())
        self.assert_unproved_acquisition(custody, operation_id, b"x")
        with self.assertRaisesRegex(RunArtifactCustodyUnavailable, "already_observed"):
            self.acquire(custody, operation_id=operation_id)

    def test_disclosure_revocation_blocks_later_release_without_erasing_acquisition(self):
        custody = self.custody()
        artifact = self.acquire(custody)
        with self.assertRaisesRegex(RunArtifactCustodyUnavailable, "disclosure_unproved"):
            custody.admit_disclosure(artifact.artifact_version_id, approval_id=str(uuid4()))
        self.disclose(custody, artifact)
        blocks = self.materialize(custody)
        self.disclosures.clear()
        with (
            self.run_storage.write("test_disclosure_revocation") as phase,
            self.assertRaisesRegex(RunArtifactCustodyUnavailable, "disclosure_unproved"),
        ):
            custody.require_model_inputs_current(phase=phase, scope=phase.scope, artifacts=blocks)
        self.assertIsNotNone(self.events.get_event(artifact.acquisition_event_id))

    def test_acquisition_receipt_rejects_substituted_content_or_size(self):
        custody = self.custody()
        for content in (b"changed", b"longer content"):
            with self.subTest(content_size=len(content)):
                operation_id = str(uuid4())
                expected = b"allowed"
                self.reads.add(
                    (operation_id, DIGEST, ObjectId.from_bytes(expected).value, len(expected))
                )
                self.assert_unproved_acquisition(custody, operation_id, content)
        self.assertEqual(self.materialize(custody), ())

    def test_turn_revocation_and_cross_run_selection_fail_closed(self):
        custody = self.custody()
        artifact = self.acquire(custody)
        other = self.custody(identity=replace(self.identity, run_id=str(uuid4())))
        with self.assertRaisesRegex(RunArtifactCustodyUnavailable, "selection_invalid"):
            other.admit_disclosure(artifact.artifact_version_id, approval_id=str(uuid4()))
        self.disclose(custody, artifact)
        self.current = False
        with self.assertRaisesRegex(RunArtifactCustodyUnavailable, "authority_revoked"):
            self.materialize(custody)

    def test_initial_and_undisclosed_acquisitions_share_eight_file_budget(self):
        custody = self.custody(initial=tuple(_block() for _ in range(7)))
        self.assertGreater(custody.maximum_acquisition_bytes, 0)
        self.acquire(custody)
        with self.assertRaisesRegex(RunArtifactCustodyUnavailable, "capacity_exceeded"):
            _ = custody.maximum_acquisition_bytes
        with self.assertRaisesRegex(RunArtifactCustodyUnavailable, "capacity_exceeded"):
            self.acquire(custody)
        self.assertEqual(len(self.materialize(custody)), 7)

    def test_initial_and_acquired_bytes_share_sixteen_mib_budget(self):
        custody = self.custody(
            initial=(_block(b"x" * (MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES - 1)),)
        )
        self.assertEqual(custody.maximum_acquisition_bytes, 1)
        with self.assertRaisesRegex(RunArtifactCustodyUnavailable, "capacity_exceeded"):
            self.acquire(custody, content=b"xx")
        artifact = self.acquire(custody, content=b"y")
        self.disclose(custody, artifact)
        self.assertEqual(
            sum(item["size_bytes"] for item in self.materialize(custody)),
            MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES,
        )

    def test_modified_content_and_missing_graph_are_never_released(self):
        custody = self.custody()
        artifact = self.acquire(custody)
        self.disclose(custody, artifact)
        object_path = (
            self.home
            / "objects"
            / "sha256"
            / artifact.content_object_id[:2]
            / artifact.content_object_id
        )
        original = object_path.read_bytes()
        object_path.write_bytes(b"X" * len(original))
        with self.assertRaisesRegex(RunArtifactCustodyUnavailable, "content_unavailable"):
            self.materialize(custody)
        object_path.write_bytes(original)
        self.connection.execute("DELETE FROM relations WHERE id = ?", (artifact.relation_id,))
        self.connection.commit()
        with self.assertRaisesRegex(RunArtifactCustodyUnavailable, "graph_unavailable"):
            self.materialize(custody)

    @contextmanager
    def lost_acknowledgement(self, message):
        transaction = SQLiteUnitOfWork.transaction

        @contextmanager
        def lost_ack(manager, **options):
            with transaction(manager, **options) as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError(message)

        with (
            patch.object(SQLiteUnitOfWork, "transaction", lost_ack),
            self.assertRaises(TransactionCommitOutcomeUnknownError),
        ):
            yield

    def test_lost_publication_acknowledgement_poison_custody_and_preserves_evidence(self):
        custody = self.custody()
        with self.lost_acknowledgement("injected"):
            self.acquire(custody)
        events = self.events.list_events_by_type(event_types=(ARTIFACT_ACQUIRED_EVENT,))
        self.assertEqual(len(events), 1)
        ownership, principal = private_artifact_authority(self.storage)
        self.assertIsNotNone(
            ownership.get_owned(events[0].payload["artifact"]["artifact_id"], principal)
        )
        with self.assertRaisesRegex(RunArtifactCustodyUnavailable, "custody_unavailable"):
            self.materialize(custody)
        with self.assertRaisesRegex(RunArtifactCustodyUnavailable, "cannot_resume"):
            self.custody()

    def test_lost_disclosure_acknowledgement_preserves_fact_but_never_releases(self):
        custody = self.custody()
        artifact = self.acquire(custody)
        with self.lost_acknowledgement("injected disclosure acknowledgement loss"):
            self.disclose(custody, artifact)
        events = self.events.list_events_by_type(event_types=(ARTIFACT_DISCLOSURE_ADMITTED_EVENT,))
        self.assertEqual(len(events), 1)
        with self.assertRaisesRegex(RunArtifactCustodyUnavailable, "custody_unavailable"):
            self.materialize(custody)

    def test_custody_is_thread_bound_noncopyable_and_not_reconstructed_from_history(self):
        custody = self.custody()
        artifact = self.acquire(custody)
        errors = []

        def foreign():
            try:
                custody.admit_disclosure(artifact.artifact_version_id, approval_id=str(uuid4()))
            except RunArtifactCustodyUnavailable as exc:
                errors.append(str(exc))

        thread = Thread(target=foreign)
        thread.start()
        thread.join()
        self.assertEqual(errors, ["artifact_custody_unavailable"])
        with self.assertRaises(TypeError):
            copy.copy(custody)
        with self.assertRaisesRegex(RunArtifactCustodyUnavailable, "cannot_resume"):
            self.custody()


class DynamicArtifactModelTests(unittest.TestCase):
    def start_harness(self, harness):
        # Revocation can reopen storage later. Keep those closes grouped
        # behind the artifact custody that we bind after setup.
        harness.addCleanup = self.enterContext(ExitStack()).callback
        harness.setUp()
        return harness

    def artifact_identity(self, harness, identity, turn_id):
        return RunArtifactCustodyIdentity(
            turn_id=turn_id,
            job_id=identity.job_id,
            run_id=identity.run_id,
            worker_generation_id=identity.worker_generation_id,
            binding_digest=identity.binding_digest,
            model_scope_schema_id=harness.admission.model_scope.schema_id,
            model_scope_digest=harness.admission.model_scope.digest,
            actor_id=identity.agent_provider_plugin_id,
        )

    def empty_worker(self):
        from tests.integration.agents.function_tool_preparation.storage import test_profile
        from tests.integration.agents.function_tools.native_storage.test_contextual import (
            SelectedContextualContract,
        )
        from tests.integration.agents.function_tools.storage.test_currentness import (
            SelectedWorkerFixture,
        )

        class ArtifactWorkerFixture(SelectedWorkerFixture, unittest.TestCase):
            execution_profile = SelectedContextualContract.execution_profile
            model_contract_id = SelectedContextualContract.model_contract_id
            reopen = test_profile.SQLiteProfileTests.reopen

            def setUp(self):
                # This text-only worker fixture has no conversation resolver;
                # keep the contextual contract but request only its base text.
                SelectedContextualContract.setup_contextual(
                    self, lambda owner: owner.setup_worker(test_profile.SQLiteProfileTests.setUp)
                )
                self.arrange()

        harness = self.start_harness(ArtifactWorkerFixture())
        identity = harness.identity
        custody = RunArtifactCustody(
            home=harness.home,
            identity=self.artifact_identity(harness, identity, harness.turn.turn_id),
            initial_artifacts=(),
            require_current=lambda *_, **__: self.fail(
                "Empty artifact disclosure opened authority"
            ),
            require_acquisition=lambda *_, **__: self.fail("Unexpected acquisition"),
            require_disclosure=lambda *_, **__: self.fail("Unexpected disclosure"),
            require_artifact_authority=lambda phase: private_artifact_authority(phase.session),
            storage=harness.storage,
            expected_history=harness.history,
        )
        self.addCleanup(custody.close)
        harness.bound.bind_artifact_custody(custody)
        return harness

    def test_text_only_worker_does_not_acquire_artifact_disclosure_facts(self):
        harness = self.empty_worker()
        harness.execute()
        self.assertEqual(len(harness.requests()), 1)
        self.assertEqual(len(harness.requests()[0]["input"]), 1)
        self.assertEqual(len(harness.envelope.frames), 1)

    def test_empty_artifact_path_still_checks_model_revocation_at_provider_entry(self):
        from branespace.app.runtime.agent_worker.session import (
            AgentRunSequentialWorkerUnavailableError,
        )
        from branespace.app.services.agents.tools.execution import model as model_effect

        harness = self.empty_worker()
        invoke = model_effect._invoke_provider_handler_membrane
        revoked = []

        def revoke(**values):
            harness.revoke_model()
            revoked.append(True)
            return invoke(**values)

        with (
            patch.object(model_effect, "_invoke_provider_handler_membrane", revoke),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            harness.execute()
        self.assertEqual(revoked, [True])
        self.assertEqual(harness.requests(), [])
        self.assertEqual(harness.envelope.frames, [])

    def test_dynamic_context_reaches_provider_and_late_revocation_blocks_next_release(self):
        self.exercise_late_revocation(remove_owner=False)

    def test_owner_loss_at_provider_entry_withholds_previously_approved_bytes(self):
        self.exercise_late_revocation(remove_owner=True)

    def exercise_late_revocation(self, *, remove_owner):
        from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
            SequentialAgentModelCallbackUnavailable,
        )
        from branespace.app.services.agents.tools.execution import model as model_effect
        from tests.integration.agents.function_tool_preparation.storage import test_profile
        from tests.integration.agents.function_tools.native_storage.test_contextual import (
            SelectedContextualContract,
        )
        from tests.integration.agents.function_tools.storage.test_model import (
            SelectedModelFixture,
        )

        class ArtifactModelFixture(SelectedModelFixture, unittest.TestCase):
            execution_profile = SelectedContextualContract.execution_profile
            model_contract_id = SelectedContextualContract.model_contract_id
            reopen = test_profile.SQLiteProfileTests.reopen

            def setUp(self):
                SelectedContextualContract.setup_contextual(
                    self, test_profile.SQLiteProfileTests.setUp
                )
                self.arrange()

        harness = self.start_harness(ArtifactModelFixture())
        turn = harness.turn
        identity = harness.identity
        approved = {}

        def require_disclosure(scope, artifact, approval_id, *, phase):
            if approved.get(artifact.artifact_version_id) != approval_id:
                raise RunArtifactCustodyUnavailable("fixture_disclosure_unproved")

        custody = RunArtifactCustody(
            home=harness.home,
            identity=self.artifact_identity(harness, identity, turn.turn_id),
            initial_artifacts=harness.bound.artifacts,
            require_current=lambda scope, *, phase: harness.bound.require_current(phase),
            require_acquisition=lambda *_, phase: None,
            require_disclosure=require_disclosure,
            require_artifact_authority=lambda phase: private_artifact_authority(phase.session),
            storage=harness.storage,
            expected_history=harness.history,
        )
        self.addCleanup(custody.close)
        harness.bound.bind_artifact_custody(custody)
        artifact = custody.admit_acquired(
            content=b"synthetic image bytes",
            display_name="sample.png",
            media_type="image/png",
            acquisition_operation_id=str(uuid4()),
            source_binding_digest=DIGEST,
        )
        self.assertEqual(harness.bound.artifacts, ())
        approval_id = str(uuid4())
        approved[artifact.artifact_version_id] = approval_id
        custody.admit_disclosure(artifact.artifact_version_id, approval_id=approval_id)
        harness.invoke()
        request = harness.requests()[0]
        self.assertEqual(request["schema_version"], 2)
        self.assertEqual(request["input"][1]["artifact_version_id"], artifact.artifact_version_id)
        self.assertEqual(base64.b64decode(request["input"][1]["data"]), b"synthetic image bytes")
        invoke = model_effect._invoke_provider_handler_membrane
        revoked = []

        def revoke_before_provider_entry(**values):
            revoked.append(True)
            if remove_owner:
                with harness.provider.session() as writer, writer.transaction():
                    # Deliberate projection corruption, after valid disclosure.
                    writer._connection.execute(
                        "DELETE FROM resource_ownerships WHERE resource_id = ?",
                        (artifact.artifact_id,),
                    )
            else:
                approved.clear()
            return invoke(**values)

        with (
            patch.object(
                model_effect, "_invoke_provider_handler_membrane", revoke_before_provider_entry
            ),
            self.assertRaises(SequentialAgentModelCallbackUnavailable),
        ):
            harness.invoke()
        self.assertEqual(revoked, [True])
        self.assertEqual(len(harness.requests()), 1)


if __name__ == "__main__":
    unittest.main()
