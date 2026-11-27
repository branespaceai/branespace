"""One fresh canonical private identity and exact query grant observation."""

from contextlib import contextmanager
from importlib import import_module
from threading import get_ident

from branespace.data_layer.common.transactions.admission import (
    read_history_pin,
    require_physical_schema,
)
from branespace.data_layer.common.transactions.fact_readers import (
    MAX_FACT_ROWS,
    closed_read_boundary,
    closed_read_phase,
    decode_heads,
    grant_value,
    identity_value,
    installed_fact_components,
)
from branespace.data_layer.common.transactions.fact_retention import FactRetentionScope
from branespace.data_layer.common.transactions.observations import detached
from branespace.data_layer.common.transactions.phase import (
    DeferredStorageSession,
    require_observation,
)
from branespace.data_layer.common.transactions.query_parts import admitted_records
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
        _authority_read_boundary(session, dialect),
    ):
        result = _acquire(session, request, components)
    return detached(result)


def _authority_read_boundary(session, dialect):
    # This is a closed native program: no repository callback, session or
    # executable provider escapes it. Keep the adapter's fixed snapshot and
    # maintenance custody without installing generic callback witnesses.
    owner = getattr(session.transactions, "_structural_profile_owner", None)
    if dialect == "oracle" and owner is not None:
        native = import_module("branespace.data_layer.oracle.transactions.fixed_reads")
        return native.read_boundary(session, namespace=owner.destination.namespace)
    return closed_read_boundary(session, dialect)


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
    components = (
        installed_fact_components(dialect)
        if selected is None
        else selected.fact_retention.components(dialect, lambda: installed_fact_components(dialect))
    )
    phase = (
        provider.phase_session(readonly=True, expected_history=history)
        if snapshot
        else closed_read_phase(provider, expected_history=history)
    )
    with phase as owner:
        if (
            type(owner) is not DeferredStorageSession
            or owner._closed
            or owner._entered
            or owner._used
            or owner._refresh_only
            or owner._source_only
            or owner._resource_only
            or owner._thread != get_ident()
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
    # Reuse only decoded payloads behind fresh protected heads, in this same
    # native observation. No permission verdict or earlier admission is reused.
    scope = getattr(session, "_fact_retention_scope", None)
    if scope is not None and (
        type(scope) is not FactRetentionScope
        or not scope.readonly
        or scope.namespace.history != request.history
        or scope.namespace.revision != session._expected_revision
        or scope.namespace.schema != components.manifest
    ):
        raise TransactionScopeError("Query facts changed their retained namespace.")
    identity = None if scope is None else scope.known("identity")
    grant = None if scope is None else scope.known(request.grant)
    grant_part = components.grants.current_grant_query_parts(
        request.grant,
        **({} if scope is None else {"known_head": (-1, -1) if grant is None else grant.head}),
    )
    grant_part = (
        grant_part[0],
        [
            key.replace(
                "SELECT 'operation_grant','1',NULL",
                "SELECT 'operation_grant' AS record_role,'1' AS record_key,NULL AS record_position",
            )
            for key in grant_part[1]
        ],
        *grant_part[2:],
    )
    identity_part = components.identity_parts(
        **(
            {}
            if scope is None
            else {"known_revision": -1 if identity is None else identity.head[0]}
        )
    )
    parts = (identity_part, grant_part)
    if scope is not None:
        parts = (components.head_parts(identity=True, grant=request.grant), *parts)
    observation, records = _read_admitted_parts(session, request.history, components, parts)
    identity_rows, grant_rows, heads = [], [], []
    for row in records:
        if scope is not None and row["record_role"].startswith("retention_"):
            heads.append(row)
        elif row["record_role"].startswith("identity_"):
            identity_rows.append(row)
        elif row["record_role"] == "operation_grant":
            grant_rows.append(row)
        else:
            raise ValueError("Query authority returned unrequested facts.")
    if scope is None:
        identity = components.identity_decode(tuple(identity_rows))
        record, revision = components.grants.decode_current_grant_records(
            tuple(grant_rows), request.grant
        )
    else:
        identity_head, grant_head = decode_heads(heads, identity=True, grant=request.grant)
        identity = identity_value(
            scope, identity_head, identity, tuple(identity_rows), components.identity_decode
        )
        record, revision = grant_value(
            scope,
            request.grant,
            grant_head,
            grant,
            tuple(grant_rows),
            components.grants.decode_current_grant_records,
        )
    if (
        identity is None
        or PrincipalScope(identity.principal_id, identity.private_space_id) != request.principal
    ):
        raise TransactionScopeError("Query authority belongs to another private scope.")
    return RelevanceQueryAuthorityFacts(request, observation.cursor, identity, record, revision)


def _read_admitted_parts(session, history, components, parts):
    """Compose existing native admission with the concrete reader's raw parts."""
    rows = admitted_records(
        components,
        history=history,
        parts=parts,
        maximum_rows=MAX_FACT_ROWS,
        read=lambda sql, values: components.read(session._connection, sql, values),
    )
    admission = tuple(row for row in rows if row["record_role"].startswith("storage_"))
    records = tuple(row for row in rows if not row["record_role"].startswith("storage_"))
    observation = components.storage_decode(
        admission,
        expected_identity=history.identity,
        expected_revision=session._expected_revision,
        expected_history=history,
        cursor=None,
    )
    require_physical_schema(session._connection, observation)
    require_observation(
        observation, identity=history.identity, revision=session._expected_revision, history=history
    )
    return observation, records
