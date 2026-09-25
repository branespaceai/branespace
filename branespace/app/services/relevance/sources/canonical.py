"""Composition of the two canonical Core-owned relevance source adapters.

This dispatches storage ownership, never similarity or ranking policy. Sources
owned by plugins continue to use their declared authority-local contracts.
"""

from pathlib import Path

from branespace.app.services.extensions.domain_records.authority import (
    ResolvedDomainRecordAuthority,
    resolve_domain_record_authority,
)
from branespace.app.services.extensions.domain_records.catalog import (
    ActivatedDomainRecordType,
    list_activated_domain_record_types,
)
from branespace.data_layer.sqlite.database.manager import DatabaseConnection, DatabaseSessionFactory
from branespace.data_layer.sqlite.extensions.domain_records.store import (
    DomainRecordLifecycleState,
    SQLiteDomainRecordProjectionStore,
)
from branespace.data_layer.sqlite.relevance.projections.domain_record_changes import (
    SQLiteDomainRecordRelevanceChangeStore,
)
from branespace.data_layer.sqlite.relevance.projections.message_source import (
    MESSAGE_SOURCE_AUTHORITY_ID,
    MESSAGE_SOURCE_CORPUS_ID,
    MESSAGE_SOURCE_PLUGIN_ID,
    SQLiteMessageRelevanceSource,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RelevanceQueryRequest,
    RelevanceQueryResponse,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)

from .message_images import generated_image_position
from .routes import ActivatedRelevanceSource


def is_message_source(source: ActivatedRelevanceSource) -> bool:
    return source.source_plugin_id == MESSAGE_SOURCE_PLUGIN_ID


def resolve_canonical_source_authority(
    *,
    app_home: Path,
    source: ActivatedRelevanceSource,
    records: tuple[ActivatedDomainRecordType, ...],
) -> ResolvedDomainRecordAuthority:
    if is_message_source(source):
        if (
            records
            or source.authority is not None
            or not source.semantic_facets
            or any(
                facet.stable_brane_type != "core.message"
                or facet.version_brane_type != "core.message"
                or facet.has_version_relation_type is not None
                or (facet.material_selector != "/text" and generated_image_position(facet) is None)
                for facet in source.semantic_facets
            )
        ):
            raise ValueError("canonical message source declaration is unavailable")
        return ResolvedDomainRecordAuthority(
            DomainRecordAuthorityModeDeclaration(
                id="local", kind=DomainRecordAuthorityKind.CORE_LOCAL
            ),
            settings_revision=None,
        )
    if not records:
        raise ValueError("canonical source adapter is unavailable")
    activated = records[0]
    if any(
        record.authority != activated.authority
        or record.plugin_version != source.source_plugin_version
        or record.manifest_digest != source.source_manifest_digest
        or record.runtime_artifact_revision != source.source_runtime_artifact_revision
        for record in records
    ):
        raise ValueError("canonical source declaration changed")
    return resolve_domain_record_authority(app_home=app_home, activated=activated)


def canonical_source_identity(source: ActivatedRelevanceSource) -> tuple[str, str]:
    if is_message_source(source):
        return MESSAGE_SOURCE_AUTHORITY_ID, MESSAGE_SOURCE_CORPUS_ID
    return "kernel.domain_records/core_local", "kernel.domain_records"


def canonical_source_changes(connection: DatabaseConnection, source: ActivatedRelevanceSource):
    if is_message_source(source):
        return SQLiteMessageRelevanceSource(connection)
    return SQLiteDomainRecordRelevanceChangeStore(connection)


def canonical_source_revision(connection: DatabaseConnection, source: ActivatedRelevanceSource):
    if is_message_source(source):
        return SQLiteMessageRelevanceSource(connection).current_revision()
    return SQLiteDomainRecordProjectionStore(connection).corpus_revision()


def canonical_growth_preserves_material(
    connection: DatabaseConnection,
    source: ActivatedRelevanceSource,
    *,
    after_revision: int,
    minimum_revision: int,
) -> bool:
    """Only the immutable message owner can currently prove append-only growth."""
    return is_message_source(source) and SQLiteMessageRelevanceSource(
        connection
    ).growth_preserves_messages(after_revision=after_revision, minimum_revision=minimum_revision)


def canonical_source_corpus_revision(
    connection: DatabaseConnection, record: RelevanceHostProjectionCoordinationRecord
) -> int:
    """Read the exact admitted host source's corpus revision, never event sequence."""
    payload = record.authorization.payload
    source = (payload["source_authority_id"], payload["source_corpus_id"])
    if source == (MESSAGE_SOURCE_AUTHORITY_ID, MESSAGE_SOURCE_CORPUS_ID):
        corpus_revision, _event_sequence = SQLiteMessageRelevanceSource(
            connection
        ).current_revision()
    elif source == ("kernel.domain_records/core_local", "kernel.domain_records"):
        corpus_revision, _event_sequence = SQLiteDomainRecordProjectionStore(
            connection
        ).corpus_revision()
    else:
        raise ValueError("indexing source is not owned by this maintenance host")
    if type(corpus_revision) is not int or corpus_revision < 0:
        raise ValueError("indexing source revision is invalid")
    return corpus_revision


def canonical_claims_are_current(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    database_sessions: DatabaseSessionFactory,
    source: ActivatedRelevanceSource,
    request: RelevanceQueryRequest,
    response: RelevanceQueryResponse,
) -> bool:
    if is_message_source(source):
        try:
            with database_sessions.readonly() as connection:
                source = SQLiteMessageRelevanceSource(connection)
                for claim in response.claims:
                    message = source.get(claim["target"]["brane_id"])
                    anchor = source.get(claim.get("context_match", {}).get("brane_id", ""))
                    if (
                        message is None
                        or not message.eligible
                        or message.conversation_id
                        == request.payload["focus"]["conversation_brane_id"]
                        or claim["target"] != message.reference
                        or claim["presentable_parent"] != message.reference
                        or claim["source_lineage"]
                        or anchor is None
                        or not anchor.eligible
                        or anchor.conversation_id
                        != request.payload["focus"]["conversation_brane_id"]
                        or claim.get("context_match") != anchor.reference
                    ):
                        return False
            return True
        except Exception:
            return False
    del request
    try:
        records = {
            item.declaration.stable_brane_type: item
            for item in list_activated_domain_record_types(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
            )
            if item.declaring_plugin_id == source.source_plugin_id
        }
        with database_sessions.readonly() as connection:
            store = SQLiteDomainRecordProjectionStore(connection)
            for claim in response.claims:
                references = (
                    claim["target"],
                    claim["presentable_parent"],
                    *(item["source"] for item in claim["source_lineage"]),
                )
                for reference in references:
                    activated = records.get(reference["brane_type_id"])
                    if activated is None:
                        return False
                    current = store.get(
                        declaring_plugin_id=source.source_plugin_id,
                        record_type_id=activated.declaration.record_type_id,
                        record_id=reference["brane_id"],
                    )
                    if current is None or (
                        current.lifecycle_state is not DomainRecordLifecycleState.ACTIVE
                        or current.current_version_brane_id != reference["version_brane_id"]
                        or current.stable_brane_type != reference["brane_type_id"]
                        or current.version_brane_type != reference["version_brane_type_id"]
                    ):
                        return False
        return True
    except Exception:
        return False
