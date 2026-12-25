"""Durable base admission keeps lineage exact across proved release changes."""

import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionFacetDeclaration,
    RelevanceHostProjectionFacetSet,
    RelevanceHostProjectionJobMetadata,
    RelevanceHostProjectionOperationKind,
    RelevanceHostProjectionValidationError,
    derive_relevance_host_projection_maintenance_route_digest,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.integration.relevance.maintenance import (
    test_coordination_sqlite as coordination_fixture,
)
from tests.integration.relevance.maintenance._fixtures import NOW, digest, metadata


def _changed_coordinates(original, **changes):
    payload = to_json_compatible(original.payload)
    payload.update(changes)
    route = derive_relevance_host_projection_maintenance_route_digest(
        **{
            field: payload[field]
            for field in (
                "operation_route_digest",
                "source_authority_id",
                "source_corpus_id",
                "privacy_scope_digest",
                "tenant_scope_digest",
                "source_plugin_id",
                "provider_id",
                "provider_plugin_id",
                "provider_runtime_artifact_digest",
                "maintenance_authority_scope_digest",
            )
        },
        facet_set=RelevanceHostProjectionFacetSet.from_payload(payload["facet_set"]),
    )
    payload["maintenance_route_digest"] = route
    payload["target_generation"]["maintenance_route_digest"] = route
    return RelevanceHostProjectionJobMetadata.from_payload(payload)


