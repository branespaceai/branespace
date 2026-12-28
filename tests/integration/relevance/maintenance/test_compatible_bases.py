"""Durable base admission keeps lineage exact across proved release changes."""

import unittest
from uuid import uuid4

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionCoverageState,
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

    def test_invalidated_generation_cannot_be_a_promoted_base(self):
        old = self.promoted()
        base = old.as_promoted_base_generation()
        invalidated = self.invalidate(old)
        self.assertIsNone(self.lookup(old))
        with self.assertRaises(RelevanceHostProjectionValidationError):
            self._create(metadata(2, base=base, runtime_character="6"), target=1)
        self.assertEqual(self.store.get(old.job_id), invalidated)
