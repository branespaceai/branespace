"""Distinguish a missing model grant from unavailable relevance infrastructure."""

from contextlib import nullcontext

from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.models.model_embedding_authority import ModelEmbeddingAuthorityScope

from ..maintenance.contracts import RelevanceEmbeddingPermission, RelevanceEmbeddingPermissionNeeded


def require_embedding_grant(
    *,
    caller_plugin_id: str,
    authority_scope: ModelEmbeddingAuthorityScope,
    binding_digest: str,
    compatible_promoted_generation=None,
    storage,
    selected=None,
) -> None:
    grant = ScopedPermissionGrant(
        caller_plugin_id=caller_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
        authority_scope_schema_id=authority_scope.schema_id,
        authority_scope_digest=authority_scope.digest,
    )
    with storage.read() if selected is None else nullcontext(selected) as session:
        record = session.permission_record(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
            authority_scope_schema_id=grant.authority_scope_schema_id,
            authority_scope_digest=grant.authority_scope_digest,
        )
    return require_embedding_grant_record(
        record=record,
        grant=grant,
        authority_scope=authority_scope,
        binding_digest=binding_digest,
        compatible_promoted_generation=compatible_promoted_generation,
    )


def require_embedding_grant_record(
    *,
    record,
    grant,
    authority_scope,
    binding_digest,
    compatible_promoted_generation=None,
):
    """Apply the same policy to exact raw facts acquired by a closed owner."""
    caller_plugin_id = grant.caller_plugin_id
    if record is not None:
        if (
            type(record) is not ScopedPermissionGrantRecord
            or record.caller_plugin_id != grant.caller_plugin_id
            or record.capability_name != grant.capability_name
            or record.risk_class != grant.risk_class
            or record.authority_scope_schema_id != grant.authority_scope_schema_id
            or record.authority_scope_digest != grant.authority_scope_digest
            or record.authority_scope != authority_scope.payload
        ):
            raise ValueError
        if record.status is ScopedPermissionGrantStatus.ACTIVE:
            return
    raise RelevanceEmbeddingPermissionNeeded(
        RelevanceEmbeddingPermission(
            caller_plugin_id, authority_scope, binding_digest, compatible_promoted_generation
        )
    )
