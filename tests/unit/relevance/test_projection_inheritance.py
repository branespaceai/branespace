"""Exact public inheritance receipts and callback guards; native work is separate."""

import unittest
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.relevance.persistence.provider_state import (
    _ProjectionStateTransaction,
)
from branespace.app.services.relevance.persistence.query_reads import RelevanceQueryStorageReads
from branespace.app.services.relevance.persistence.vector_sources import capture_vector_tombstones
from branespace.kernel.domain.extensions.relevance_declarations import (
    SemanticFacetDeclaration,
    semantic_facet_declaration_digest,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    MAX_RELEVANCE_HOST_PROJECTION_REVISION,
    RelevanceHostProjectionBaseGeneration,
    RelevanceHostProjectionOperation,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind as Kind,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionBaseInheritance,
    ProjectionGenerationError,
    ProjectionSourceTombstone,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.plugin_api.contracts.relevance import projection_storage_v1 as public


class ProjectionInheritanceTests(unittest.TestCase):
    def setUp(self):
        self.base = RelevanceHostProjectionBaseGeneration(
            str(uuid4()),
            1,
            *["sha256:" + char * 64 for char in "12345"],
            8,
            "sha256:" + "7" * 64,
        )
        self.operation = RelevanceHostProjectionOperation(
            str(uuid4()),
            Kind.SEED,
            1,
            0,
            0,
            "sha256:" + "8" * 64,
            self.base.digest,
            9,
            0,
            8,
            None,
            "2026-10-31T00:00:00.000Z",
        )
        self.job_id = str(uuid4())
        self.receipt = ProjectionBaseInheritance(
            self.job_id,
            self.operation.operation_id,
            self.operation.digest,
            self.base.digest,
            80,
        )
        self.store = SimpleNamespace(inherit_base=Mock(return_value=self.receipt))
        self.session = SimpleNamespace(relevance_generations=self.store)
        self.scope = object()
        self.space = object()
        self.owner = SimpleNamespace(
            _phase="execute",
            _vector_space=self.space,
            _record=SimpleNamespace(
                job_id=self.job_id,
                base_generation=self.base,
                inflight_operation=self.operation,
            ),
            _require_live=Mock(),
            _record_outcome_unknown=Mock(),
        )

    def view(self, *, readonly=False):
        return _ProjectionStateTransaction(
            self.owner,
            self.session,
            None if readonly else self.scope,
        )

    def test_receipt_shape_is_finite_exact_and_content_free(self):
        for count in (0, MAX_RELEVANCE_HOST_PROJECTION_REVISION):
            self.assertEqual(replace(self.receipt, inherited_count=count).inherited_count, count)
        for field, value in (
            ("target_job_id", "private-invalid-job"),
            ("operation_id", "not-an-operation"),
            ("operation_digest", "sha256:" + "A" * 64),
            ("operation_digest", None),
            ("base_generation_digest", "private-invalid-digest"),
            ("inherited_count", True),
            ("inherited_count", -1),
            ("inherited_count", MAX_RELEVANCE_HOST_PROJECTION_REVISION + 1),
            ("inherited_count", 1.0),
        ):
            with self.subTest(field=field, value=value):
                with self.assertRaises(ProjectionGenerationError) as caught:
                    replace(self.receipt, **{field: value})
                self.assertEqual(str(caught.exception), "Projection base inheritance is invalid.")
        self.assertNotIn(self.job_id, repr(self.receipt))
        self.assertNotIn(self.base.digest, repr(self.receipt))

        # The deliberately narrow fake session has no vector/journal readers.
        # Their absence proves the facade does not duplicate the adapter's facts
        # or enumerate the corpus before asking for exact logical inheritance.

    def test_foreign_or_forged_receipt_poison_callback(self):
        invalid = [object()]
        for field, value in (
            ("target_job_id", str(uuid4())),
            ("operation_id", str(uuid4())),
            ("operation_digest", "sha256:" + "e" * 64),
            ("base_generation_digest", "sha256:" + "f" * 64),
        ):
            invalid.append(replace(self.receipt, **{field: value}))
        forged = replace(self.receipt)
        object.__setattr__(forged, "inherited_count", True)
        invalid.append(forged)
        for value in invalid:
            with self.subTest(value_type=type(value).__name__):
                self.store.inherit_base.return_value = value
                view = self.view()
                with self.assertRaises(public.ProjectionStorageUnavailable):
                    view.inherit_base()
                with self.assertRaises(public.ProjectionStorageUnavailable):
                    view._require_clean()

    def test_adapter_uncertainty_is_latched_without_replay(self):
        uncertain = TransactionCommitOutcomeUnknownError("Synthetic unknown outcome")
        self.store.inherit_base.side_effect = uncertain
        view = self.view()
        with self.assertRaises(TransactionCommitOutcomeUnknownError) as caught:
            view.inherit_base()
        self.assertIs(caught.exception, uncertain)
        self.owner._record_outcome_unknown.assert_called_once_with(uncertain)
        with self.assertRaises(public.ProjectionStorageUnavailable):
            view.inherit_base()
        self.store.inherit_base.assert_called_once()


class ProjectionBatchCompletionTests(unittest.TestCase):
    def test_record_tombstone_capture_requires_exact_declaration_and_facet(self):
        facet = SemanticFacetDeclaration(
            "record.name",
            "crm.record",
            "crm.record.version",
            "crm.record.has_version",
            "text",
            "/name",
            "crm.record.name.v1",
            "crm.record.has_version",
        )
        source = SimpleNamespace(source_plugin_id="crm", semantic_facets=(facet,))
        activated = SimpleNamespace(
            declaring_plugin_id="crm",
            declaration=SimpleNamespace(
                stable_brane_type="crm.record",
                version_brane_type="crm.record.version",
            ),
        )
        target = dict(
            authority_id="crm/local",
            brane_type_id="crm.record",
            brane_id=str(uuid4()),
            version_brane_type_id="crm.record.version",
            version_brane_id=str(uuid4()),
        )
        item = dict(
            target=target,
            facet=dict(
                source_plugin_id="crm",
                facet_id=facet.facet_id,
                facet_declaration_digest=semantic_facet_declaration_digest("crm", facet),
            ),
        )
        values = dict(
            source=source, activated_records=(activated,), target_authority_id="crm/local"
        )
        result = capture_vector_tombstones(**values, tombstones=(item,))
        self.assertEqual(result[0].source_id, target["brane_id"])
        self.assertEqual(result[0].version_id, target["version_brane_id"])
        self.assertEqual(capture_vector_tombstones(**values, tombstones=(item, item)), result)
        changed = dict(item, target={**target, "version_brane_id": str(uuid4())})
        for invalid in (
            (changed, item),
            (
                dict(
                    item, facet={**item["facet"], "facet_declaration_digest": "sha256:" + "f" * 64}
                ),
            ),
            (dict(item, target={**target, "brane_type_id": "foreign.record"}),),
            (item,) * 257,
        ):
            with self.assertRaises(public.ProjectionStorageUnavailable):
                capture_vector_tombstones(**values, tombstones=invalid)

    def test_tombstone_key_is_stable_source_and_facet_not_new_version(self):
        original = ProjectionSourceTombstone(
            str(uuid4()),
            str(uuid4()),
            "record.name",
            "sha256:" + "c" * 64,
        )
        self.assertEqual(original.key, replace(original, version_id=str(uuid4())).key)
        for updates in (
            {"source_id": "private-invalid"},
            {"version_id": None},
            {"facet_id": ""},
            {"facet_declaration_digest": "sha256:" + "C" * 64},
        ):
            with self.assertRaises(ProjectionGenerationError) as caught:
                replace(original, **updates)
            self.assertEqual(str(caught.exception), "Projection source tombstone is invalid.")


class ProjectionQueryLifetimeTests(unittest.TestCase):
    def test_native_cleanup_failure_poison_scope_without_retry(self):
        opened = []

        @contextmanager
        def failing(**_coordinates):
            opened.append(1)
            yield object()
            raise CoreStorageUnavailable("Synthetic native cleanup failure")

        reads = RelevanceQueryStorageReads(Mock(), open_projection=failing)
        coordinates = dict(
            generation=object(), authorization_digest="digest", vector_space=object()
        )
        with reads.scope():
            for _ in range(2):
                with (
                    self.assertRaises(CoreStorageUnavailable),
                    reads.projection_snapshot(**coordinates),
                ):
                    pass
        self.assertEqual(opened, [1])


class NativeBindingRetirementTests(unittest.TestCase):
    def test_cleanup_inspection_uses_job_binding_not_shared_object_presence(self):
        from branespace.app.services.operational_failures import native_cleanup
        from branespace.kernel.ports.relevance.native_vector_layouts import (
            NativeVectorRetirementInspection,
            NativeVectorRetirementReceipt,
        )
        from branespace.kernel.ports.relevance.projection_generations import (
            ProjectionRetirementRecord,
        )

        request = ProjectionRetirementRecord(str(uuid4()), "sha256:" + "c" * 64)
        intent, completion = str(uuid4()), str(uuid4())
        receipt = NativeVectorRetirementReceipt(request.job_id, request.request_digest, completion)
        # A reusable shared native table/index deliberately remains present.
        port = SimpleNamespace(
            shared_object_present=True, retire_message_binding=Mock(return_value=receipt)
        )
        owner = SimpleNamespace(_native_vector_layouts=port)
        failure, action = SimpleNamespace(evidence=("retained",)), object()
        for present in (True, False):
            state = NativeVectorRetirementInspection(
                request.job_id,
                request.request_digest,
                present,
                intent,
                None if present else completion,
            )
            port.retire_message_binding.reset_mock()
            with (
                patch.object(native_cleanup, "_failure_matches"),
                patch.object(native_cleanup, "_inspect", return_value=(request, state)),
                patch.object(native_cleanup, "_completion", return_value=("resolved",)),
            ):
                result = native_cleanup.inspect_native_cleanup(owner, failure, action)
            self.assertEqual(result, (False, ("retained",)) if present else (True, ("resolved",)))
            if present:
                port.retire_message_binding.assert_not_called()
            else:
                port.retire_message_binding.assert_called_once_with(request, reconcile_only=True)
            self.assertTrue(port.shared_object_present)
            self.assertFalse(hasattr(state, "object_present"))

    def test_binding_completion_event_resolves_only_exact_abandonment_and_history(self):
        from branespace.app.services.operational_failures import native_cleanup
        from branespace.kernel.ports.relevance.projection_generations import (
            ProjectionRetirementRecord,
        )

        request = ProjectionRetirementRecord(str(uuid4()), "sha256:" + "c" * 64)
        abandonment = SimpleNamespace(id=str(uuid4()), payload={"request": "abandoned"})
        history = {"generation": 3}
        event = SimpleNamespace(
            id=str(uuid4()),
            source=native_cleanup.OWNER,
            actor_id="local.node.operator",
            event_type="kernel.storage.native_vector_binding.retired.v1",
            payload={
                "job_id": request.job_id,
                "retirement_request_digest": request.request_digest,
                "abandonment_event_id": abandonment.id,
                "history": history,
                "scope_digest": "sha256:" + "d" * 64,
                "slot": 1,
                "serving_revision": 4,
                "origin_job_id": str(uuid4()),
            },
        )
        storage = SimpleNamespace(
            source=SimpleNamespace(
                events=SimpleNamespace(get_event=lambda _id: event),
                history=SimpleNamespace(to_payload=lambda: history),
            )
        )
        with patch.object(native_cleanup, "_target", return_value=(request, abandonment)):
            self.assertTrue(
                native_cleanup.native_cleanup_resolution_is_current(
                    object(), native_cleanup._evidence(event), storage=storage
                )
            )
            event.payload = event.payload | {"abandonment_event_id": str(uuid4())}
            self.assertFalse(
                native_cleanup.native_cleanup_resolution_is_current(
                    object(), native_cleanup._evidence(event), storage=storage
                )
            )
