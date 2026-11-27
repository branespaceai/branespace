"""One native observation for runtime publication, views and activated contracts.

The existing canonical activation decoder consumes the complete inventory.
Fetching rows in batches adds no plugin limit and does not repeat SQL per plugin.
No provider callback, policy verdict, live cursor or connection escapes this call.
"""

from contextlib import closing
from importlib import import_module

from branespace.data_layer.common.transactions.admission import (
    read_history_pin,
    require_current_confirmation,
    require_physical_schema,
)
from branespace.data_layer.common.transactions.fact_readers import (
    MAX_FACT_ROWS,
    installed_fact_components,
)
from branespace.data_layer.common.transactions.observations import fixed_storage_acquisition
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.kernel.ports.extensions.plugins import PluginRuntimeCatalogFacts


def _activation_rows(connection, sql, parameters, *, components):
    if components.statements is not None:
        with closing(components.statements.iter_rows(connection, sql, parameters)) as rows:
            yield from rows
        return
    with closing(connection.execute(sql, parameters)) as cursor:
        while rows := cursor.fetchmany(256):
            yield from rows


def read_catalog(provider, *, dialect, expected_history=None):
    history = read_history_pin(provider.expected_history, expected_history)
    revision = provider.expected_revision
    identity = revision.identity if revision is not None else history.identity if history else None
    if identity is None and dialect == "sqlite":
        identity = provider.expected_identity
    components = installed_fact_components(dialect)
    lifecycle = import_module(
        f"branespace.data_layer.{dialect}.extensions.plugins"
        + (".store" if dialect == "sqlite" else "")
    )
    with fixed_storage_acquisition(
        provider,
        dialect=dialect,
        expected_history=history,
    ) as session:
        if components.storage_acquire is not None:
            records = components.storage_acquire(
                read=lambda sql, values: components.read(session._connection, sql, values),
                expected_history=history,
            )
        else:
            sql, values = statement(
                (components.storage_parts(expected_history=history),),
                dialect=dialect,
                maximum_rows=MAX_FACT_ROWS,
            )
            records = components.read(session._connection, sql, values)
        pins = dict(
            expected_identity=identity,
            expected_revision=revision,
            expected_history=history,
            cursor=None,
        )
        observed = components.storage_decode(records, **pins)
        require_physical_schema(session._connection, observed)
        store_id = identity.store_id if identity is not None else provider.expected_store_id
        require_current_confirmation(observed, expected_store_id=store_id, **pins)
        sql, values = lifecycle.activation_facts_query()
        with closing(
            _activation_rows(session._connection, sql, values, components=components)
        ) as rows:
            activations = lifecycle.decode_activation_facts(rows)
        result = PluginRuntimeCatalogFacts(observed.history, observed.cursor, activations)
    return result
