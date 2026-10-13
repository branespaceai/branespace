"""Canonical typed execution policies in the caller's coherent SQLServer session."""

from branespace.data_layer.sqlserver.database.statements import row, rows
from branespace.data_layer.sqlserver.extensions.runtime import SQLServerRuntimeStore
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore, _event
from branespace.data_layer.sqlserver.substrate.settings import _setting, _SettingRows, encode
from branespace.kernel.domain.agents.construction.response_construction_selection import (
    ResponseConstructionSelection,
    ResponseConstructionSelectionRevisionConflict,
    ResponseConstructionSelectionSnapshot,
    response_construction_selection_from_value,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
)
from branespace.kernel.domain.governance.agent_run_policy import (
    HISTORICAL_MAXIMUM_MODEL_ROUNDS,
    AgentRunPolicy,
    AgentRunPolicyRevisionConflict,
    AgentRunPolicySnapshot,
    agent_run_policy_from_value,
    agent_run_policy_snapshot_from_value,
)
from branespace.kernel.domain.governance.computer_delegation_policy import (
    MAX_EXACT_INTEGER,
    ComputerDelegationPolicy,
    ComputerDelegationPolicyRevisionConflict,
    ComputerDelegationPolicySnapshot,
    computer_delegation_policy_from_value,
    validate_policy_revision,
)
from branespace.kernel.domain.substrate.settings import SETTING_EVENT_SOURCE, SETTING_EVENT_TYPE
from branespace.kernel.ports.governance.agent_run_policy import AgentRunPolicyCaptureError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class _CanonicalSettingStore:
    def __init__(self, connection, *, transactions, coordinate):
        self._connection, self._transactions = connection, transactions
        self._coordinate = dict(zip(("scope_type", "scope_id", "key"), coordinate, strict=True))
        self._rows = _SettingRows(connection, transactions)

    def _snapshot_required(self):
        try:
            self._transactions.require_readable(self._connection)
            return
        except TransactionScopeError:
            pass
        raise ValueError("canonical_setting_snapshot_required")

    def _current(self, coordinate=None):
        self._snapshot_required()
        coordinate = self._coordinate if coordinate is None else coordinate
        record = self._rows.get(tuple(coordinate.values()))
        fact = row(
            self._connection,
            (
                "SELECT * FROM events WHERE event_type=%(event_type)s AND ((CASE "
                "[__core__].core_json_type(payload_json,N'$',N'scope_type') WHEN 0 THEN 'null' "
                "WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' WHEN 4 THEN "
                "'array' WHEN 5 THEN 'object' END)='string' AND "
                "CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'scope_"
                "type',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%(sc"
                "ope_type)s) AND (CASE [__core__].core_json_type(payload_json,N'$',N'scope_id')"
                " WHEN 0 THEN 'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN "
                "'boolean' WHEN 4 THEN 'array' WHEN 5 THEN 'object' END)='string' AND "
                "CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'scope_"
                "id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%(scop"
                "e_id)s) AND (CASE [__core__].core_json_type(payload_json,N'$',N'key') WHEN 0 "
                "THEN 'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' "
                "WHEN 4 THEN 'array' WHEN 5 THEN 'object' END)='string' AND "
                "CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'key',N"
                "'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%(key)s)) "
                "ORDER BY sequence DESC OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY"
            ),
            {"event_type": SETTING_EVENT_TYPE} | coordinate,
        )
        if record is None and fact is None:
            return None, None
        if record is None or fact is None:
            raise ValueError("canonical_setting_projection_unavailable")
        setting, event = _setting(record), _event(fact)
        if (
            event.source != SETTING_EVENT_SOURCE
            or event.actor_id != "local.node.operator"
            or not 1 <= event.sequence <= MAX_EXACT_INTEGER
            or encode(event.payload) != encode(coordinate | {"value": setting.value})
        ):
            raise ValueError("canonical_setting_projection_unavailable")
        return setting, event.sequence

    def _write_value(self, value):
        event = SQLServerEventStore(self._connection, self._transactions).append(
            event_type=SETTING_EVENT_TYPE,
            source=SETTING_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload=self._coordinate | {"value": value},
        )
        self._rows.upsert(
            tuple(self._coordinate.values()), encode(value), updated_at=event.created_at
        )
        return event.sequence


class _CanonicalPolicySetting(_CanonicalSettingStore):
    def _replace(self, *, expected_revision, value, scope, conflict):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        validate_policy_revision(expected_revision)
        current = self.inspect()
        if current.revision != expected_revision:
            raise conflict("canonical_setting_revision_conflict")
        if current.revision is not None and current.policy.value() == value:
            return current
        revision = self._write_value(value)
        result = self.inspect()
        if result.policy.value() != value or result.revision != revision:
            raise ValueError("canonical_setting_readback_unavailable")
        return result


