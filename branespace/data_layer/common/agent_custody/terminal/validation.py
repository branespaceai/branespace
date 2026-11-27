"""Read one single-Move lifecycle, its direct grants and the publication cursor together."""

from dataclasses import dataclass
from importlib import import_module

from branespace.data_layer.common.transactions.admission import (
    closed_fact_session,
    read_history_pin,
)
from branespace.data_layer.common.transactions.fact_readers import (
    closed_components,
    decode_runtime_authority_records,
    fixed_fact_program,
    runtime_authority_inputs,
    runtime_authority_payload_parts,
)
from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest
from branespace.kernel.services.agent_runs.facts import (
    AgentRunLifecycleIdentity,
    classify_single_move_evidence,
    single_move_window_selectors,
)


def model_window_part(tables, select, names, parameters):
    prefix = (
        *tables,
        "model_path AS (" + select + ")",
        "model_validation AS (SELECT p.*,ROW_NUMBER() OVER "
        "(ORDER BY part,sequence,edge_id,member_position) AS rn FROM model_path p)",
    )
    keys = (
        "SELECT 'model_validation' AS record_role,'1' AS record_key,rn AS record_position "
        "FROM model_validation",
    )
    return (
        prefix,
        keys,
        [f"mv.{name} AS mv_{name}" for name in names],
        (
            "LEFT JOIN model_validation mv ON k.record_role='model_validation' AND mv.rn=k.record_position",
        ),
        parameters,
    )


def split_model_window(rows, names):
    others, lifecycle = [], []
    for row in rows:
        if row["record_role"] == "model_validation":
            lifecycle.append((row["record_position"], {name: row["mv_" + name] for name in names}))
        else:
            others.append(row)
    return others, [record for _, record in sorted(lifecycle, key=lambda entry: entry[0])]


def read_selected_model_evidence(session, locator, dialect, owner):
    native = import_module(
        f"branespace.data_layer.{dialect}.extensions.runtime"
        + (".store" if dialect == "sqlite" else "")
    )
    runtime = session.runtime
    if (
        type(locator) is not AgentRunLifecycleIdentity
        or type(runtime) is not native._INITIAL_RUNTIME_IMPLEMENTATIONS[0]
        or runtime._connection is not session._connection
        or getattr(runtime.read_single_move_evidence, "__func__", None)
        is not native._MODEL_EVIDENCE_READER
    ):
        return NotImplemented
    roots, windows, children = single_move_window_selectors(locator)
    evidence = runtime.read_single_move_evidence(
        locator.job_id,
        events=session.events,
        roots=roots,
        windows=windows,
        child_types=children,
        relations=session.relations,
        move_id=locator.move_id,
        _admission=owner,
    )
    return (
        NotImplemented
        if evidence is NotImplemented
        else classify_single_move_evidence(locator, evidence)
    )


def native_validation_current(session, dialect):
    from branespace.data_layer.common.agent_custody.terminal.run_events import _original_relations
    from branespace.data_layer.common.agent_custody.tool_invocations.pending_inputs import (
        for_reader,
    )

    runtime = import_module(
        f"branespace.data_layer.{dialect}.extensions.runtime"
        + (".store" if dialect == "sqlite" else "")
    )
    events = import_module(
        f"branespace.data_layer.{dialect}.substrate.events"
        + (".store" if dialect == "sqlite" else "")
    )
    stores = (
        (
            session.runtime,
            runtime._INITIAL_RUNTIME_IMPLEMENTATIONS[0],
            runtime._SINGLE_MOVE_READERS,
        ),
        (session.events, events._MODEL_EVENT_STORE, events._MODEL_EVENT_READERS),
    )
    return (
        all(
            type(store) is cls
            and store._connection is session._connection
            and all(
                getattr(getattr(store, name), "__func__", None) is method
                for name, method in readers
            )
            for store, cls, readers in stores
        )
        and getattr(session.runtime.read_single_move_evidence, "__func__", None)
        is runtime._MODEL_EVIDENCE_READER
        and _original_relations(session.relations, session._connection, dialect)
        and (
            dialect not in {"sqlite", "oracle", "postgresql"} or for_reader(session.runtime) is None
        )
    )


