"""Validate a bounded operational receipt against current private artifact truth."""

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.domain.substrate.objects import ObjectId

from .graph import require_owned_artifact_version
from .publication import CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE


def require_completed_import(provider, *, home, observed, content_object_id, content_size_bytes):
    # ADR-040 owns the command/result association as bounded operational state.
    # It is not a new canonical command ledger or a response replay promise.
    with provider.session(readonly=True) as session, session.read_snapshot():
        current = session.idempotency.get(
            scope=observed.scope, idempotency_key=observed.idempotency_key
        )
        if current != observed or not observed.invocation_id:
            raise ResourceAuthorityError("Artifact import receipt changed.")
        identity = session.local_identity.read()
        if identity is None:
            raise ResourceAuthorityError("Artifact import identity is unavailable.")
        principal_scope = PrincipalScope(identity.principal_id, identity.private_space_id)
        session.ownership.require_private_scope(principal_scope)
        if session.ownership.get_owned(observed.invocation_id, principal_scope) is None:
            raise ResourceAuthorityError("Artifact import result is unavailable.")
        versions = session.relations.list_relations_for_target_by_types(
            target_type="brane",
            target_id=observed.invocation_id,
            relation_types=(CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,),
            limit=2,
        )
        if len(versions) != 1 or len(versions[0].participants) != 2:
            raise ResourceAuthorityError("Artifact import version is unavailable.")
        require_owned_artifact_version(
            session,
            principal_scope,
            artifact_id=observed.invocation_id,
            version_id=versions[0].participants[1].target_id,
            content_object_id=content_object_id,
        )
        metadata = LocalObjectStore(root=home / "objects").inspect_metadata(
            ObjectId(content_object_id)
        )
        if metadata.size_bytes != content_size_bytes:
            raise ResourceAuthorityError("Artifact import content is unavailable.")
