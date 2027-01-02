"""Local operator revocation of a restored text grant held by a compatible promotion."""

import asyncio
from dataclasses import asdict, dataclass

from branespace.app.services.extensions.runtime import (
    load_and_mount_plugin_runtime,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.governance.permissions.storage import runtime_authority_transaction
from branespace.app.services.models.embedding import authority_commands as authority
from branespace.app.services.models.embedding.dtos import ModelEmbeddingAuthorityCommandResult
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.models.model_embedding_authority import ModelEmbeddingAuthorityScope
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService

from ..maintenance.authorization_ceremony import _configuration_state
from ..maintenance.contracts import RelevanceEmbeddingPermission, matches_promoted_vector_generation
from ..query.authorization import RelevanceGrantState, retained_grant_for_revoke
from ..sources.compatibility import read_promoted_maintenance_scope
from .production import _ProductionRelevanceResolver


@dataclass(frozen=True, repr=False)
class _Review:
    permission: RelevanceEmbeddingPermission
    grant: ScopedPermissionGrant
    occurrence: RelevanceGrantState
    configuration: tuple


def _require(condition):
    if not condition:
        raise authority.ModelEmbeddingAuthorityCommandError(
            authority.AUTHORITY_REVOKE_FAILED_REASON
        )


def _inspect(owner, source, target):
    (route,) = owner.inspect(source_plugin_ids=frozenset({source})).routes
    permission = route.embedding_permission
    _require(
        route.source_plugin_id == source
        and permission is not None
        and type(permission.authority_scope) is ModelEmbeddingAuthorityScope
        and permission.compatible_promoted_generation is not None
    )
    scope = permission.authority_scope
    payload = scope.payload
    _require(
        target
        == (
            permission.caller_plugin_id,
            payload["provider"]["provider_id"],
            payload["model"]["model_id"],
        )
    )
    grant = ScopedPermissionGrant(
        permission.caller_plugin_id,
        MODEL_EMBED_CAPABILITY_NAME,
        MODEL_EMBED_REQUIRED_RISK_CLASS,
        scope.schema_id,
        scope.digest,
    )
    state = retained_grant_for_revoke(
        history=owner._storage.history, read=owner.read_grant_state, grant=grant, scope=scope
    )
    _require(state is not None)
    return _Review(permission, grant, state, owner.configuration_state(route))


def _require_promotion(owner, storage, home, source, permission):
    # Reacquire the latest promotion across routes using host facts only.
    sources, records = owner._planner.source_catalogs(storage=storage)
    (selected,) = (s for s in sources if s.source_plugin_id == source)
    _, sealed, _, _, promoted, _ = owner._planner._authorization_inputs(
        source=selected, records=records.get(source, ()), generation=None, storage=storage
    )
    _require(
        sealed.provider.provider_plugin_id == permission.caller_plugin_id
        and matches_promoted_vector_generation(
            promoted,
            base_generation=permission.compatible_promoted_generation,
            vector_space_digest=permission.authority_scope.payload["vector_space"]["digest"],
        )
        and read_promoted_maintenance_scope(
            app_home=home, promoted_record=promoted, storage=storage
        )
        is not None
    )


def _apply(owner, review, *, home, source, runtime, storage_provider, actor_id):
    with runtime_authority_transaction(
        home=home, runtime_loading_result=runtime, storage_provider=storage_provider
    ) as (session, transaction):
        storage = owner._storage.bind_session(session, scope=transaction)
        changes = session.preparation_changes.read(
            cursor=runtime._publication_metadata.cursor, scope=transaction
        )
        ids, expected = review.configuration
        _require(
            storage.source.history == owner._storage.history
            and storage.source.principal == owner._storage.principal
            and not changes.invalidate_all
            and not changes.changed_keys
            and _configuration_state(storage, ids) == expected
        )
        _require_promotion(owner, storage, home, source, review.permission)
        key = asdict(review.grant)
        # Exact pre-restore occurrence only. A concurrent renewal must survive.
        _require(storage.grants.get_current_with_event_revision(**key) == review.occurrence)
        result = ScopedPermissionGrantService(
            grants=storage.grants,
            events=session.events,
            transactions=session.transactions,
        ).revoke_in_current_transaction(scope=transaction, actor_id=actor_id, **key)
        record, revision = storage.grants.get_current_with_event_revision(**key)
        _require(
            result.grant_found
            and not result.already_revoked
            and record is not None
            and record == result.record
            and record.status is ScopedPermissionGrantStatus.REVOKED
            and type(revision) is int
            and revision > storage.source.history.transition_sequence
        )
        storage.source._require_current(transaction)


def revoke_restored_index_embedding(
    *,
    home,
    storage_provider,
    caller_plugin_id,
    provider_id,
    model_id,
    command_origin,
    plugin_source_roots,
    actor_id,
    source_plugin_id,
    confirm,
) -> ModelEmbeddingAuthorityCommandResult:
    """Re-derive a reviewed scope from an unstarted local runtime. Never fall back to native."""
    authority.require_model_embedding_authority_command_allowed(
        authority.MODEL_EMBEDDING_AUTHORITY_REVOKE_COMMAND, command_origin, actor_id
    )
    _require(storage_provider is not None and source_plugin_id and callable(confirm))
    home = resolve_home(home)
    roots = tuple(plugin_source_roots)
    target = caller_plugin_id, provider_id, model_id
    may_have_committed = False
    try:
        mounted = load_and_mount_plugin_runtime(
            home=home, plugin_source_roots=roots, storage_provider=storage_provider
        )
        try:
            runtime = mounted.loading_result
            _require(
                runtime_admission_unavailable_reason(runtime, caller_plugin_id=caller_plugin_id)
                is None
            )
            resolver = _ProductionRelevanceResolver(
                app_home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted,
                vault=None,
                review_target=target,
            )
            owner = resolver.maintenance_ceremony()
            _require(owner._storage.history.transition_sequence is not None)
            prior = _inspect(owner, source_plugin_id, target)
            scope = prior.permission.authority_scope
            payload = scope.payload
            provider = payload["provider"]
            (descriptor,) = (
                d
                for d in runtime.active_capabilities.descriptors_for(MODEL_EMBED_CAPABILITY_NAME)
                if d.provider_id == provider_id
                and d.provider_plugin_id == provider["provider_plugin_id"]
            )
            _require(descriptor.risk_class is MODEL_EMBED_REQUIRED_RISK_CLASS)
            details = {
                "workspace": str(home),
                "source_plugin_id": source_plugin_id,
                "caller_plugin_id": caller_plugin_id,
                "provider_id": provider_id,
                "provider_plugin_id": descriptor.provider_plugin_id,
                "model_id": model_id,
                "data_egress_class": payload["data_egress"]["class"],
                "connection_type_id": payload["connection"]["connection_type_id"],
                "vector_space_digest": payload["vector_space"]["digest"],
                "authority_scope_digest": scope.digest,
                "event_revision": prior.occurrence[1],
            }
            _require(confirm(details) is True)
            current = _inspect(owner, source_plugin_id, target)
            _require(current == prior and mounted.loading_result is runtime)
            _apply(
                owner,
                current,
                home=home,
                source=source_plugin_id,
                runtime=runtime,
                storage_provider=storage_provider,
                actor_id=actor_id,
            )
            may_have_committed = True
        except TransactionOutcomeUnknownError:
            # A second failure during cleanup must preserve the uncertainty.
            may_have_committed = True
            raise
        finally:
            asyncio.run(mounted.stop())
    except Exception as exc:
        if may_have_committed:
            raise authority.ModelEmbeddingAuthorityOutcomeUnknown(
                authority.AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON
            ) from exc
        raise authority.ModelEmbeddingAuthorityCommandError(
            authority.AUTHORITY_REVOKE_FAILED_REASON
        ) from exc
    return ModelEmbeddingAuthorityCommandResult(
        app_home=home,
        operation="revoke",
        caller_plugin_id=caller_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        risk_class=descriptor.risk_class.value,
        provider_id=provider_id,
        provider_plugin_id=descriptor.provider_plugin_id,
        provider_class=provider["provider_class"],
        model_id=model_id,
        data_egress_class=payload["data_egress"]["class"],
        connection_type_id=payload["connection"]["connection_type_id"],
        vector_space_schema_id=payload["vector_space"]["schema_id"],
        vector_space_digest=payload["vector_space"]["digest"],
        authority_scope_schema_id=scope.schema_id,
        authority_scope_digest=scope.digest,
        status=ScopedPermissionGrantStatus.REVOKED.value,
        grant_found=True,
    )
