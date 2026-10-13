"""Canonical typed execution policies in the caller's coherent MySQL session."""

from branespace.data_layer.mysql.database.statements import row, rows
from branespace.data_layer.mysql.extensions.runtime import MySQLRuntimeStore
from branespace.data_layer.mysql.substrate.events import MySQLEventStore, _event
from branespace.data_layer.mysql.substrate.settings import _setting, _SettingRows, encode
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
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.scope_type')) COLLATE "
                "utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN "
                "'number' WHEN 'DECIMAL' THEN 'number' ELSE "
                "LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$.scope_type')) COLLATE "
                "utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(payload_js"
                "on, '$.scope_type')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = "
                "%(scope_type)s AND (CASE (JSON_TYPE(JSON_EXTRACT(payload_json, "
                "'$.scope_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' "
                "WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE "
                "LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$.scope_id')) COLLATE "
                "utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(payload_js"
                "on, '$.scope_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = "
                "%(scope_id)s AND (CASE (JSON_TYPE(JSON_EXTRACT(payload_json, '$.key')) "
                "COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN "
                "'number' WHEN 'DECIMAL' THEN 'number' ELSE "
                "LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$.key')) COLLATE "
                "utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(payload_js"
                "on, '$.key')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = "
                "%(key)s) ORDER BY sequence DESC LIMIT 1"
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
        event = MySQLEventStore(self._connection, self._transactions).append(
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


class MySQLResponseConstructionSelectionStore(_CanonicalSettingStore):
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


class MySQLAgentRunPolicyStore(_CanonicalPolicySetting):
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
        runtime = MySQLRuntimeStore(self._connection, self._transactions)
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
                f"(JSON_TYPE(JSON_EXTRACT(payload_json, '$."
                f"{field}"
                f"')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' "
                f"THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE "
                f"LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$."
                f"{field}"
                f"')) COLLATE utf8mb4_0900_bin)) END)='string' AND "
                f"(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$."
                f"{field}"
                f"')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = %(identity)s) "
                f"ORDER BY sequence LIMIT 2"
            ),
            {"event_type": event_type, "identity": identity},
        )
        if len(facts) != 1:
            raise AgentRunPolicyCaptureError("agent_run_policy_parent_not_unique")
        event = _event(facts[0])
        if event.source != RUNTIME_EVENT_SOURCE:
            raise AgentRunPolicyCaptureError("agent_run_policy_parent_source_invalid")
        return event


class MySQLComputerDelegationPolicyStore(_CanonicalPolicySetting):
    def __init__(self, connection, *, transactions):
        super().__init__(
            connection,
            transactions=transactions,
            coordinate=("capability_policy", "computer.execute", "run_delegated.v1"),
        )

    def initialize(self, *, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        self.inspect()
        MySQLResponseConstructionSelectionStore(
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
