"""Compose the ancillary dependency and scheduler rows for a single native visit."""

from dataclasses import dataclass, replace

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def visit_head_parts(dialect, reservation_time=None):
    """Two small dependency observations in the ordinary entry admission."""
    from branespace.kernel.domain.agents.sessions.deletion import RESTORED_DELETION_EVENT

    prefix = "[__core__]." if dialect == "sqlserver" else ""
    bind = (
        ":visit_exclusion_kind" if dialect in {"sqlite", "oracle"} else "%(visit_exclusion_kind)s"
    )
    dual = " FROM dual" if dialect == "oracle" else ""
    columns = (
        "v.identity_revision AS visit_identity_revision",
        "v.has_exclusions AS visit_has_exclusions",
    )
    parameters = {"visit_exclusion_kind": RESTORED_DELETION_EVENT}
    expiry = ""
    if reservation_time is not None:
        now = ":receipt_now" if dialect in {"sqlite", "oracle"} else "%(receipt_now)s"
        expiry = (
            f",CASE WHEN EXISTS (SELECT 1 FROM {prefix}command_idempotency WHERE expires_at<={now}) "
            "THEN 1 ELSE 0 END AS has_expired_receipt"
        )
        columns += ("v.has_expired_receipt AS visit_expired_receipt",)
        parameters["receipt_now"] = reservation_time
    return (
        (
            "visit_dependencies AS (SELECT (SELECT revision FROM "
            + prefix
            + "local_identity_fact_state WHERE singleton=1) AS identity_revision, CASE WHEN EXISTS (SELECT 1 FROM "
            + prefix
            + "core_history_deletion_exclusions) OR EXISTS (SELECT 1 FROM "
            + prefix
            + "events WHERE event_type="
            + bind
            + ") THEN 1 ELSE 0 END AS has_exclusions"
            + expiry
            + dual
            + ")",
        ),
        (
            "SELECT 'visit_dependencies' AS record_role,'1' AS record_key,0 AS record_position FROM visit_dependencies",
        ),
        columns,
        ("LEFT JOIN visit_dependencies v ON k.record_role='visit_dependencies'",),
        parameters,
    )


def visit_clock_program(session):
    """Use only a selected, already audited physical clock without another round trip."""
    from branespace.data_layer.common.transactions.fact_readers import installed_fact_components

    if session._expected_revision is None:
        return None
    dialect = type(session).__module__.split(".")[2]
    clock = installed_fact_components(dialect).clock
    lease = getattr(session._connection, "_lease", None)
    owner = None if lease is None else getattr(lease._owner, "_physical_profile_owner", None)
    if dialect == "postgresql":
        return clock
    if owner is None:
        return None
    if dialect == "sqlite" and getattr(owner, "_pins", (None, None))[1] is not None:
        return clock if clock.eligible(session._connection) else None
    if dialect == "oracle" and getattr(owner, "_lifecycle_profile", False):
        return clock if owner._physical_profile(session._connection) is True else None
    if dialect in {"mysql", "sqlserver"} and getattr(owner, "_revision", None) is not None:
        return clock if owner.clock_profile(session._connection) else None
    return None


@dataclass(frozen=True, slots=True)
class VisitInputs:
    clock: object
    runtime_cursor: object
    heads: bool = True
    profile_cursor: object = None
    optional_runtime: bool = False
    optional_profile: bool = False
    work_signal: bool = False
    reservation_time: str | None = None
    private: object | None = None
    worker: object | None = None
    selection_namespace: str | None = None
    tool_readback: object | None = None
    grant_heads: tuple = ()


