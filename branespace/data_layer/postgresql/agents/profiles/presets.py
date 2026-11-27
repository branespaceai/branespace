"""Native saved Profile projections in the caller's serialized session."""

from branespace.data_layer.common.agent_custody.routing_profiles.access import RoutingAccess
from branespace.data_layer.common.agent_custody.routing_profiles.current import (
    RoutingCurrentProjection,
)
from branespace.data_layer.common.transactions.canonical_commands.event_commands import (
    read_stored_event,
)
from branespace.data_layer.postgresql.agents.profiles.routing_fields import RoutingProfileFields
from branespace.data_layer.postgresql.governance.composition.reads import (
    authority_snapshot,
    decode,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    AgentRunCompositionPresetDefault,
    AgentRunCompositionPresetDocument,
    AgentRunCompositionPresetRecord,
    AgentRunCompositionPresetStatus,
    AgentRunCompositionPresetValidationError,
    validate_preset_id,
    validate_preset_revision,
    validate_timestamp,
)
from branespace.kernel.domain.agents.presets.routing_presets import (
    ROUTING_PROFILE_EVENT_SOURCE,
    RoutingProfileRecord,
)
from branespace.kernel.services.composition_presets.routing import (
    validate_routing_profile_transition,
)


class PostgreSQLAgentRunCompositionPresetStore:
    def __init__(self, connection, transactions: PostgreSQLUnitOfWork):
        self._connection = connection
        self._transactions = transactions

    def create(self, *, preset_id, document, revision, timestamp):
        self._transactions.require_writable(self._connection)
        record = _active(preset_id, document, revision, timestamp, timestamp)
        self._connection.execute(
            """INSERT INTO agent_run_model_only_composition_presets
            (preset_id, display_name, agent_provider_id, agent_provider_plugin_id,
             model_provider_id, model_provider_plugin_id, model_id,
             compaction_provider_id, compaction_provider_plugin_id, revision, status,
             created_at, updated_at, deleted_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'active', %s, %s, NULL)""",
            (
                record.preset_id,
                *_document_values(record.document),
                record.revision,
                record.created_at,
                record.updated_at,
            ),
        )
        return self._required(record.preset_id)

    def replace(self, *, preset_id, document, revision, timestamp):
        self._transactions.require_writable(self._connection)
        current = self._required(validate_preset_id(preset_id))
        record = _active(current.preset_id, document, revision, current.created_at, timestamp)
        cursor = self._connection.execute(
            """UPDATE agent_run_model_only_composition_presets SET
            display_name = %s, agent_provider_id = %s, agent_provider_plugin_id = %s,
            model_provider_id = %s, model_provider_plugin_id = %s, model_id = %s,
            compaction_provider_id = %s, compaction_provider_plugin_id = %s,
            revision = %s, status = 'active', updated_at = %s, deleted_at = NULL
            WHERE preset_id = %s AND status = 'active'""",
            (
                *_document_values(record.document),
                record.revision,
                record.updated_at,
                record.preset_id,
            ),
        )
        if cursor.rowcount != 1:
            raise AgentRunCompositionPresetValidationError(
                "active composition preset was not replaced."
            )
        return self._required(record.preset_id)

    def mark_deleted(self, *, preset_id, revision, timestamp):
        self._transactions.require_writable(self._connection)
        preset_id = validate_preset_id(preset_id)
        revision = validate_preset_revision(revision)
        timestamp = validate_timestamp(timestamp)
        cursor = self._connection.execute(
            """UPDATE agent_run_model_only_composition_presets SET revision = %s,
            status = 'deleted', updated_at = %s, deleted_at = %s
            WHERE preset_id = %s AND status = 'active'""",
            (revision, timestamp, timestamp, preset_id),
        )
        if cursor.rowcount != 1:
            raise AgentRunCompositionPresetValidationError(
                "active composition preset was not deleted."
            )
        return self._required(preset_id)

    def get(self, preset_id):
        from branespace.data_layer.common.agent_custody.currentness.profiles import (
            admitted_preset_projection,
        )

        preset_id = validate_preset_id(preset_id)
        observed = admitted_preset_projection(self, preset_id, _record)
        if observed is not NotImplemented:
            return observed
        row = self._connection.execute(
            "SELECT * FROM agent_run_model_only_composition_presets WHERE preset_id = %s",
            (preset_id,),
        ).fetchone()
        return None if row is None else _record(row)

    def get_with_latest_event(self, preset_id):
        from branespace.data_layer.common.agent_custody.currentness.profiles import (
            model_preset_with_event,
        )

        return model_preset_with_event(
            self,
            preset_id,
            dialect="postgresql",
            head=_LATEST_PRESET_EVENT,
            kinds=_MUTATION_TYPES,
            projection=_record,
            event=read_stored_event,
            readers=_MODEL_PRESET_READERS,
        )

    def latest_event(self, preset_id):
        row = self._connection.execute(
            _LATEST_PRESET_EVENT,
            (*_MUTATION_TYPES, validate_preset_id(preset_id)),
        ).fetchone()
        return None if row is None else read_stored_event(row)

    def list_latest_events(self, *, limit, after_preset_id):
        if type(limit) is not int or not 1 <= limit <= 101:
            raise AgentRunCompositionPresetValidationError("limit must be between 1 and 101.")
        after = "" if after_preset_id is None else validate_preset_id(after_preset_id)
        rows = self._connection.execute(
            """WITH heads AS (
                SELECT id, (payload_json::jsonb->>'preset_id') COLLATE "C" AS preset_id,
                    ROW_NUMBER() OVER (
                        PARTITION BY (payload_json::jsonb->>'preset_id') COLLATE "C" ORDER BY sequence DESC
                    ) AS position
                FROM events WHERE event_type IN (%s, %s, %s)
            ) SELECT e.* FROM heads h JOIN events e ON e.id=h.id
              WHERE h.position=1 AND h.preset_id > %s ORDER BY h.preset_id LIMIT %s""",
            (*_MUTATION_TYPES, after, limit),
        ).fetchall()
        return tuple(read_stored_event(row) for row in rows)

    def list_records(self, *, limit, after_preset_id, include_deleted):
        if type(limit) is not int or not 1 <= limit <= 101:
            raise AgentRunCompositionPresetValidationError("limit must be between 1 and 101.")
        after = None if after_preset_id is None else validate_preset_id(after_preset_id)
        conditions, values = [], []
        if not include_deleted:
            conditions.append("status = 'active'")
        if after is not None:
            conditions.append("preset_id > %s")
            values.append(after)
        where = "" if not conditions else " WHERE " + " AND ".join(conditions)
        rows = self._connection.execute(
            "SELECT * FROM agent_run_model_only_composition_presets"
            + where
            + " ORDER BY preset_id LIMIT %s",
            (*values, limit),
        ).fetchall()
        return tuple(_record(row) for row in rows)

    def set_default(self, *, preset_id, preset_revision, timestamp):
        self._transactions.require_writable(self._connection)
        value = AgentRunCompositionPresetDefault(
            preset_id=preset_id,
            preset_revision=preset_revision,
            set_at=timestamp,
        )
        preset = self._required(value.preset_id)
        if (
            preset.status is not AgentRunCompositionPresetStatus.ACTIVE
            or preset.revision != value.preset_revision
        ):
            raise AgentRunCompositionPresetValidationError(
                "default composition preset is not current and active."
            )
        self._connection.execute(
            """INSERT INTO agent_run_model_only_composition_preset_default
            (singleton, preset_id, preset_revision, set_at) VALUES (1, %s, %s, %s)
            ON CONFLICT(singleton) DO UPDATE SET preset_id = excluded.preset_id,
            preset_revision = excluded.preset_revision, set_at = excluded.set_at""",
            (value.preset_id, value.preset_revision, value.set_at),
        )
        stored = self.get_default()
        if stored is None:
            raise AgentRunCompositionPresetValidationError(
                "composition preset default was not persisted."
            )
        return stored

    def get_default(self):
        row = self._connection.execute(
            "SELECT preset_id, preset_revision, set_at "
            "FROM agent_run_model_only_composition_preset_default WHERE singleton = 1"
        ).fetchone()
        if row is None:
            return None
        value = AgentRunCompositionPresetDefault(**row)
        if self._required(value.preset_id).status is not AgentRunCompositionPresetStatus.ACTIVE:
            raise AgentRunCompositionPresetValidationError(
                "composition preset default references a deleted preset."
            )
        return value

    def clear_default(self):
        self._transactions.require_writable(self._connection)
        self._connection.execute(
            "DELETE FROM agent_run_model_only_composition_preset_default WHERE singleton = 1"
        )

    def _required(self, preset_id):
        record = self.get(preset_id)
        if record is None:
            raise AgentRunCompositionPresetValidationError("composition preset was not persisted.")
        return record