class SQLiteCompatibleProjectionBaseTests(unittest.TestCase):
    setUp = coordination_fixture.SQLiteHostProjectionCoordinationTests.setUp
    tearDown = coordination_fixture.SQLiteHostProjectionCoordinationTests.tearDown
    _create = coordination_fixture.SQLiteHostProjectionCoordinationTests._create
    _acquire = coordination_fixture.SQLiteHostProjectionCoordinationTests._acquire
    _operate = coordination_fixture.SQLiteHostProjectionCoordinationTests._operate
    _promote = coordination_fixture.SQLiteHostProjectionCoordinationTests._promote

    def promoted(self, *, number=1, target=1, **changes):
        record = self._acquire(self._create(metadata(number, **changes), target=target))
        if target:
            record = self._operate(
                record,
                operation_id=str(uuid4()),
                kind=RelevanceHostProjectionOperationKind.APPLY,
                start=1,
                through=target,
                batch=digest("a"),
                indexed=target,
                coverage=RelevanceHostProjectionCoverageState.COMPLETE,
            )
        record = self._operate(
            record,
            operation_id=str(uuid4()),
            kind=RelevanceHostProjectionOperationKind.FINALIZE,
            start=target,
            through=target,
            batch=None,
            indexed=target,
            coverage=RelevanceHostProjectionCoverageState.COMPLETE,
        )
        return self._promote(record)

    def invalidate(self, record):
        return self.store.invalidate(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_lifecycle_state=record.lifecycle_state,
            expected_acquisition_generation=record.acquisition_generation,
            expected_checkpoint_revision=record.checkpoint.revision,
            expected_target_revision=record.checkpoint.target_revision,
            now=NOW,
        )

    def lookup(self, record, **changes):
        coordinates = {
            field: record.authorization.payload[field]
            for field in (
                "source_authority_id",
                "source_corpus_id",
                "source_plugin_id",
                "provider_id",
                "provider_plugin_id",
            )
        }
        return self.store.get_promoted_for_source(**(coordinates | changes))

    def test_cross_route_successor_retains_old_base_and_requires_seed_before_delta(self):
        old = self.promoted()
        base = old.as_promoted_base_generation()
        successor = self._acquire(
            self._create(metadata(2, base=base, runtime_character="6"), target=2)
        )
        self.assertNotEqual(successor.maintenance_route_digest, old.maintenance_route_digest)
        self.assertEqual(successor.base_generation, base)
        self.assertEqual(self.store.get(old.job_id), old)
        with self.assertRaisesRegex(RelevanceHostProjectionValidationError, "seed"):
            self._operate(
                successor,
                operation_id=str(uuid4()),
                kind=RelevanceHostProjectionOperationKind.APPLY,
                start=1,
                through=2,
                batch=digest("a"),
                indexed=2,
                coverage=RelevanceHostProjectionCoverageState.COMPLETE,
            )
        seeded = self._operate(
            successor,
            operation_id=str(uuid4()),
            kind=RelevanceHostProjectionOperationKind.SEED,
            start=0,
            through=1,
            batch=None,
            indexed=1,
            coverage=RelevanceHostProjectionCoverageState.LAGGING,
        )
        self.assertEqual(seeded.base_generation, base)
        self.assertEqual(seeded.checkpoint.indexed_through_revision, 1)
        self.assertEqual(self.store.get(old.job_id), old)

    def test_latest_promoted_lookup_is_exact_and_ignores_newer_nonpromoted_rows(self):
        old = self.promoted()
        latest = self.promoted(number=2, runtime_character="6")
        self.assertEqual(self.lookup(old), latest)
        active = self._create(metadata(3, runtime_character="7"), target=1)
        self.assertEqual(self.lookup(old), latest)
        self.invalidate(active)
        self.assertEqual(self.lookup(old), latest)
        self.assertEqual(
            self.store.get_latest_for_source_provider(
                **{
                    field: old.authorization.payload[field]
                    for field in (
                        "source_authority_id",
                        "source_corpus_id",
                        "source_plugin_id",
                        "provider_id",
                        "provider_plugin_id",
                    )
                }
            ).job_id,
            active.job_id,
        )
        for field in (
            "source_authority_id",
            "source_corpus_id",
            "source_plugin_id",
            "provider_id",
            "provider_plugin_id",
        ):
            with self.subTest(field=field):
                self.assertIsNone(self.lookup(old, **{field: "unrelated.identity"}))
        self.invalidate(latest)
        self.assertIsNone(self.lookup(old), "promotion retires its older source generations")

    def test_cross_route_base_cannot_cross_source_or_provider_identity(self):
        old = self.promoted()
        base = old.as_promoted_base_generation()
        for field in (
            "source_authority_id",
            "source_corpus_id",
            "provider_id",
            "provider_plugin_id",
        ):
            with (
                self.subTest(field=field),
                self.assertRaises(RelevanceHostProjectionValidationError),
            ):
                self._create(
                    _changed_coordinates(
                        metadata(2, base=base),
                        **{
                            field: "unrelated.identity",
                        },
                    ),
                    target=1,
                )
        with self.assertRaises(RelevanceHostProjectionValidationError):
            self._create(metadata(2, base=base, source_plugin_id="erp.records"), target=1)
        self.assertEqual(self.store.get(old.job_id), old)

    def test_facet_changes_and_forged_or_ahead_base_coordinates_are_rejected(self):
        old = self.promoted()
        base = old.as_promoted_base_generation()
        changed_facets = RelevanceHostProjectionFacetSet.from_declarations(
            source_plugin_id=old.facet_set.source_plugin_id,
            declarations=(RelevanceHostProjectionFacetDeclaration("crm.name", digest("f")),),
        )
        with self.assertRaises(RelevanceHostProjectionValidationError):
            self._create(
                _changed_coordinates(
                    metadata(2, base=base),
                    facet_set=to_json_compatible(changed_facets.payload),
                ),
                target=1,
            )
        for field in (
            "maintenance_route_digest",
            "target_generation_digest",
            "checkpoint_digest",
            "ranking_descriptor_digest",
            "provider_receipt_digest",
        ):
            with (
                self.subTest(field=field),
                self.assertRaises(RelevanceHostProjectionValidationError),
            ):
                forged = digest("e" if getattr(base, field) == digest("f") else "f")
                self._create(metadata(2, base=replace(base, **{field: forged})), target=1)
        with self.assertRaises(RelevanceHostProjectionValidationError):
            self._create(metadata(2, base=base), target=0)
        self.assertEqual(self.store.get(old.job_id), old)

    def test_invalidated_generation_cannot_be_a_promoted_base(self):
        old = self.promoted()
        base = old.as_promoted_base_generation()
        invalidated = self.invalidate(old)
        self.assertIsNone(self.lookup(old))
        with self.assertRaises(RelevanceHostProjectionValidationError):
            self._create(metadata(2, base=base, runtime_character="6"), target=1)
        self.assertEqual(self.store.get(old.job_id), invalidated)

    def test_sql_guard_independently_preserves_owner_and_base_coordinates(self):
        old = self.promoted()
        base = old.as_promoted_base_generation()
        for candidate in (
            metadata(2, base=base, source_plugin_id="erp.records"),
            metadata(2, base=base, provider_id="other.provider"),
            metadata(2, base=replace(base, checkpoint_digest=digest("f"))),
        ):
            with (
                self.subTest(candidate=candidate),
                patch.object(self.store, "_require_matching_base"),
                self.assertRaises(RelevanceHostProjectionValidationError),
            ):
                self._create(candidate, target=1)
        self.assertEqual(self.store.get(old.job_id), old)

    def test_new_route_cannot_allocate_a_lower_source_provider_generation(self):
        old = self.promoted(number=3)
        with self.assertRaises(RelevanceHostProjectionValidationError):
            self._create(metadata(2, runtime_character="6"), target=1)
        self.assertEqual(self.lookup(old), old)