def visit_parts(dialect, program):
    from branespace.data_layer.common.transactions.fact_readers import ClockComponents
    from branespace.data_layer.common.transactions.query_parts import preparation_frontier_part

    clock = program.clock if type(program) is VisitInputs else program
    reservation_time = program.reservation_time if type(program) is VisitInputs else None
    parts = (
        (visit_head_parts(dialect, reservation_time),)
        if type(program) is not VisitInputs or program.heads
        else ()
    )
    if type(clock) is ClockComponents:
        parts += (clock.parts(),)
    if type(program) is VisitInputs and program.private is not None:
        parts += (program.private.part,)
        if program.private.inputs is not None:
            parts += (program.private.inputs.part,)
        if program.private.route is not None:
            parts += (program.private.route[0],)
        if program.private.model_preset is not None:
            parts += (program.private.model_preset[1],)
    if type(program) is VisitInputs and program.selection_namespace is not None:
        from branespace.data_layer.common.agent_custody.context_journal.records import (
            selection_window_part,
        )

        parts += (selection_window_part(dialect, program.selection_namespace),)
    if type(program) is VisitInputs and program.worker is not None:
        parts += program.worker.parts
    if type(program) is VisitInputs and program.grant_heads:
        from branespace.data_layer.common.transactions.fact_readers import installed_fact_components
        from branespace.data_layer.common.transactions.fact_readers.grants import grant_head_parts

        parts += grant_head_parts(installed_fact_components(dialect), program.grant_heads)
    if type(program) is VisitInputs and program.tool_readback is not None:
        from branespace.data_layer.common.agent_custody.tool_invocations.readback import (
            readback_parts,
        )

        parts += readback_parts(dialect, program.tool_readback)
    if type(program) is VisitInputs and program.work_signal:
        from branespace.data_layer.common.agent_custody.availability.read import work_signal_part

        parts += (work_signal_part(dialect),)
    if type(program) is VisitInputs and program.runtime_cursor is not None:
        parts += (
            preparation_frontier_part(
                program.runtime_cursor,
                0,
                runtime_only=True,
                dialect=dialect,
                namespace="visit_runtime",
                full_event=True,
            ),
        )
    if type(program) is VisitInputs and program.profile_cursor is not None:
        parts += (
            preparation_frontier_part(
                program.profile_cursor,
                0,
                runtime_only=False,
                dialect=dialect,
                namespace="visit_profile",
                full_event=True,
            ),
        )
    return parts


def include_visit_parts(parts, dialect, program):
    for addition in visit_parts(dialect, program):
        parts = (
            *[(*left, *right) for left, right in zip(parts[:4], addition[:4], strict=True)],
            parts[4] | addition[4],
        )
    return parts


