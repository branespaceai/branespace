"""Persistence captured by the published runtime for one bound embedding child."""

from contextlib import contextmanager
from pathlib import Path

from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission

from .bound_types import _CurrentEmbeddingChildState, _PresealedModelEmbeddingChild


def embedding_storage_binding(home, runtime_snapshot):
    if not isinstance(runtime_snapshot, PluginRuntimeLoadingResult):
        raise ValueError("Embedding runtime is unavailable.")
    publication = runtime_snapshot._publication_metadata
    if (
        publication is None
        or publication.home != resolve_home(home)
        or publication.storage_provider is None
        or type(publication.history) is not CoreHistoryAdmission
    ):
        raise ValueError("Embedding runtime storage identity is unavailable.")
    return publication.storage_provider, publication.history


@contextmanager
def embedding_fact_storage(home, runtime_snapshot, *, wait_for_locks=True):
    provider, history = embedding_storage_binding(home, runtime_snapshot)
    with provider.session(wait_for_locks=wait_for_locks) as session:

        def require_current(scope=None):
            if scope is not None:
                session.require_participants(scope)
            session.history.require_current(history, scope=scope)

        yield session, require_current


def read_exact_embedding_grant(*, app_home, caller_plugin_id, scope, runtime_snapshot):
    provider, history = embedding_storage_binding(app_home, runtime_snapshot)
    with provider.session(readonly=True) as session, session.read_snapshot():
        # The bound executor validates its exact route before/after this read.
        # Pin fresh grants to its history, independently of other plugin lanes.
        session.require_coherent_read()
        session.history.require_current(history)
        record, _revision = session.scoped_permissions.get_current_with_event_revision(
            caller_plugin_id=caller_plugin_id,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
        )
    return record


def record_bound_embedding_trace(prepared, result):
    """Optional trace metadata uses the same custody as the mandatory child facts."""
    from branespace.app.services.governance.capabilities.invocation_traces.commands import (
        trace_payload_from_result,
    )
    from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
        CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
        CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    )

    if result.capability_name != MODEL_EMBED_CAPABILITY_NAME or result.request_envelope is None:
        raise ValueError("Bound embedding trace authority is unavailable.")
    with (
        embedding_fact_storage(
            result.app_home, prepared.runtime_loading_result, wait_for_locks=False
        ) as (session, require_current),
        session.transaction() as scope,
    ):
        require_current(scope)
        session.events.append(
            event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            actor_id=result.caller_plugin_id,
            source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            payload=trace_payload_from_result(result),
        )
        require_current(scope)


def _exact_grant_state(
    *,
    app_home: Path,
    child: _PresealedModelEmbeddingChild,
    runtime_snapshot: PluginRuntimeLoadingResult,
) -> _CurrentEmbeddingChildState:
    try:
        record = read_exact_embedding_grant(
            app_home=app_home,
            caller_plugin_id=child.binding.caller_plugin_id,
            scope=child.authority_scope,
            runtime_snapshot=runtime_snapshot,
        )
    except Exception:
        return _CurrentEmbeddingChildState.UNAVAILABLE
    if record is None or (
        type(record) is ScopedPermissionGrantRecord
        and record.status is ScopedPermissionGrantStatus.REVOKED
    ):
        return _CurrentEmbeddingChildState.DENIED
    if (
        type(record) is not ScopedPermissionGrantRecord
        or record.caller_plugin_id != child.binding.caller_plugin_id
        or record.capability_name != MODEL_EMBED_CAPABILITY_NAME
        or record.risk_class is not MODEL_EMBED_REQUIRED_RISK_CLASS
        or record.authority_scope_schema_id != child.authority_scope.schema_id
        or record.authority_scope_digest != child.authority_scope.digest
        or record.authority_scope != child.authority_scope.payload
        or record.status is not ScopedPermissionGrantStatus.ACTIVE
    ):
        return _CurrentEmbeddingChildState.UNAVAILABLE
    return _CurrentEmbeddingChildState.READY
