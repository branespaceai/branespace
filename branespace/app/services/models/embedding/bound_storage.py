"""Persistence captured by the published runtime for one bound embedding child."""

from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack, nullcontext
from dataclasses import dataclass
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
from branespace.kernel.services.permissions.scoped_grants import effective_scoped_grant

from .bound_types import (
    _CurrentEmbeddingChild,
    _CurrentEmbeddingChildState,
    _PresealedModelEmbeddingChild,
)


def revalidate_owned_embedding_inputs(*, home, roots, child, previous, parent, mounted):
    """One owned observation supplies route, metadata and exact child authority.

    Model metadata was resolved and sealed by this invocation before its started
    fact. Retain that definition, as other scoped embedding owners already do;
    re-read its publication and permissions together at each dispatch boundary.
    No metadata callback, credential access or model call runs in this snapshot.
    """
    from .bindings import (
        _ProfileScopedModelEmbeddingBindingCurrentness,
        _revalidate_profile_scoped_model_embedding_operation_binding,
    )

    try:
        seal, runtime = previous._binding_seal, previous.runtime
        if (
            type(seal) is not _ProfileScopedModelEmbeddingBindingCurrentness
            or previous._child is not child
            or seal.binding != child.binding
            or parent is not None
            and type(parent) is not _EmbeddingParentRead
            or seal._route._publication is None
            or seal._route._metadata_observation.cursor is None
            or (
                mounted is not None
                and mounted.loading_result_for_host(app_home=home, source_roots=roots)
                is not runtime
            )
        ):
            raise ValueError("Embedding input owner changed.")
        preparation = None if parent is None else parent.prepare()
        if preparation is not None:
            return _CurrentEmbeddingChild(
                _CurrentEmbeddingChildState.DENIED
                if preparation == "authority_denied"
                else _CurrentEmbeddingChildState.UNAVAILABLE
            )
        with (
            seal._route._publication._currentness_read_scope(),
            ExitStack() as read,
        ):
            if parent is None:
                provider, history = embedding_storage_binding(home, runtime)
                owner = read.enter_context(
                    provider.phase_session(
                        readonly=True,
                        expected_history=history,
                    )
                )
                session, observed = read.enter_context(owner.admitted_read())
                if observed != history:
                    raise ValueError("Embedding history changed.")
                state = None
            else:
                session, state = read.enter_context(parent.acquire())
            _revalidate_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=roots,
                runtime_snapshot=runtime,
                seal=seal,
                storage_session=session,
            )
            seal._route._metadata_observation.require_current(session, seal._route)
            result = (
                _exact_grant_state(
                    app_home=home, child=child, runtime_snapshot=runtime, _session=session
                )
                if state is None
                else _CurrentEmbeddingChildState.DENIED
                if state == "authority_denied"
                else _CurrentEmbeddingChildState.UNAVAILABLE
            )
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is not None and cleanup.confirmed is not True:
            raise ValueError("Embedding authority read cleanup is unconfirmed.")
        return (
            previous
            if result is _CurrentEmbeddingChildState.READY
            else _CurrentEmbeddingChild(result)
        )
    except Exception:
        return _CurrentEmbeddingChild(_CurrentEmbeddingChildState.UNAVAILABLE)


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


def read_exact_embedding_grant(
    *, app_home, caller_plugin_id, scope, runtime_snapshot, _session=None
):
    provider, history = embedding_storage_binding(app_home, runtime_snapshot)
    with (
        provider.phase_session(readonly=True, expected_history=history)
        if _session is None
        else nullcontext() as owner,
        owner.admitted_read() if _session is None else nullcontext((_session, None)) as (
            session,
            _,
        ),
    ):
        # The bound executor validates its exact route before/after this read.
        # Pin fresh grants to its history, independently of other plugin lanes.
        session.require_coherent_read()
        session.require_observed_history(history)
        record, revision = session.scoped_permissions.get_current_with_event_revision(
            caller_plugin_id=caller_plugin_id,
            capability_name=MODEL_EMBED_CAPABILITY_NAME,
            risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
        )
    if _session is None:
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is not None and cleanup.confirmed is not True:
            raise ValueError("Embedding authority read cleanup is unconfirmed.")
    return effective_scoped_grant(history, record, revision)


