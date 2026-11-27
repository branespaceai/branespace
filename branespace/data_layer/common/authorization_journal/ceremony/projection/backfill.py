"""Migration-owned, atomic reconstruction of the derived ceremony tables.

This is deliberately a full canonical audit. Ordinary readers never enter this
path and never repair a missing or incomplete projection on demand.
"""

from branespace.data_layer.common.authorization_journal.ceremony.commands.disconnect import (
    PROVEN,
    REQUESTED,
    RETIRED,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.approval_events import (
    APPROVAL_TRANSITIONED_EVENT,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    EFFECT_EVENT_FIELDS,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_EVENTS,
)

from . import codec, schema
from .access import ProjectionAccess
from .ceremony_records import _LIFECYCLE
from .custody import CUSTODY_OBSERVED, CUSTODY_RESERVED
from .publications import PUBLICATION_EVENTS

_CEREMONY_EVENTS = tuple(
    sorted(
        set(OPERATION_EVENTS)
        | set(EFFECT_EVENT_FIELDS)
        | set(PUBLICATION_EVENTS)
        | {
            APPROVAL_TRANSITIONED_EVENT,
            CUSTODY_OBSERVED,
            CUSTODY_RESERVED,
            _LIFECYCLE,
            REQUESTED,
            RETIRED,
            PROVEN,
        }
    )
)


def _unavailable(*args, **kwargs):
    # Migration reconstructs canonical facts. It cannot acquire new consent,
    # perform provider calls, or execute a coordinator command.
    raise AuthorizationCeremonyUnavailable


def _components(connection, dialect):
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
            SQLiteAuthorizationCeremonyStore as Journal,
        )
        from branespace.data_layer.sqlite.substrate.events.store import event_from_row as event
        from branespace.data_layer.sqlite.transactions.unit_of_work import (
            SQLiteUnitOfWork as UnitOfWork,
        )
    elif dialect == "postgresql":
        from branespace.data_layer.postgresql.substrate.events import _event as event
        from branespace.data_layer.postgresql.tools.authorization_ceremonies import (
            PostgreSQLAuthorizationCeremonyStore as Journal,
        )
        from branespace.data_layer.postgresql.transactions.unit_of_work import (
            PostgreSQLUnitOfWork as UnitOfWork,
        )
    elif dialect == "mysql":
        from branespace.data_layer.mysql.substrate.events import _event as event
        from branespace.data_layer.mysql.tools.authorization_ceremonies import (
            MySQLAuthorizationCeremonyStore as Journal,
        )
        from branespace.data_layer.mysql.transactions.unit_of_work import (
            MySQLUnitOfWork as UnitOfWork,
        )
    elif dialect == "oracle":
        from branespace.data_layer.oracle.substrate.events import _event as event
        from branespace.data_layer.oracle.tools.authorization_ceremonies import (
            OracleAuthorizationCeremonyStore as Journal,
        )
        from branespace.data_layer.oracle.transactions.unit_of_work import (
            OracleUnitOfWork as UnitOfWork,
        )
    elif dialect == "sqlserver":
        from branespace.data_layer.sqlserver.substrate.events import _event as event
        from branespace.data_layer.sqlserver.tools.authorization_ceremonies import (
            SQLServerAuthorizationCeremonyStore as Journal,
        )
        from branespace.data_layer.sqlserver.transactions.unit_of_work import (
            SQLServerUnitOfWork as UnitOfWork,
        )
    else:
        raise AuthorizationCeremonyUnavailable
    return UnitOfWork(connection), Journal, event


def _marker(access):
    rows = access.read(
        "SELECT singleton,format_version,complete FROM oauth_ceremony_projection_state",
        {},
        2,
    )
    if len(rows) != 1 or rows[0] not in (
        {"singleton": 1, "format_version": 1, "complete": 0},
        {"singleton": 1, "format_version": 1, "complete": 1},
    ):
        raise AuthorizationCeremonyUnavailable
    return rows[0]["complete"]


def _authorization_ids(access):
    after = ""
    while True:
        predicate = "oauth_ceremony_authorization_id IS NOT NULL"
        parameters = {}
        if after:
            predicate += " AND oauth_ceremony_authorization_id>" + access.bind("after_id")
            parameters["after_id"] = after
        query = (
            "SELECT "
            + ("TOP (64) " if access.dialect == "sqlserver" else "")
            + "oauth_ceremony_authorization_id AS authorization_id FROM events WHERE "
            + predicate
            + " GROUP BY oauth_ceremony_authorization_id ORDER BY oauth_ceremony_authorization_id"
        )
        if access.dialect == "oracle":
            query += " FETCH FIRST 64 ROWS ONLY"
        elif access.dialect != "sqlserver":
            query += " LIMIT 64"
        rows = access.read(query, parameters, 64)
        for row in rows:
            yield row["authorization_id"]
        if len(rows) < 64:
            return
        after = rows[-1]["authorization_id"]


def _require_indexed_ceremonies(access):
    # Generated lookup coordinates deliberately omit malformed envelopes. A full
    # maintenance audit must reject such ceremony facts before enumerating those
    # coordinates. Registration and selection facts share the canonical source
    # but are separate event families and correctly have no authorization ID.
    parameters = {f"event_{index}": kind for index, kind in enumerate(_CEREMONY_EVENTS)}
    statement = (
        "SELECT "
        + ("TOP (1) " if access.dialect == "sqlserver" else "")
        + "id FROM events WHERE oauth_ceremony_authorization_id IS NULL AND event_type IN ("
        + ",".join(access.bind(name) for name in parameters)
        + ")"
    )
    if access.dialect == "oracle":
        statement += " FETCH FIRST 1 ROW ONLY"
    elif access.dialect != "sqlserver":
        statement += " LIMIT 1"
    if access.read(statement, parameters, 1):
        raise AuthorizationCeremonyUnavailable


def complete_projection(connection, *, dialect, require_custody=None):
    """Called by admitted initialization/maintenance after the forward DDL.

    The marker and all reconstructed rows commit together. A failed audit leaves
    the marker incomplete; effects are never dispatched or retried here.
    """
    if require_custody is not None:
        require_custody()
    transactions, journal_type, event = _components(connection, dialect)
    access = ProjectionAccess(connection, dialect, event)
    if _marker(access):
        return
    with transactions.transaction():
        if require_custody is not None:
            require_custody()
        if _marker(access):
            return
        _require_indexed_ceremonies(access)
        journal = journal_type(
            connection,
            transactions=transactions,
            require_parents_current=_unavailable,
            require_presenter_decision=_unavailable,
            require_coordinator_start=_unavailable,
        )
        for table in reversed(tuple(schema.COLUMNS)):
            access.write("DELETE FROM " + table, {})
        for authorization_id in _authorization_ids(access):
            if require_custody is not None:
                require_custody()
            state = journal._projection._audit_state(authorization_id, repair=False)
            if state is None:
                raise AuthorizationCeremonyUnavailable
            journal._projection._persist(
                {table: {} for table in schema.COLUMNS}, codec.encode_state(state)
            )
        if require_custody is not None:
            require_custody()
        if (
            access.write(
                "UPDATE oauth_ceremony_projection_state SET complete=1 "
                "WHERE singleton=1 AND format_version=1 AND complete=0",
                {},
            )
            != 1
        ):
            raise AuthorizationCeremonyUnavailable
