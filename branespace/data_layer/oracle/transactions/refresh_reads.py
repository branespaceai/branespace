"""Fixed OAuth reads own their transport until checked snapshot cleanup.

These entry points accept only dedicated owners and inert issued selections.
They never yield a connection or execute an application-supplied participant.
Generic Oracle snapshots and every writer keep their native witnesses.
"""

from contextlib import suppress
from threading import get_ident

from branespace.data_layer.common.authorization_journal.phase.acquisition import (
    RefreshPhaseReader,
)
from branespace.data_layer.common.authorization_journal.phase.source_confirmation import (
    confirmation_type,
)
from branespace.data_layer.common.authorization_journal.phase.source_observation import (
    SourcePhaseReader,
)
from branespace.data_layer.common.transactions.phase import (
    DeferredStorageSession,
    require_observation,
)
from branespace.data_layer.oracle.transactions.fixed_reads import _snapshot
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangeCursor,
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.substrate.storage import CoreStoreIdentity
from branespace.kernel.ports.substrate.transactions import (
    TransactionScopeError,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh_commands import (
    ReadRefreshCurrent,
    ReadRefreshReceipt,
)


def read_current(owner, request):
    """Consume one exact selection on a previously unexposed refresh owner."""
    from branespace.data_layer.common.authorization_journal.phase.closed import _read_current_facts
    from branespace.data_layer.oracle.agents.composition.session import OracleConversationSession

    if (
        type(owner) is not DeferredStorageSession
        or not owner._refresh_only
        or not owner._entered
        or owner._closed
        or owner._thread != get_ident()
        or type(owner._session) is not OracleConversationSession
        or type(owner._oauth_refresh_reader) is not RefreshPhaseReader
        or type(request) not in (ReadRefreshCurrent, ReadRefreshReceipt)
        or owner._oauth_refresh_reader._components.dialect != "oracle"
    ):
        raise TransactionScopeError("Fixed Oracle read requires its dedicated refresh owner.")
    with _snapshot(owner._session.transactions):
        result = _read_current_facts(owner._session, owner._oauth_refresh_reader, request)
    return result


def read_source_current(owner, **selectors):
    """Consume inert selectors on the dedicated initial-sign-in owner."""
    from branespace.data_layer.common.authorization_journal.phase.source_reads import (
        _read_source_facts,
    )
    from branespace.data_layer.oracle.agents.composition.session import OracleConversationSession

    if (
        type(owner) is not DeferredStorageSession
        or not owner._source_only
        or owner._refresh_only
        or not owner._entered
        or owner._closed
        or owner._thread != get_ident()
        or type(owner._session) is not OracleConversationSession
        or type(owner._oauth_source_reader) is not SourcePhaseReader
        or owner._oauth_source_reader._components.dialect != "oracle"
    ):
        raise TransactionScopeError("Fixed Oracle read requires its dedicated source owner.")
    with _snapshot(owner._session.transactions):
        result = _read_source_facts(owner._session, owner._oauth_source_reader, **selectors)
    return result


def confirm_current(owner, request, *, cursor):
    """Fresh committed confirmation; no caller-provided function or result."""
    from branespace.data_layer.oracle.extensions.preparation_changes import (
        OracleProfilePreparationChangeReader,
    )

    if type(owner) is not OracleProfilePreparationChangeReader:
        raise ProfilePreparationChangesUnavailable("profile_preparation_changes_unavailable")
    with owner._lock:
        try:
            revision, history = owner._expected_revision, owner._expected_history
            identity = (
                revision.identity
                if revision is not None
                else history.identity
                if history is not None
                else None
            )
            kind = confirmation_type(request)
            if (
                owner._closed
                or not owner._oauth_confirmation_only
                or request.dialect != "oracle"
                or request.namespace_pin is not None
                or type(identity) is not CoreStoreIdentity
                or identity.store_id != owner._expected_store_id
                or history is not None
                and history.identity != identity
                or cursor is not None
                and type(cursor) is not ProfilePreparationChangeCursor
            ):
                raise ValueError
            request.require_issued()
            if request._pins != (identity, revision, history):
                raise ValueError
            with owner._borrow(confirmation=True) as transactions, _snapshot(transactions):
                observation, frontier = kind.__call__(
                    request,
                    owner._connection,
                    dialect="oracle",
                    expected_identity=identity,
                    expected_revision=revision,
                    expected_history=history,
                    cursor=cursor,
                )
                require_observation(
                    observation, identity=identity, revision=revision, history=history
                )
                if cursor is not None and (
                    observation.cursor.sequence < cursor.sequence
                    or (observation.cursor.store_id, observation.cursor.history_id)
                    != (cursor.store_id, cursor.history_id)
                ):
                    raise ValueError
            return frontier
        except BaseException as error:
            with suppress(BaseException):
                owner._discard()
            if not isinstance(error, Exception):
                raise
            raise ProfilePreparationChangesUnavailable(
                "profile_preparation_changes_unavailable"
            ) from None
