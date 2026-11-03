"""One fresh canonical private identity and exact query grant observation."""

from contextlib import contextmanager
from threading import get_ident

from branespace.data_layer.transactions.fact_readers import (
    MAX_FACT_ROWS,
    closed_read_boundary,
    closed_read_phase,
    installed_fact_components,
)
from branespace.data_layer.transactions.observations import detached
from branespace.data_layer.transactions.phase import (
    DeferredStorageSession,
    read_history_pin,
    require_observation,
)
from branespace.data_layer.transactions.query_parts import statement
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.ports.relevance.relevance_queries import (
    RelevanceQueryAuthorityFacts,
    RelevanceQueryAuthorityRequest,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def acquire_relevance_query_authority(provider, request, *, dialect):
    if type(request) is not RelevanceQueryAuthorityRequest:
        raise ValueError("Query authority requires exact selectors.")
    request = detached(request)
    request.__post_init__()
    with (
        _query_fact_owner(provider, request.history, dialect=dialect) as (session, components),
        closed_read_boundary(session, dialect),
    ):
        result = _acquire(session, request, components)
    return detached(result)


@contextmanager
def _query_fact_owner(provider, history, *, dialect, snapshot=False):
    """Private custody shared by exact callback-free Relevance fact readers.

    Each concrete reader supplies its statement or real snapshot boundary. No
    caller receives this session, and cleanup must finish before facts escape.
    """
    if type(snapshot) is not bool:
        raise TransactionScopeError("Query fact custody mode is invalid.")
    history = read_history_pin(provider.expected_history, history)
    attribute = {"mysql": "resources", "sqlserver": "connections"}.get(dialect, "connection_owner")
    selected = getattr(provider, attribute)
    components = (installed_fact_components(dialect) if selected is None else
        selected.fact_retention.components(dialect, lambda: installed_fact_components(dialect)))
    phase = (provider.phase_session(readonly=True, expected_history=history) if snapshot
             else closed_read_phase(provider, expected_history=history))
    with phase as owner:
        if (
            type(owner) is not DeferredStorageSession or owner._closed
            or owner._entered or owner._used or owner._refresh_only or owner._source_only
            or owner._resource_only or owner._thread != get_ident()
        ):
            raise TransactionScopeError("Query authority requires a fresh native owner.")
        session, proof = owner._session, owner._session._idle_proof
        if (
            session.transactions._storage_phase is not None
            or session._expected_history != history
            or session._expected_revision != provider.expected_revision
        ):
            raise TransactionScopeError("Query authority changed its selected native owner.")
        owner._entered = owner._used = True
        try:
            session._require_read_participants()
            if proof is not None:
                proof.begin_snapshot()
            yield session, components
            session._require_read_participants()
            if owner._closed:
                raise TransactionScopeError("Query authority lost its native owner.")
            if proof is not None:
                proof.settle_snapshot()
        except BaseException:
            if proof is not None:
                proof.fail()
            raise
        finally:
            owner._entered = False
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if cleanup is not None and cleanup.confirmed is not True:
        raise TransactionScopeError("Query authority cleanup is unconfirmed.")


def _acquire(session, request, components):
    # These are the original canonical decoders/query components, not simplified
    # projection rows. The result is fresh on every call, with no retained allow.
    grant_part = components.grants.current_grant_query_parts(request.grant)
    grant_part = (grant_part[0], [key.replace("SELECT 'operation_grant','1',NULL",
        "SELECT 'operation_grant' AS record_role,'1' AS record_key,NULL AS record_position")
        for key in grant_part[1]], *grant_part[2:])
    parts = (components.identity_parts(), grant_part)
    observation, records = _read_admitted_parts(session, request.history, components, parts)
    identity_rows, grant_rows = [], []
    for row in records:
        if row["record_role"].startswith("identity_"):
            identity_rows.append(row)
        elif row["record_role"] == "operation_grant":
            grant_rows.append(row)
        else:
            raise ValueError("Query authority returned unrequested facts.")
    identity = components.identity_decode(tuple(identity_rows))
    if identity is None or PrincipalScope(identity.principal_id, identity.private_space_id) != request.principal:
        raise TransactionScopeError("Query authority belongs to another private scope.")
    record, revision = components.grants.decode_current_grant_records(tuple(grant_rows), request.grant)
    return RelevanceQueryAuthorityFacts(request, observation.cursor, identity, record, revision)


def _read_admitted_parts(session, history, components, parts):
    """Compose existing native admission with the concrete reader's raw parts."""
    if components.storage_acquire is None:
        parts = (components.storage_parts(expected_history=history, cursor=None), *parts)
        admission = None
    else:
        admission = components.storage_acquire(
            read=lambda sql, values: components.read(session._connection, sql, values),
            expected_history=history, cursor=None,
        )
    sql, values = statement(parts, dialect=components.dialect, maximum_rows=MAX_FACT_ROWS)
    records = components.read(session._connection, sql, values)
    if admission is None:
        admission = tuple(row for row in records if row["record_role"].startswith("storage_"))
        records = tuple(row for row in records if not row["record_role"].startswith("storage_"))
    observation = components.storage_decode(
        admission, expected_identity=history.identity,
        expected_revision=session._expected_revision, expected_history=history, cursor=None,
    )
    require_observation(observation, identity=history.identity,
        revision=session._expected_revision, history=history)
    return observation, records