def _document_values(document):
    return (
        document.display_name,
        document.agent_provider_id,
        document.agent_provider_plugin_id,
        document.model_provider_id,
        document.model_provider_plugin_id,
        document.model_id,
        document.compaction_provider_id,
        document.compaction_provider_plugin_id,
    )


def _active(preset_id, document, revision, created_at, updated_at):
    return AgentRunCompositionPresetRecord(
        preset_id=preset_id,
        document=document,
        revision=revision,
        status=AgentRunCompositionPresetStatus.ACTIVE,
        created_at=created_at,
        updated_at=updated_at,
        deleted_at=None,
    )


def _record(row):
    document = AgentRunCompositionPresetDocument(
        **{
            name: row[name]
            for name in (
                "display_name",
                "agent_provider_id",
                "agent_provider_plugin_id",
                "model_provider_id",
                "model_provider_plugin_id",
                "model_id",
                "compaction_provider_id",
                "compaction_provider_plugin_id",
            )
        }
    )
    return AgentRunCompositionPresetRecord(
        preset_id=row["preset_id"],
        document=document,
        revision=row["revision"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        deleted_at=row["deleted_at"],
    )


_MUTATION_TYPES = (
    AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
)


class PostgreSQLRoutingProfileStore:
    def __init__(self, connection, transactions: PostgreSQLUnitOfWork):
        self._connection = connection
        self._fields = RoutingProfileFields(connection, transactions)
        self._transactions = transactions
        access = RoutingAccess(connection, "postgresql")
        self._current = RoutingCurrentProjection(
            connection,
            self._fields,
            dialect="postgresql",
            read=access.read,
            execute=access.write,
            event=access.event,
        )

    def get(self, profile_id):
        with authority_snapshot(self._connection, self._transactions):
            return self._current.read_in_session(self, profile_id)

    def audit(self, profile_id):
        """Explicitly validate all superseded revisions and current projection."""
        validate_preset_id(profile_id)
        with authority_snapshot(self._connection, self._transactions):
            projected = self._fields.read(profile_id)
            canonical = self._canonical(profile_id)
            if projected != canonical or self._current.get(profile_id) != canonical:
                raise ValueError("Routing Profile canonical projection disagrees.")
            return canonical

    def _canonical(self, profile_id, until_sequence=None):
        canonical = None
        query = (
            "SELECT sequence,event_type,payload_json FROM events WHERE source=%s "
            + "AND (payload_json::jsonb->>'profile_id') COLLATE \"C\"=%s"
        )
        values = [ROUTING_PROFILE_EVENT_SOURCE, profile_id]
        if until_sequence is not None:
            query += " AND sequence<=%s"
            values.append(until_sequence)
        with self._connection.cursor() as cursor:
            cursor.execute(query + " ORDER BY sequence", values)
            for event in cursor:
                canonical = validate_routing_profile_transition(
                    profile_id,
                    canonical,
                    event_type=event["event_type"],
                    payload=decode(event["payload_json"]),
                )
        return canonical

    def save(self, record):
        self._transactions.require_writable(self._connection)
        if type(record) is not RoutingProfileRecord:
            raise ValueError("Invalid routing Profile record.")
        self._current.save(record)

    def list_records(self, *, limit, after_profile_id=None, include_deleted=False):
        with authority_snapshot(self._connection, self._transactions):
            return self._current.list_records(
                limit=limit, after_profile_id=after_profile_id, include_deleted=include_deleted
            )

    def record_at_event(self, event_id):
        with authority_snapshot(self._connection, self._transactions):
            row = self._connection.execute(
                "SELECT sequence,event_type,payload_json FROM events WHERE id=%s AND source=%s",
                (event_id, ROUTING_PROFILE_EVENT_SOURCE),
            ).fetchone()
            if row is None:
                raise ValueError("Routing Profile command receipt is unavailable.")
            payload = decode(row["payload_json"])
            record = self._canonical(payload["profile_id"], row["sequence"])
            if record is None or record != RoutingProfileRecord.from_payload(payload["record"]):
                raise ValueError("Routing Profile historical receipt is invalid.")
            return record

    def event_for_revision(self, profile_id, revision):
        validate_preset_id(profile_id)
        validate_preset_revision(revision)
        with authority_snapshot(self._connection, self._transactions):
            row = self._connection.execute(
                "SELECT id,sequence FROM events WHERE source=%s AND "
                "(payload_json::jsonb->>'profile_id') COLLATE \"C\"=%s AND "
                "(payload_json::jsonb->'record'->>'revision') COLLATE \"C\"=%s ORDER BY sequence DESC LIMIT 1",
                (ROUTING_PROFILE_EVENT_SOURCE, profile_id, revision),
            ).fetchone()
            if row is None or self.record_at_event(row["id"]).revision != revision:
                raise ValueError("Routing Profile receipt is unavailable.")
            return row["id"], row["sequence"]


_MODEL_PRESET_READERS = (
    PostgreSQLAgentRunCompositionPresetStore.get,
    PostgreSQLAgentRunCompositionPresetStore.latest_event,
)
_LATEST_PRESET_EVENT = (
    "SELECT * FROM events WHERE event_type IN (%s, %s, %s) "
    """AND (payload_json::jsonb->>'preset_id') COLLATE "C" = %s ORDER BY sequence DESC LIMIT 1"""
)
