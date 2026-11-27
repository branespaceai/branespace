"""Explicit native statement access supplied by each admitted ceremony adapter."""

from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)


def _native_statements(dialect):
    if dialect == "mysql":
        from branespace.data_layer.mysql.database import statements
    elif dialect == "oracle":
        from branespace.data_layer.oracle.database import statements
    elif dialect == "sqlserver":
        from branespace.data_layer.sqlserver.database import statements
    elif dialect in ("sqlite", "postgresql"):
        return None
    else:
        raise AuthorizationCeremonyUnavailable
    return statements


class ProjectionAccess:
    """No transaction ownership; the enclosing adapter owns every statement."""

    def __init__(self, connection, dialect, event):
        self.connection, self.dialect, self.event = connection, dialect, event
        self.statements = _native_statements(dialect)

    def bind(self, name):
        if not name.isidentifier():
            raise AuthorizationCeremonyUnavailable
        return f":{name}" if self.dialect in ("sqlite", "oracle") else f"%({name})s"

    def read(self, statement, parameters, maximum_rows, *, clob_parameters=()):
        if type(maximum_rows) is not int or maximum_rows < 1:
            raise AuthorizationCeremonyUnavailable
        if self.statements is not None:
            # Native current queries impose their own SQL result bound before
            # these established cursor helpers materialize the result.
            options = {"clob_parameters": clob_parameters} if self.dialect == "oracle" else {}
            result = self.statements.rows(self.connection, statement, parameters, **options)
        else:
            cursor = self.connection.execute(statement, parameters)
            try:
                names = tuple(column[0] for column in cursor.description)
                result = tuple(
                    dict(row) if hasattr(row, "keys") else dict(zip(names, row, strict=True))
                    for row in cursor.fetchmany(maximum_rows + 1)
                )
            finally:
                cursor.close()
        if len(result) > maximum_rows:
            raise AuthorizationCeremonyUnavailable
        return result

    def write(self, statement, parameters):
        if self.statements is not None:
            return self.statements.execute(self.connection, statement, parameters)
        cursor = self.connection.execute(statement, parameters)
        try:
            return cursor.rowcount
        finally:
            cursor.close()


_NATIVE_ACCESS = (ProjectionAccess.read, ProjectionAccess.bind, ProjectionAccess.write)


def native_access_current():
    return (ProjectionAccess.read, ProjectionAccess.bind, ProjectionAccess.write) == _NATIVE_ACCESS


def current_projection(journal, *, dialect, event):
    from .owner import CurrentCeremonyProjection

    access = ProjectionAccess(journal._db, dialect, event)
    return CurrentCeremonyProjection(
        journal,
        read=access.read,
        write=access.write,
        event=access.event,
        bind=access.bind,
        dialect=dialect,
    )


def ordinary_projection(journal, *, dialect, event, _history=False):
    """Reuse requires this exact native owner; full audit can retain its writer."""
    from types import MethodType

    from .graph import CurrentCeremonyGraph
    from .owner import CurrentCeremonyProjection

    projection = journal._projection
    if (
        type(projection) is not CurrentCeremonyProjection
        or type(projection._read) is not MethodType
    ):
        return False
    access = projection._read.__self__
    if (
        not native_access_current()
        or type(access) is not ProjectionAccess
        or access.connection is not journal._db
        or access.event is not event
        or vars(access)
        != {
            "connection": journal._db,
            "dialect": dialect,
            "event": event,
            "statements": _native_statements(dialect),
        }
    ):
        return False
    graph = projection._graph
    scope, depth, entries = None, 0, {}
    if _history and projection._scope is not None:
        scope, depth, entries = projection._scope, projection._depth, projection._entries
        if type(depth) is not int or depth < 1 or type(entries) is not dict:
            return False
        journal._transactions.require_active_for_connection(scope, connection=journal._db)
    return (
        type(graph) is CurrentCeremonyGraph
        and graph._journal is journal
        and projection._journal is journal
        and projection._event is event
        and all(
            getattr(projection, name) is None
            for name in (
                "_observed_phase",
                "_source_phase",
                "_observed_authority",
                "_observed_inputs",
                "_observed_idle",
                "_observed_evidence",
            )
        )
        and vars(graph)
        == {"_journal": journal, "_read": access.read, "_bind": access.bind, "_dialect": dialect}
        and vars(projection)
        == {
            "_journal": journal,
            "_read": access.read,
            "_write": access.write,
            "_event": event,
            "_bind": access.bind,
            "_dialect": dialect,
            "_scope": scope,
            "_depth": depth,
            "_entries": entries,
            "_observed_phase": None,
            "_source_phase": None,
            "_observed_authority": None,
            "_observed_inputs": None,
            "_observed_idle": None,
            "_observed_used_subjects": set(),
            "_observed_evidence": None,
            "_graph": graph,
        }
    )


