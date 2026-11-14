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
from branespace.kernel.domain.domain_records.projections import DomainRecordLifecycleState
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
)
from branespace.kernel.domain.relevance.message_source import (
    MESSAGE_SOURCE_AUTHORITY_ID,
    MESSAGE_SOURCE_CORPUS_ID,
    MESSAGE_SOURCE_PLUGIN_ID,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RelevanceQueryRequest,
    RelevanceQueryResponse,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)

from .message_images import generated_image_position, require_message_image_evidence
from .routes import ActivatedRelevanceSource
from .storage import (
    RelevanceSourceStorage,
    relevance_source_read,
    relevance_source_storage,
    require_relevance_storage_provider,
)


def is_message_source(source: ActivatedRelevanceSource) -> bool:
    return source.source_plugin_id == MESSAGE_SOURCE_PLUGIN_ID


def resolve_canonical_source_authority(
    *,
    app_home: Path,
    source: ActivatedRelevanceSource,
    records: tuple[ActivatedDomainRecordType, ...],
    storage_session=None,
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
    return resolve_domain_record_authority(
        app_home=app_home, activated=activated, storage_session=storage_session
    )


def canonical_source_identity(source: ActivatedRelevanceSource) -> tuple[str, str]:
    if is_message_source(source):
        return MESSAGE_SOURCE_AUTHORITY_ID, MESSAGE_SOURCE_CORPUS_ID
    return "kernel.domain_records/core_local", "kernel.domain_records"


def canonical_source_corpus_revision(
    record: RelevanceHostProjectionCoordinationRecord,
    *,
    storage: RelevanceSourceStorage,
) -> int:
    """Read the exact admitted host source's corpus revision, never event sequence."""
    payload = record.authorization.payload
    source = (payload["source_authority_id"], payload["source_corpus_id"])
    if source == (MESSAGE_SOURCE_AUTHORITY_ID, MESSAGE_SOURCE_CORPUS_ID):
        corpus_revision, _event_sequence = storage.messages.current_revision()
    elif source == ("kernel.domain_records/core_local", "kernel.domain_records"):
        corpus_revision, _event_sequence = storage.domain_records.corpus_revision()
    else:
        raise ValueError("indexing source is not owned by this maintenance host")
    if type(corpus_revision) is not int or corpus_revision < 0:
        raise ValueError("indexing source revision is invalid")
    return corpus_revision


def canonical_claims_are_current(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    source: ActivatedRelevanceSource,
    request: RelevanceQueryRequest,
    response: RelevanceQueryResponse,
    storage_provider,
    expected_history=None,
    source_storage=None,
) -> bool:
    def matches(owner):
        if is_message_source(source):
            return _current_message_claims_match(owner, request, response, source)
        return _record_claims_match(
            owner,
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            source=source,
            request=request,
            response=response,
        )

    try:
        provider = require_relevance_storage_provider(storage_provider)
        if source_storage is not None:
            if source_storage.history != expected_history:
                return False
            return matches(source_storage)
        if (
            expected_history is not None
            and expected_history.history_id == expected_history.identity.history_id
        ):
            with relevance_source_read(
                provider=provider, expected_history=expected_history
            ) as owner:
                return matches(owner)
        with relevance_source_storage(
            provider=provider, readonly=True, expected_history=expected_history
        ) as owner:
            return matches(owner)
    except Exception:
        return False


def _record_claims_match(owner, *, app_home, plugin_source_roots, source, request, response):
    with owner.snapshot():
        owner.require_owned_conversation(request.payload["focus"]["conversation_brane_id"])
        records = {
            item.declaration.stable_brane_type: item
            for item in list_activated_domain_record_types(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                storage_session=owner.session,
            )
            if item.declaring_plugin_id == source.source_plugin_id
        }
        selected = []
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
                selector = (
                    source.source_plugin_id,
                    activated.declaration.record_type_id,
                    reference["brane_id"],
                )
                selected.append((selector, activated, reference))
        current_rows = owner.current_record_rows(value[0] for value in selected)
        for selector, activated, reference in selected:
            current = current_rows[selector]
            if current is None or (
                reference["authority_id"] != source.source_plugin_id + "/local"
                or current.declaration_digest != activated.declaration_digest
                or current.lifecycle_state is not DomainRecordLifecycleState.ACTIVE
                or current.current_version_brane_id != reference["version_brane_id"]
                or current.stable_brane_type != reference["brane_type_id"]
                or current.version_brane_type != reference["version_brane_type_id"]
            ):
                return False
        return True


def _message_claims_match(owner, request, response, source):
    focus = request.payload["focus"]["conversation_brane_id"]
    with owner.snapshot():
        owner.require_owned_conversation(focus)
        for claim in response.claims:
            message = owner.messages.get(claim["target"]["brane_id"])
            anchor = owner.messages.get(claim.get("context_match", {}).get("brane_id", ""))
            if not _message_claim_matches(message, anchor, focus, claim):
                return False
            owner.require_owned_conversation(message.conversation_id)
            _require_message_claim_material(owner, source, message, claim)
        return True


def _require_message_claim_material(owner, source, message, claim):
    if claim["facet"]["facet_id"] != "message.text":
        require_message_image_evidence(
            owner,
            source=message,
            facet=claim["facet"],
            evidence=claim["evidence"],
            source_plugin_id=source.source_plugin_id,
            semantic_facets=source.semantic_facets,
        )


def _message_claim_matches(message, anchor, focus, claim):
    return not (
        message is None
        or not message.eligible
        or message.conversation_id == focus
        or claim["target"] != message.reference
        or claim["presentable_parent"] != message.reference
        or claim["source_lineage"]
        or anchor is None
        or not anchor.eligible
        or anchor.conversation_id != focus
        or claim.get("context_match") != anchor.reference
    )


def _current_message_claims_match(owner, request, response, source):
    return _message_claims_match_set(owner, request, response, source)


def _message_claims_match_set(owner, request, response, source):
    """Candidate exact-set acquisition in the original canonical release snapshot."""
    from ..persistence.query_reads import query_message_facts

    if owner.history.history_id != owner.history.identity.history_id:
        return _message_claims_match(owner, request, response, source)
    focus = request.payload["focus"]["conversation_brane_id"]
    ids = tuple(
        identity
        for claim in response.claims
        for identity in (
            claim["target"]["brane_id"],
            claim.get("context_match", {}).get("brane_id", ""),
        )
    )
    with owner.snapshot():
        facts = query_message_facts(owner, focus_conversation_id=focus, message_ids=ids)
        messages = {message.message_id: message for message in facts.messages}
        conversations = {value.resource_id for value in facts.conversations}
        if focus not in conversations:
            return False
        for claim in response.claims:
            message = messages.get(claim["target"]["brane_id"])
            anchor = messages.get(claim.get("context_match", {}).get("brane_id", ""))
            if (
                not _message_claim_matches(message, anchor, focus, claim)
                or message.conversation_id not in conversations
            ):
                return False
            _require_message_claim_material(owner, source, message, claim)
        return True