def with_visit_heads(observation, records, program):
    from branespace.data_layer.common.transactions.canonical_commands.event_commands import (
        read_stored_event,
    )
    from branespace.data_layer.common.transactions.fact_readers import ClockComponents
    from branespace.data_layer.common.transactions.query_parts import (
        unchanged_preparation_frontiers,
    )

    visit_heads = receipt_expiry = None
    if type(program) is not VisitInputs or program.heads:
        heads = [row for row in records if row["record_role"] == "visit_dependencies"]
        if len(heads) != 1 or heads[0]["record_key"] != "1" or heads[0]["record_position"] != 0:
            raise CoreStorageUnavailable("The admitted visit has ambiguous dependency heads.")
        identity, exclusions = heads[0]["visit_identity_revision"], heads[0]["visit_has_exclusions"]
        if type(program) is VisitInputs and program.reservation_time is not None:
            expired = heads[0]["visit_expired_receipt"]
            if type(expired) is not int or expired not in (0, 1):
                raise CoreStorageUnavailable("Command receipt expiry evidence is invalid.")
            receipt_expiry = program.reservation_time, bool(expired)
        if type(exclusions) is not int or exclusions not in (0, 1):
            raise CoreStorageUnavailable("The admitted visit has invalid exclusion evidence.")
        if type(identity) is not int or not 0 <= identity < 2**63:
            identity = None  # The ordinary identity reader handles missing or malformed heads.
        visit_heads = identity, bool(exclusions)
    clock = None
    clock_program = program.clock if type(program) is VisitInputs else program
    if type(clock_program) is ClockComponents:
        selected = tuple(row for row in records if row["record_role"] == "committed_change")
        clock = (clock_program, clock_program.decode(selected))

    def checked(cursor, namespace, runtime_only, optional):
        if cursor is None:
            return None
        prefix = namespace + "_0_"
        found = tuple(row for row in records if row["record_role"] == prefix + "row")
        if unchanged_preparation_frontiers(
            ((cursor, runtime_only),), found, observation, namespace=namespace
        ):
            if found[0][prefix + "sequence"] is not None:
                try:
                    read_stored_event(
                        {
                            name: found[0][prefix + name]
                            for name in (
                                "id",
                                "sequence",
                                "source",
                                "event_type",
                                "actor_id",
                                "payload_json",
                                "created_at",
                            )
                        }
                    )
                except TypeError, ValueError:
                    if optional:
                        return None
                    raise
            return cursor
        return None

    runtime = profile = work_signal = private_session = model_preset = None
    worker_candidates = input_page = route_page = None
    selection_history = None
    if type(program) is VisitInputs:
        if program.private is not None:
            from branespace.data_layer.common.agent_custody.turns.private_visit import private_rows

            private_session = private_rows(program.private, records)
            if program.private.inputs is not None:
                from branespace.data_layer.common.agent_custody.inputs.snapshot import input_rows

                input_page = input_rows(program.private.inputs, records)
            if program.private.route is not None:
                route = [row for row in records if row["record_role"] == "ctx_route_attempt"]
                identity = program.private.request.routing_attempt_id
                if (
                    len(route) != 1
                    or route[0]["record_key"] != identity
                    or route[0]["record_position"] != 0
                ):
                    raise TransactionScopeError("The selected routing attempt was not acquired.")
                route_page = (
                    identity,
                    {key: route[0]["ra_" + key] for key in program.private.route[1]},
                )
            if program.private.model_preset is not None:
                selected = [row for row in records if row["record_role"] == "visit_model_preset"]
                if (
                    len(selected) != 1
                    or selected[0]["record_position"] != 0
                    or selected[0]["record_key"] != "1"
                ):
                    raise TransactionScopeError("The requested model preset could not be acquired.")
                fields, _ = program.private.model_preset
                model_preset = (
                    program.private.request.model_preset_id,
                    {key: selected[0]["mp_" + key] for key in fields},
                )
        if program.worker is not None:
            from branespace.data_layer.common.agent_custody.turns.private_visit import worker_rows

            worker_candidates = worker_rows(program.worker, records)
        runtime = checked(program.runtime_cursor, "visit_runtime", True, program.optional_runtime)
        profile = checked(program.profile_cursor, "visit_profile", False, program.optional_profile)
        if program.selection_namespace is not None:
            from branespace.data_layer.common.agent_custody.context_journal.records import (
                selected_window_rows,
            )

            selection_history = program.selection_namespace, selected_window_rows(records)
        if program.work_signal:
            from branespace.data_layer.common.agent_custody.availability.read import (
                work_signal_value,
            )

            work_signal = work_signal_value(records)
    grant_heads = ()
    if type(program) is VisitInputs and program.grant_heads:
        from branespace.data_layer.common.transactions.fact_readers.grants import (
            selected_grant_rows,
        )

        grant_heads = tuple(
            (grant, selected_grant_rows(records, index))
            for index, grant in enumerate(program.grant_heads)
        )
    tool_readback = None
    if type(program) is VisitInputs and program.tool_readback is not None:
        from branespace.data_layer.common.agent_custody.tool_invocations.readback import (
            readback_groups,
        )

        tool_readback = readback_groups(records, program.tool_readback)
    return replace(
        observation,
        visit_heads=visit_heads,
        visit_clock=clock,
        visit_runtime=runtime,
        visit_profile=profile,
        work_signal=work_signal,
        receipt_expiry=receipt_expiry,
        private_session=private_session,
        model_preset=model_preset,
        selection_history=selection_history,
        tool_readback=tool_readback,
        grant_heads=grant_heads,
        worker_candidates=worker_candidates,
        input_rows=input_page,
        route_rows=route_page,
    )
