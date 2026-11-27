"""Native generic Settings and canonical typed policy projections."""

import json

from psycopg.pq import TransactionStatus

from branespace.data_layer.common.agent_custody.graph_sets.run_policy import read_captured_policy
from branespace.data_layer.postgresql.governance.composition.reads import UTC_NOW, encode
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore, _event
from branespace.kernel.domain.agents.construction.response_construction_selection import (
    ResponseConstructionSelection,
    ResponseConstructionSelectionRevisionConflict,
    ResponseConstructionSelectionSnapshot,
    response_construction_selection_from_value,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_DOCUMENT_KEY,
    PLUGIN_SETTINGS_SCOPE_TYPE,
    is_plugin_settings_document_coordinate,
)
from branespace.kernel.domain.governance.agent_run_policy import (
    AgentRunPolicy,
    AgentRunPolicyRevisionConflict,
    AgentRunPolicySnapshot,
    agent_run_policy_from_value,
)
from branespace.kernel.domain.governance.computer_delegation_policy import (
    MAX_EXACT_INTEGER,
    ComputerDelegationPolicy,
    ComputerDelegationPolicyRevisionConflict,
    ComputerDelegationPolicySnapshot,
    computer_delegation_policy_from_value,
    validate_policy_revision,
)
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
    to_json_compatible,
)
from branespace.kernel.domain.substrate.settings import (
    SETTING_EVENT_SOURCE,
    SETTING_EVENT_TYPE,
    Setting,
    SettingsValidationError,
    require_non_empty,
    validate_setting_value,
)


class PostgreSQLSettingsReader:
    def __init__(self, connection):
        self._connection = connection

    def list_for_scope(self, *, scope_type: str, scope_id: str, limit: int) -> tuple[Setting, ...]:
        scope_type = require_non_empty("scope_type", scope_type)
        scope_id = require_non_empty("scope_id", scope_id)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise SettingsValidationError("limit must be between 1 and 100.")
        rows = self._connection.execute(
            "SELECT scope_type, scope_id, key, value_json, created_at, updated_at FROM settings "
            "WHERE scope_type = %s AND scope_id = %s "
            'AND NOT (scope_type = %s AND key = %s) ORDER BY key COLLATE "C" LIMIT %s',
            (scope_type, scope_id, PLUGIN_SETTINGS_SCOPE_TYPE, PLUGIN_SETTINGS_DOCUMENT_KEY, limit),
        ).fetchall()
        return tuple(_setting(row) for row in rows)


class PostgreSQLSettingsStore(PostgreSQLSettingsReader):
    def __init__(self, connection, transactions):
        super().__init__(connection)
        self._transactions = transactions

    def set_value(self, *, scope_type, scope_id, key, value) -> None:
        coordinate = _generic_coordinate(scope_type, scope_id, key)
        validate_setting_value(coordinate[2], value)
        value_json = encode(value)
        self._transactions.require_writable(self._connection)
        self._connection.execute(
            "INSERT INTO settings (scope_type, scope_id, key, value_json) VALUES (%s,%s,%s,%s) "
            "ON CONFLICT (scope_type, scope_id, key) DO UPDATE SET "
            "value_json=excluded.value_json, updated_at=" + UTC_NOW,
            (*coordinate, value_json),
        )

    def get(self, *, scope_type, scope_id, key) -> Setting | None:
        coordinate = _generic_coordinate(scope_type, scope_id, key)
        row = self._connection.execute(
            "SELECT scope_type, scope_id, key, value_json, created_at, updated_at FROM settings "
            "WHERE scope_type=%s AND scope_id=%s AND key=%s",
            coordinate,
        ).fetchone()
        return None if row is None else _setting(row)


def _generic_coordinate(scope_type, scope_id, key):
    coordinate = (
        require_non_empty("scope_type", scope_type),
        require_non_empty("scope_id", scope_id),
        require_non_empty("key", key),
    )
    if is_plugin_settings_document_coordinate(scope_type=coordinate[0], key=coordinate[2]):
        raise SettingsValidationError(
            "plugin settings documents require the typed plugin settings store."
        )
    return coordinate


