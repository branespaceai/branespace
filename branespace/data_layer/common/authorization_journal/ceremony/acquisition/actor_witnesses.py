"""Finite actor witnesses after the selected closure, in the caller's snapshot.

Oracle expands the correlated actor lookup through the whole evidence CTE. Read
that evidence once, then locate the same reservation witnesses by scalar keys.
Nothing here validates authority; the unchanged decoder checks the joined facts.
"""

from branespace.data_layer.common.authorization_journal.ceremony.acquisition.current import (
    _EVENT_COLUMNS,
    _MAX_ROWS,
    _bound,
    _read_part,
)
from branespace.data_layer.common.authorization_journal.ceremony.acquisition.staged import (
    _definitions,
    _prune,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    identity,
)


def acquire_actor_witnesses(part, *, read, event, bind, dialect):
    """Keep one coherent snapshot and every root, overflow and graph witness."""
    try:
        ctes, keys, columns, joins, parameters = part
        selected = tuple(key for key in keys if "FROM actor_events" not in key)
        first = tuple(
            _read_part(
                (_prune(_definitions(ctes), selected, joins), selected, columns, joins, parameters),
                read=read,
                dialect=dialect,
            )
        )
        if len(first) > _MAX_ROWS:
            raise AuthorizationCeremonyUnavailable
        by_id = {row["record_key"]: row for row in first if row["record_role"] == "event"}
        actors = set()
        for row in by_id.values():
            value = event({name: row["event_" + name] for name in _EVENT_COLUMNS})
            actor = value.payload.get("operation_id")
            if type(actor) is str:
                actors.add(identity(actor))
        actors = sorted(actors)
        extra = []
        for offset in range(0, len(actors), 64):
            values = actors[offset : offset + 64]
            parameters = {f"actor_{number}": value for number, value in enumerate(values)}
            keys = " UNION ".join(
                "SELECT id FROM ("
                + _bound(
                    "SELECT id FROM events WHERE oauth_ceremony_subject_id="
                    + bind(f"actor_{number}")
                    + " ORDER BY sequence",
                    1,
                    dialect,
                )
                + ")"
                for number in range(len(values))
            )
            statement = (
                "WITH selected_actor_events AS ("
                + keys
                + ") "
                + _bound(
                    "SELECT 'event' AS record_role,e.id AS record_key,NULL AS record_position,"
                    + ",".join("e." + name + " AS event_" + name for name in _EVENT_COLUMNS)
                    + " FROM selected_actor_events k JOIN events e ON e.id=k.id",
                    _MAX_ROWS + 1,
                    dialect,
                )
            )
            for row in read(statement, parameters, _MAX_ROWS + 1):
                prior = by_id.get(row["record_key"])
                if prior is not None:
                    if any(
                        prior["event_" + name] != row["event_" + name] for name in _EVENT_COLUMNS
                    ):
                        raise AuthorizationCeremonyUnavailable
                else:
                    by_id[row["record_key"]] = row
                    extra.append(row)
                if len(first) + len(extra) > _MAX_ROWS:
                    raise AuthorizationCeremonyUnavailable
        return (*first, *extra)
    except AuthorizationCeremonyUnavailable:
        raise
    except KeyError, TypeError, ValueError, AttributeError:
        raise AuthorizationCeremonyUnavailable from None