def current_records(projection, authorization_id, operation_id, **selectors):
    """Acquire canonical rows once in an unchanged owned phase, not a decision.

    Every consumer still decodes the projection and runs its graph/reducer
    validators. This is not available to command reducers or closed resource
    proofs; they retain their own exact read and mutation protocol.
    """
    from branespace.data_layer.common.authorization_journal.ceremony.acquisition import current
    from branespace.data_layer.common.transactions.admission_rows import phase_record_observations
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase
    from branespace.kernel.ports.substrate.transactions import TransactionScopeError

    def read():
        return current.load(
            authorization_id,
            operation_id,
            read=projection._read,
            event=projection._event,
            bind=projection._bind,
            dialect=projection._dialect,
            **selectors,
        )

    if any(
        value is not None and type(value) is not str
        for value in (authorization_id, operation_id, *selectors.values())
    ):
        # Invalid public selectors must reach the original validator, not a
        # dictionary-key error or a permissive Python equality comparison.
        return read()
    journal = projection._journal
    phase = journal._transactions._storage_phase
    if type(phase) is not StorageObservationPhase or not ordinary_projection(
        journal,
        dialect=projection._dialect,
        event=projection._event,
    ):
        return read()
    if (
        phase.session.transactions is not journal._transactions
        or phase.session._connection is not journal._db
    ):
        raise TransactionScopeError("Ceremony rows belong to another storage owner.")
    phase.require_scope(phase.scope)
    records = phase_record_observations(phase)
    if records is None:
        return read()
    return records.read(
        (
            "ceremony_current_rows",
            projection._dialect,
            projection._event,
            authorization_id,
            operation_id,
            tuple(sorted(selectors.items())),
        ),
        read,
    )


def prompt_current(
    projection, authorization_id, operation_id, *, resource_source=False, **selectors
):
    """Use only an explicitly bound prompt owner and the original native readers."""
    from branespace.data_layer.common.authorization_journal.ceremony.acquisition.reuse import (
        ordinary_decoders,
        read_prompt_current,
    )
    from branespace.data_layer.common.transactions.canonical_commands import (
        eligible_fixed_observation,
    )
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    journal = projection._journal
    phase = journal._transactions._storage_phase
    if (
        (
            type(phase) is not StorageObservationPhase
            and eligible_fixed_observation(journal._transactions) is None
        )
        or not ordinary_decoders()
        or not journal._ordinary_reader()
        or not ordinary_projection(journal, dialect=projection._dialect, event=projection._event)
        or any(
            value is not None and type(value) is not str
            for value in (authorization_id, operation_id, *selectors.values())
        )
    ):
        return False, None
    session = phase.session
    observations = getattr(session, "_prompt_observations", None)
    if observations is None:
        return False, None
    if session.transactions is not journal._transactions or session._connection is not journal._db:
        raise AuthorizationCeremonyUnavailable
    phase.require_scope(phase.scope)
    return True, read_prompt_current(
        projection,
        session,
        observations,
        authorization_id,
        operation_id,
        selectors,
        resource_source=resource_source,
    )


def read_source_inputs(projection, roots, catalog_coordinate):
    """Acquire current registration inputs and their recipient row in the owning snapshot."""
    from branespace.data_layer.common.authorization_journal.source.input_query import (
        catalog_source_rows,
    )
    from branespace.data_layer.common.authorization_journal.source.inputs import (
        catalog_input_decoder,
        catalog_rows_key,
        load_current_inputs,
    )
    from branespace.data_layer.common.transactions.canonical_commands import (
        eligible_fixed_observation,
        read_phase_authority,
    )
    from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    journal = projection._journal
    options = dict(
        event=projection._event,
        bind=projection._bind,
        dialect=projection._dialect,
        catalog_coordinate=catalog_coordinate,
    )
    if (
        catalog_coordinate is None
        or getattr(projection._read, "__func__", None) is not ProjectionAccess.read
        or not ordinary_projection(journal, dialect=projection._dialect, event=projection._event)
    ):
        return load_current_inputs(roots, read=projection._read, **options)

    transactions = journal._transactions

    def read(statement, parameters, maximum):
        key = catalog_rows_key(projection._dialect, statement, parameters, maximum)
        return read_phase_authority(
            transactions,
            journal._db,
            key,
            lambda: catalog_source_rows(projection._read(statement, parameters, maximum)),
        )

    phase = getattr(transactions, "_storage_phase", None)
    if (
        phase is None
        or type(phase) is not StorageObservationPhase
        and eligible_fixed_observation(transactions) is not phase
        or phase.session._connection is not journal._db
        or phase.session.transactions is not transactions
        or phase.scope is not None
        and not fixed_writer_reads_excluded(phase.session)
    ):
        return load_current_inputs(roots, read=read, **options)

    cut = phase.read_checkpoint(phase.scope)
    recipient_rows = []
    decoder = catalog_input_decoder(phase.session) if journal._ordinary_reader() else None
    value = load_current_inputs(
        roots, read=read, recipient_rows=recipient_rows, decoder=decoder, **options
    )
    if recipient_rows:
        phase.require_read_unchanged(phase.scope, cut)
        binding, row = recipient_rows[0]
        observed = read_phase_authority(
            transactions,
            journal._db,
            ("oauth_recipient_rejection", projection._dialect, binding),
            lambda: row,
        )
        if observed != row:
            raise AuthorizationCeremonyUnavailable
    return value