@dataclass(slots=True)
class _RunAdmission:
    session: object
    request: RuntimeAuthorityRequest
    components: object
    facts: object = None

    def read(self, tables, select, names, parameters):
        part = model_window_part(tables, select, names, parameters)
        grant_parts = runtime_authority_payload_parts(self.request, components=self.components)
        rows, observations = runtime_authority_inputs(
            self.session,
            self.request,
            self.components,
            (*grant_parts, part),
            independent_owners=True,
        )
        grants, lifecycle = split_model_window(rows, names)
        self.facts = decode_runtime_authority_records(
            self.request,
            grants,
            observations,
            components=self.components,
            permission_store=self.session.permissions,
        )
        return lifecycle


def read_model_run_admission(provider, request, locator, *, dialect):
    if (
        type(locator) is not AgentRunLifecycleIdentity
        or type(request) is not RuntimeAuthorityRequest
        or len(request.runtime_cursors) != 1
        or not 1 <= len(request.scoped_grants) <= 4
        or request.include_identity
        or request.settings_plugin_ids
        or request.permission_request is not None
    ):
        return NotImplemented
    components = closed_components(provider, dialect)
    if not fixed_fact_program(components):
        return NotImplemented
    history = read_history_pin(provider.expected_history, request.history)
    with closed_fact_session(provider, history, components) as session:
        if type(session.scoped_permissions) is not components.pair_readers[1]:
            return NotImplemented
        owner = _RunAdmission(session, request, components)
        result = read_selected_model_evidence(session, locator, dialect, owner)
        if result is NotImplemented or owner.facts is None:
            return NotImplemented
        return owner.facts, result


class _WriterRunReceipt:
    def __init__(self, phase, components, extra_parts=(), extra_bound=0):
        self.phase, self.components = phase, components
        self.extra_parts, self.extra_bound = extra_parts, extra_bound
        self.extra_rows = None

    def read(self, tables, select, names, parameters):
        from branespace.data_layer.common.agent_custody.terminal.run_events import _LIMIT
        from branespace.data_layer.common.transactions.admission import writer_receipt_records
        from branespace.data_layer.common.transactions.query_parts import statement

        part = model_window_part(tables, select, names, parameters)
        limit = _LIMIT + 1 + self.extra_bound
        parts = (part, *self.extra_parts)
        rows = writer_receipt_records(self.phase, self.components, parts, limit)
        if rows is NotImplemented:
            sql, values = statement(
                parts, dialect=self.components.dialect, maximum_rows=limit, independent_owners=True
            )
            rows = self.components.read(self.phase.session._connection, sql, values)
        self.extra_rows, lifecycle = split_model_window(rows, names)
        return lifecycle


def closing_command_rows(writer, locator, part, names, bound):
    """One post-trigger observation for both the issued writes and the terminal Run classifier."""
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    phase = getattr(writer.transactions, "_storage_phase", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.scope is None
        or phase.session._connection is not writer.connection
    ):
        return NotImplemented
    components = getattr(phase.session, "_fact_components", None)
    if not fixed_fact_program(components):
        return NotImplemented
    cut = phase.read_checkpoint(phase.scope)
    owner = _WriterRunReceipt(phase, components, (part,), bound)
    result = read_selected_model_evidence(phase.session, locator, writer.dialect, owner)
    if result is NotImplemented or owner.extra_rows is None:
        return NotImplemented
    phase.require_read_unchanged(phase.scope, cut)
    # Even callers that replace a participant after this read must use that
    # participant. Store only inside this writer, with its actual mutation witness.
    phase._terminal_classification = (locator, cut, result)
    rows = sorted(owner.extra_rows, key=lambda row: row["record_position"])
    return [{name: row["command_" + name] for name in names} for row in rows]


def read_terminal_run_receipt(session, locator, scope, *, dialect):
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    phase = getattr(session.transactions, "_storage_phase", None)
    components = getattr(session, "_fact_components", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.session is not session
        or phase.scope is not scope
        or scope is None
        or not fixed_fact_program(components)
    ):
        return NotImplemented
    cut = phase.read_checkpoint(scope)
    previous = getattr(phase, "_terminal_classification", None)
    if previous is not None:
        phase._terminal_classification = None
        if previous[:2] == (locator, cut) and native_validation_current(session, dialect):
            return previous[2]
    receipt = read_selected_model_evidence(
        session, locator, dialect, _WriterRunReceipt(phase, components)
    )
    phase.require_read_unchanged(scope, cut)
    return receipt
