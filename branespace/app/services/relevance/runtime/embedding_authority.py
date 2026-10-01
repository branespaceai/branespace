"""Distinguish a missing model grant from unavailable relevance infrastructure."""

from pathlib import Path

from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    read_scoped_permission_grant_snapshot,
)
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
    app_home: Path,
    caller_plugin_id: str,
    authority_scope: ModelEmbeddingAuthorityScope,
    binding_digest: str,
    compatible_promoted_generation=None,
) -> None:
    grant = ScopedPermissionGrant(
        caller_plugin_id=caller_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
        authority_scope_schema_id=authority_scope.schema_id,
        authority_scope_digest=authority_scope.digest,
    )
    records = read_scoped_permission_grant_snapshot(database_path(app_home), grants=(grant,))
    if len(records) != 1:
        raise ValueError
    record = records[0]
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
