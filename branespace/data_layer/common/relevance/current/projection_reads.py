"""Route and source lookups using the selected store's native queries."""

from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)


def get_build_for_route(
    self, maintenance_route_digest: str
) -> RelevanceHostProjectionCoordinationRecord | None:
    return self._projection_operations().get_route_record(
        self._connection,
        maintenance_route_digest,
        states=("active", "promotion_reserved", "outcome_unknown"),
    )


def get_build_for_source(
    self, *, source_authority_id: str, source_corpus_id: str, source_plugin_id: str
) -> RelevanceHostProjectionCoordinationRecord | None:
    return self._projection_operations().get_source_build(
        self._connection,
        source_authority_id=source_authority_id,
        source_corpus_id=source_corpus_id,
        source_plugin_id=source_plugin_id,
        states=("active", "promotion_reserved", "outcome_unknown"),
    )


def get_outcome_unknown_for_source(
    self, *, source_authority_id: str, source_corpus_id: str, source_plugin_id: str
) -> RelevanceHostProjectionCoordinationRecord | None:
    return self._projection_operations().get_source_build(
        self._connection,
        source_authority_id=source_authority_id,
        source_corpus_id=source_corpus_id,
        source_plugin_id=source_plugin_id,
        states=("outcome_unknown",),
    )


def get_latest_for_route(
    self, maintenance_route_digest: str
) -> RelevanceHostProjectionCoordinationRecord | None:
    return self._projection_operations().get_latest_route_generation(
        self._connection, maintenance_route_digest=maintenance_route_digest
    )


def get_latest_for_source(
    self,
    *,
    source_plugin_id: str,
    source_authority_id: str | None = None,
    source_corpus_id: str | None = None,
) -> RelevanceHostProjectionCoordinationRecord | None:
    return self._projection_operations().get_latest_source_generation(
        self._connection,
        source_plugin_id=source_plugin_id,
        source_authority_id=source_authority_id,
        source_corpus_id=source_corpus_id,
    )


def get_latest_for_source_provider(
    self,
    *,
    source_authority_id: str,
    source_corpus_id: str,
    source_plugin_id: str,
    provider_id: str,
    provider_plugin_id: str,
) -> RelevanceHostProjectionCoordinationRecord | None:
    return self._projection_operations().get_latest_source_provider_generation(
        self._connection,
        source_authority_id=source_authority_id,
        source_corpus_id=source_corpus_id,
        source_plugin_id=source_plugin_id,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
    )


def get_promoted_for_route(
    self, maintenance_route_digest: str
) -> RelevanceHostProjectionCoordinationRecord | None:
    return self._projection_operations().get_route_record(
        self._connection, maintenance_route_digest, states=("promoted",)
    )


def get_promoted_for_source(
    self,
    *,
    source_authority_id: str,
    source_corpus_id: str,
    source_plugin_id: str,
    provider_id: str,
    provider_plugin_id: str,
) -> RelevanceHostProjectionCoordinationRecord | None:
    return self._projection_bases().get_promoted_source_generation(
        self._connection,
        source_authority_id=source_authority_id,
        source_corpus_id=source_corpus_id,
        source_plugin_id=source_plugin_id,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
    )
