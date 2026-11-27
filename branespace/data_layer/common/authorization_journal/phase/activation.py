"""Bounded activation facts in the OAuth phase's shared SQL acquisition.

Concrete adapters retain their exact lookup keys and canonical fact decoders.
Only scalar ordinal keys are unioned; Oracle plugin identifiers remain CLOBs
outside that union. Supplying facts never triggers another database lookup.
"""

from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.services.extensions.plugins.activation_current import current_plugin_ids

_DIALECTS = frozenset({"sqlite", "postgresql", "mysql", "oracle", "sqlserver"})
_MAX_PLUGINS = 512
_LIFECYCLE_COLUMNS = (
    "plugin_id",
    "name",
    "version",
    "state",
    "source_root",
    "manifest_path",
    "installed_at",
    "updated_at",
    "activation_event_id",
    "activation_event_sequence",
    "activation_projection_complete",
)
_EVENT_COLUMNS = tuple(
    "activation_e_" + name
    for name in ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
)


def _scope(plugin_ids, dialect):
    if dialect not in _DIALECTS:
        raise AuthorizationCeremonyUnavailable
    selected = current_plugin_ids(plugin_ids)
    if selected is None or len(selected) > _MAX_PLUGINS:
        raise AuthorizationCeremonyUnavailable
    return selected


def _adapter(dialect):
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.extensions.plugins import store as adapter
    elif dialect == "postgresql":
        from branespace.data_layer.postgresql.extensions import plugins as adapter
    elif dialect == "mysql":
        from branespace.data_layer.mysql.extensions import plugins as adapter
    elif dialect == "oracle":
        from branespace.data_layer.oracle.extensions import plugins as adapter
    elif dialect == "sqlserver":
        from branespace.data_layer.sqlserver.extensions import plugins as adapter
    else:
        raise AuthorizationCeremonyUnavailable
    return adapter


def _columns(dialect):
    return (
        _LIFECYCLE_COLUMNS
        + _EVENT_COLUMNS
        + (() if dialect in {"sqlite", "postgresql"} else ("plugin_key",))
    )


def query_parts(plugin_ids, *, bind, dialect):
    """Use each adapter's exact indexed query without admitting an inventory scan."""
    try:
        selected = _scope(plugin_ids, dialect)
        adapter = _adapter(dialect)
        statement, parameters = adapter.activation_facts_query(plugin_ids=selected)
        for name in parameters:
            statement = statement.replace(bind(name), bind("activation_" + name))
        parameters = {"activation_" + name: value for name, value in parameters.items()}
        order = "plugin_id" if dialect in {"sqlite", "postgresql"} else "plugin_key"
        # MySQL ROW_NUMBER is unsigned. Unioning it with signed canonical
        # sequences promotes every ordinal to DECIMAL, breaking exact integer
        # decoding even for the other participants. The scope is at most 512.
        position = "CAST(activation_row AS SIGNED)" if dialect == "mysql" else "activation_row"
        return (
            (
                "activation_facts AS (" + statement + ")",
                "activation_indexed AS (SELECT activation_fact.*,ROW_NUMBER() OVER (ORDER BY "
                + order
                + ") AS activation_row FROM activation_facts activation_fact)",
            ),
            (
                "SELECT 'activation_current' AS record_role,'plugin' AS record_key,"
                + position
                + " AS record_position FROM activation_indexed",
            ),
            tuple(
                "activation_fact." + name + " AS activation_fact_" + name
                for name in _columns(dialect)
            ),
            (
                "LEFT JOIN activation_indexed activation_fact ON k.record_role='activation_current' "
                "AND k.record_key='plugin' AND activation_fact.activation_row=k.record_position",
            ),
            parameters,
        )
    except AuthorizationCeremonyUnavailable:
        raise
    except KeyError, TypeError, ValueError, AttributeError:
        raise AuthorizationCeremonyUnavailable from None


def decode_records(records, *, plugin_ids, dialect, require_all=True):
    """Delegate canonical validation after removing the composition-only prefix."""
    try:
        selected = _scope(plugin_ids, dialect)
        raw, positions = [], set()
        for row in records:
            role = row["record_role"]
            if role != "activation_current":
                if type(role) is not str or role.startswith("activation_"):
                    raise AuthorizationCeremonyUnavailable
                continue
            position = row["record_position"]
            if (
                row["record_key"] != "plugin"
                or type(position) is not int
                or not 1 <= position <= len(selected)
                or position in positions
            ):
                raise AuthorizationCeremonyUnavailable
            positions.add(position)
            raw.append({name: row["activation_fact_" + name] for name in _columns(dialect)})
        expected_rows = len(selected) if require_all else len(raw)
        if positions != set(range(1, expected_rows + 1)):
            raise AuthorizationCeremonyUnavailable
        adapter = _adapter(dialect)
        facts = adapter.decode_activation_facts(raw, plugin_ids=selected)
        if require_all and tuple(fact.lifecycle.plugin_id for fact in facts) != selected:
            raise AuthorizationCeremonyUnavailable
        return facts
    except AuthorizationCeremonyUnavailable:
        raise
    except KeyError, TypeError, ValueError, AttributeError:
        raise AuthorizationCeremonyUnavailable from None


_CATALOG_PROGRAM = query_parts, decode_records


def catalog_program_current():
    return (query_parts, decode_records) == _CATALOG_PROGRAM


def invocation_query_part(session, plugin_ids, *, bind, dialect):
    """Read the last catalog's plugin keys only through the original native query."""
    from branespace.data_layer.common.authorization_journal.source.provenance import (
        provenance_readers_match,
    )
    from branespace.data_layer.common.transactions.observations import native_readers_match

    if (
        not catalog_program_current()
        or type(plugin_ids) is not tuple
        or not 0 < len(plugin_ids) <= _MAX_PLUGINS
        or any(type(key) is not str for key in plugin_ids)
    ):
        return None
    readers, bindings = _adapter(dialect)._ACTIVATION_READERS
    if not native_readers_match(
        (session.lifecycle,), readers, session._connection
    ) or not provenance_readers_match(bindings):
        return None
    return query_parts(plugin_ids, bind=bind, dialect=dialect)
