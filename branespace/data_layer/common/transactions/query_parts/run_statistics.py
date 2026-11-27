"""A separately admitted, statement-consistent read of optional per-Run usage."""

from branespace.data_layer.common.transactions.fact_readers import (
    MAX_FACT_ROWS,
    closed_payload_rows,
    installed_fact_components,
)
from branespace.data_layer.common.transactions.observations import fixed_storage_acquisition
from branespace.kernel.domain.substrate.native_stats import (
    INPUT_TOKENS,
    OUTPUT_TOKENS,
    NativeStatsAggregate,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable

_COUNTS = ("input_tokens", "output_tokens", "attempted_calls", "reported_calls", "incomplete_calls")


def aggregate_usage(scopes, rows, *, indexed):
    result = {scope.invocation_id: NativeStatsAggregate({}, 0, 0, 0) for scope in scopes}
    seen = set()
    for row in rows:
        if indexed:
            index = row["root_index"]
            if type(index) is not int or not 1 <= index <= len(scopes):
                raise CoreStorageUnavailable("Run statistics returned an unknown scope.")
            identity = scopes[index - 1].invocation_id
        else:
            identity = row["root_id"]
        if identity not in result or identity in seen:
            raise CoreStorageUnavailable("Run statistics returned an ambiguous scope.")
        seen.add(identity)
        values = {
            metric: int(row[key])
            for metric, key in (
                (INPUT_TOKENS, "input_tokens"),
                (OUTPUT_TOKENS, "output_tokens"),
            )
            if row[key] is not None
        }
        result[identity] = NativeStatsAggregate(values, *(int(row[name]) for name in _COUNTS[2:]))
    return result


def admitted_run_usage(repository, scopes, *, dialect, ctes, totals, parameters):
    provider = repository._stats_reader
    revision = provider.expected_revision
    if (
        revision is None
        or revision != repository._revision
        or revision.identity != repository._identity
        or provider.expected_history != repository._history
    ):
        raise CoreStorageUnavailable("Run statistics changed their storage selection.")
    history = provider.expected_history or CoreHistoryAdmission(
        revision.identity, revision.identity.history_id
    )
    indexed = dialect in ("mysql", "oracle", "sqlserver")
    root = "root_index" if indexed else "root_id"
    key, position = ("'1'", root) if indexed else (root, "0")
    match = "k.record_position" if indexed else "k.record_key"
    columns = (root, *_COUNTS)
    part = (
        (ctes, "usage_totals AS (" + totals + ")"),
        (
            f"SELECT 'run_usage' AS record_role,{key} AS record_key,{position} AS record_position FROM usage_totals",
        ),
        tuple(f"u.{name} AS usage_{name}" for name in columns),
        (f"LEFT JOIN usage_totals u ON k.record_role='run_usage' AND u.{root}={match}",),
        parameters,
    )
    with fixed_storage_acquisition(
        provider, dialect=dialect, expected_history=history, single_statement=True
    ) as session:
        _, _, rows = closed_payload_rows(
            session,
            installed_fact_components(dialect),
            history,
            (part,),
            previous_clock=None,
            maximum_rows=MAX_FACT_ROWS,
            retain=False,
        )
        if any(
            row["record_role"] != "run_usage"
            or row["usage_" + root] != row["record_position" if indexed else "record_key"]
            for row in rows
        ):
            raise CoreStorageUnavailable("Run statistics returned inconsistent coordinates.")
        result = aggregate_usage(
            scopes,
            ({name: row["usage_" + name] for name in columns} for row in rows),
            indexed=indexed,
        )
    return result