@dataclass(frozen=True, slots=True)
class _EmbeddingParentRead:
    """Application-owned parent facts joined to the child's exact grant read.

    The acquisition is a host read context, never a provider callback. It yields
    the selected coherent session and the parent's existing admission result.
    It must close before metadata, vault, provider or dispatch-bookkeeping calls.
    No result is retained for a later invocation or effect boundary.

    An optional writer yields raw session/scope custody plus a deferred parent
    inspector. Acquisition must not reject logical parent revocation: settlement
    still records the actual effect outcome and only then withholds release.
    """

    acquire: Callable[[], AbstractContextManager]
    before_read: Callable[[], str | None] | None = None
    acquire_writer: Callable[[], AbstractContextManager] | None = None
    bracket_before_dispatch: bool = False

    def bracket_dispatch(self, callback):
        """Keep legacy parent checks around an arbitrary dispatch callback."""

        def dispatch():
            if self() is not None:
                raise ValueError("Embedding parent is unavailable before dispatch.")
            state = None if callback is None else callback()
            if self() is not None:
                raise ValueError("Embedding parent changed during dispatch preparation.")
            return state

        return dispatch

    def prepare(self):
        # This callback may run arbitrary enclosing-flow preparation. It must
        # run before publication locks and before the closed host read begins.
        return None if self.before_read is None else self.before_read()

    def __call__(self):
        preparation = self.prepare()
        if preparation is not None:
            return preparation
        with self.acquire() as (_, state):
            result = state
        return result

    def read_child(self, *, app_home, child, runtime_snapshot):
        try:
            preparation = self.prepare()
            if preparation is not None:
                return (
                    _CurrentEmbeddingChildState.DENIED
                    if preparation == "authority_denied"
                    else _CurrentEmbeddingChildState.UNAVAILABLE
                )
            with self.acquire() as (session, state):
                result = (
                    _exact_grant_state(
                        app_home=app_home,
                        child=child,
                        runtime_snapshot=runtime_snapshot,
                        _session=session,
                    )
                    if state is None
                    else _CurrentEmbeddingChildState.DENIED
                    if state == "authority_denied"
                    else _CurrentEmbeddingChildState.UNAVAILABLE
                )
            return result
        except Exception:
            return _CurrentEmbeddingChildState.UNAVAILABLE


def record_bound_embedding_trace(prepared, result, *, storage_session=None, transaction_scope=None):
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
    provider, history = embedding_storage_binding(result.app_home, prepared.runtime_loading_result)
    with (
        provider.phase_session(wait_for_locks=False, expected_history=history)
        if storage_session is None
        else nullcontext() as owner,
        owner.admitted_transaction()
        if storage_session is None
        else nullcontext((storage_session, transaction_scope, history)) as (session, scope, _),
    ):
        session.require_participants(scope)
        session.require_observed_history(history)
        session.events.append_in_current_transaction(
            scope=scope,
            event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            actor_id=result.caller_plugin_id,
            source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            payload=trace_payload_from_result(result),
        )


def _exact_grant_state(
    *,
    app_home: Path,
    child: _PresealedModelEmbeddingChild,
    runtime_snapshot: PluginRuntimeLoadingResult,
    _session=None,
) -> _CurrentEmbeddingChildState:
    try:
        record = read_exact_embedding_grant(
            app_home=app_home,
            caller_plugin_id=child.binding.caller_plugin_id,
            scope=child.authority_scope,
            runtime_snapshot=runtime_snapshot,
            **({} if _session is None else {"_session": _session}),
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