class SQLServerResponseConstructionSelectionStore(_CanonicalSettingStore):
    def __init__(self, connection, *, transactions):
        super().__init__(
            connection,
            transactions=transactions,
            coordinate=("app", "response_construction", "selection.v1"),
        )

    def inspect(self) -> ResponseConstructionSelectionSnapshot:
        setting, revision = self._current()
        if setting is None:
            legacy, _ = self._current(
                {"scope_type": "app", "scope_id": "agentic_engine", "key": "run_defaults.v1"}
            )
            if legacy is not None:
                raise ValueError("legacy_agent_run_defaults_migration_required")
        return ResponseConstructionSelectionSnapshot(
            revision,
            ResponseConstructionSelection()
            if setting is None
            else response_construction_selection_from_value(setting.value),
        )

    def replace_selection(self, *, expected_revision, selection, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        ResponseConstructionSelectionSnapshot(expected_revision, selection)
        current = self.inspect()
        if current.revision != expected_revision:
            raise ResponseConstructionSelectionRevisionConflict(
                "response_construction_selection_revision_conflict"
            )
        if current.revision is not None and current.selection == selection:
            return current
        revision = self._write_value(selection.value())
        result = self.inspect()
        if result.selection != selection or result.revision != revision:
            raise ValueError("canonical_setting_readback_unavailable")
        return result


class SQLServerAgentRunPolicyStore(_CanonicalPolicySetting):
    def __init__(self, connection, *, transactions):
        super().__init__(
            connection,
            transactions=transactions,
            coordinate=("capability_policy", "agent.run", "execution.v1"),
        )

    def inspect(self) -> AgentRunPolicySnapshot:
        setting, revision = self._current()
        return AgentRunPolicySnapshot(
            revision,
            AgentRunPolicy() if setting is None else agent_run_policy_from_value(setting.value),
        )

    def replace_policy(self, *, expected_revision, policy, scope=None) -> AgentRunPolicySnapshot:
        if type(policy) is not AgentRunPolicy:
            raise ValueError("agent_run_policy_invalid")
        return self._replace(
            expected_revision=expected_revision,
            value=policy.value(),
            scope=scope,
            conflict=AgentRunPolicyRevisionConflict,
        )

    def read_captured(self, *, run_id, require_capture=False) -> AgentRunPolicySnapshot:
        self._snapshot_required()
        if type(run_id) is not str or not run_id or type(require_capture) is not bool:
            raise AgentRunPolicyCaptureError("agent_run_policy_capture_invalid")
        runtime = SQLServerRuntimeStore(self._connection, self._transactions)
        run = runtime.get_run(run_id)
        job = None if run is None else runtime.get_job(run.job_id)
        if run is None or job is None or job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE:
            raise AgentRunPolicyCaptureError("agent_run_policy_parent_missing")
        run_event = self._creation_event(RUN_CREATED_EVENT_TYPE, "run_id", run.id)
        job_event = self._creation_event(JOB_CREATED_EVENT_TYPE, "job_id", job.id)
        if (
            encode(run_event.payload)
            != encode({"run_id": run.id, "job_id": job.id, "state": "queued"})
            or encode(job_event.payload)
            != encode(
                {
                    "job_id": job.id,
                    "job_type": job.job_type,
                    "state": "queued",
                    "payload": job.payload,
                }
            )
            or job_event.sequence >= run_event.sequence
        ):
            raise AgentRunPolicyCaptureError("agent_run_policy_parent_inconsistent")
        metadata = validate_recorded_sequential_agent_run_job_metadata(job_event.payload["payload"])
        if "agent_run_policy" in metadata:
            return agent_run_policy_snapshot_from_value(metadata["agent_run_policy"])
        if require_capture:
            raise AgentRunPolicyCaptureError("agent_run_policy_capture_missing")
        return AgentRunPolicySnapshot(None, AgentRunPolicy(HISTORICAL_MAXIMUM_MODEL_ROUNDS))

    def _creation_event(self, event_type, field, identity):
        # Field names are these two private literals, not arbitrary JSON paths.
        field = {"job_id": "job_id", "run_id": "run_id"}[field]
        facts = rows(
            self._connection,
            (
                f"SELECT * FROM events WHERE event_type=%(event_type)s AND ((CASE "
                f"[__core__].core_json_type(payload_json,N'$',N'"
                f"{field}"
                f"') WHEN 0 THEN 'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN "
                f"'boolean' WHEN 4 THEN 'array' WHEN 5 THEN 'object' END)='string' AND "
                f"CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'"
                f"{field}"
                f"',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%(identi"
                f"ty)s)) ORDER BY sequence OFFSET 0 ROWS FETCH NEXT 2 ROWS ONLY"
            ),
            {"event_type": event_type, "identity": identity},
        )
        if len(facts) != 1:
            raise AgentRunPolicyCaptureError("agent_run_policy_parent_not_unique")
        event = _event(facts[0])
        if event.source != RUNTIME_EVENT_SOURCE:
            raise AgentRunPolicyCaptureError("agent_run_policy_parent_source_invalid")
        return event


class SQLServerComputerDelegationPolicyStore(_CanonicalPolicySetting):
    def __init__(self, connection, *, transactions):
        super().__init__(
            connection,
            transactions=transactions,
            coordinate=("capability_policy", "computer.execute", "run_delegated.v1"),
        )

    def initialize(self, *, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        self.inspect()
        SQLServerResponseConstructionSelectionStore(
            self._connection, transactions=self._transactions
        ).inspect()

    def inspect(self) -> ComputerDelegationPolicySnapshot:
        setting, revision = self._current()
        if setting is None:
            legacy, _ = self._current(
                {"scope_type": "app", "scope_id": "agentic_engine", "key": "run_defaults.v1"}
            )
            if legacy is not None:
                raise ValueError("legacy_agent_run_defaults_migration_required")
        return ComputerDelegationPolicySnapshot(
            revision,
            ComputerDelegationPolicy()
            if setting is None
            else computer_delegation_policy_from_value(setting.value),
        )

    def replace_policy(
        self, *, expected_revision, policy, scope=None
    ) -> ComputerDelegationPolicySnapshot:
        if type(policy) is not ComputerDelegationPolicy:
            raise ValueError("computer_delegation_policy_invalid")
        return self._replace(
            expected_revision=expected_revision,
            value=policy.value(),
            scope=scope,
            conflict=ComputerDelegationPolicyRevisionConflict,
        )