def _setting(row):
    try:
        value = to_json_compatible(
            json.loads(row["value_json"], object_pairs_hook=json_object_without_duplicate_keys)
        )
        return Setting(
            scope_type=row["scope_type"],
            scope_id=row["scope_id"],
            key=row["key"],
            value=value,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
    except TypeError, ValueError, RecursionError:
        pass
    # Do not chain a JSON decoder's retained source text into diagnostics.
    raise SettingsValidationError("settings registry contains invalid data.")


class _CanonicalSettingStore:
    """Native canonical Setting reads/writes for the typed owners below."""

    def __init__(self, connection, *, transactions, coordinate):
        self._connection, self._transactions = connection, transactions
        self._coordinate = dict(zip(("scope_type", "scope_id", "key"), coordinate, strict=True))

    def _snapshot_required(self):
        if self._transactions._connection is not self._connection:
            raise ValueError("canonical_setting_session_mismatch")
        if self._connection.info.transaction_status != TransactionStatus.INTRANS:
            raise ValueError("canonical_setting_snapshot_required")
        if self._transactions._scope is not None:
            self._transactions.require_writable(self._connection)
            return
        mode = self._connection.execute(
            "SELECT current_setting('transaction_isolation') AS isolation, "
            "current_setting('transaction_read_only') AS read_only"
        ).fetchone()
        if mode["isolation"] != "repeatable read" or mode["read_only"] != "on":
            raise ValueError("canonical_setting_snapshot_required")

    def _current(self, coordinate=None):
        self._snapshot_required()
        coordinate = self._coordinate if coordinate is None else coordinate
        from branespace.data_layer.common.transactions.fact_readers.settings import current_setting

        observed = current_setting(
            self,
            coordinate,
            dialect="postgresql",
            decode_setting=_setting,
            decode_event=_event,
            encode=encode,
        )
        if observed is not NotImplemented:
            return observed
        row = self._connection.execute(
            "SELECT * FROM settings WHERE scope_type = %s AND scope_id = %s AND key = %s",
            tuple(coordinate.values()),
        ).fetchone()
        fact = self._connection.execute(
            "SELECT * FROM events WHERE event_type = %s "
            "AND (payload_json::jsonb->>'scope_type') COLLATE \"C\" = %s "
            "AND (payload_json::jsonb->>'scope_id') COLLATE \"C\" = %s "
            "AND (payload_json::jsonb->>'key') COLLATE \"C\" = %s ORDER BY sequence DESC LIMIT 1",
            (SETTING_EVENT_TYPE, *coordinate.values()),
        ).fetchone()
        if row is None and fact is None:
            return None, None
        if row is None or fact is None:
            raise ValueError("canonical_setting_projection_unavailable")
        setting, event = _setting(row), _event(fact)
        if (
            event.source != SETTING_EVENT_SOURCE
            or event.actor_id != "local.node.operator"
            or not 1 <= event.sequence <= MAX_EXACT_INTEGER
            or json.dumps(to_json_compatible(event.payload), sort_keys=True, allow_nan=False)
            != json.dumps(
                coordinate | {"value": to_json_compatible(setting.value)},
                sort_keys=True,
                allow_nan=False,
            )
        ):
            raise ValueError("canonical_setting_projection_unavailable")
        return setting, event.sequence

    def _write_value(self, value):
        event = PostgreSQLEventStore(self._connection, self._transactions).append(
            event_type=SETTING_EVENT_TYPE,
            source=SETTING_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload=self._coordinate | {"value": value},
        )
        self._connection.execute(
            "INSERT INTO settings(scope_type, scope_id, key, value_json, updated_at) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT(scope_type, scope_id, key) DO UPDATE "
            "SET value_json = excluded.value_json, updated_at = excluded.updated_at",
            (
                *self._coordinate.values(),
                json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False),
                event.created_at,
            ),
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
        sequence = self._write_value(value)
        result = self.inspect()
        if result.policy.value() != value or result.revision != sequence:
            raise ValueError("canonical_setting_readback_unavailable")
        return result


class PostgreSQLResponseConstructionSelectionStore(_CanonicalSettingStore):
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
        sequence = self._write_value(selection.value())
        result = self.inspect()
        if result.selection != selection or result.revision != sequence:
            raise ValueError("canonical_setting_readback_unavailable")
        return result


class PostgreSQLAgentRunPolicyStore(_CanonicalPolicySetting):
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

    def read_captured(self, *, run_id, require_capture=False) -> AgentRunPolicySnapshot:
        self._snapshot_required()
        return read_captured_policy(
            self._connection,
            run_id=run_id,
            require_capture=require_capture,
            dialect="postgresql",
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


class PostgreSQLComputerDelegationPolicyStore(_CanonicalPolicySetting):
    def __init__(self, connection, *, transactions):
        super().__init__(
            connection,
            transactions=transactions,
            coordinate=("capability_policy", "computer.execute", "run_delegated.v1"),
        )

    def initialize(self, *, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        self.inspect()
        PostgreSQLResponseConstructionSelectionStore(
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
