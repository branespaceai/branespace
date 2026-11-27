"""Ephemeral live text-source authority in the exact operation observation.

The original private-session and canonical ownership decoders remain owners of
their invariants. Raw authority and eligibility facts enter independent confirmation;
mutable title/activity metadata does not become a new dependency.
"""

import json
from importlib import import_module

from branespace.kernel.domain.agents.sessions.deletion import RESTORED_DELETION_EVENT
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionRecord
from branespace.kernel.domain.governance.identity import (
    RESOURCE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
)
from branespace.kernel.domain.relevance.message_source import MessageRelevanceSource
from branespace.kernel.ports.relevance.projection_current import ProjectionTextMaterialFact

_MESSAGE_FIELDS = tuple(MessageRelevanceSource.__dataclass_fields__)
_CONVERSATION_FIELDS = (
    *AgentSessionRecord.__dataclass_fields__,
    "owner_relation_id",
    "owner_event_id",
)
_PREFIX = {
    "sqlite": "SQLite",
    "postgresql": "PostgreSQL",
    "mysql": "MySQL",
    "oracle": "Oracle",
    "sqlserver": "SQLServer",
}


class TextMaterialComponents:
    def __init__(self, dialect):
        self.dialect = dialect
        prefix = f"branespace.data_layer.{dialect}."
        if dialect == "sqlite":
            metadata = import_module(prefix + "agents.conversation_turns.private_metadata")
            self.private_select = metadata._PRIVATE_SESSION_SELECT
            self.metadata = metadata.SQLitePrivateConversationMetadataStore
            ownership = import_module(prefix + "substrate.identity.ownership")
            messages = import_module(prefix + "relevance.projections.message_source")
        else:
            metadata = import_module(prefix + "agents.conversations.metadata")
            self.metadata = getattr(metadata, _PREFIX[dialect] + "ConversationMetadataStore")
            self.private_select = (
                metadata._PRIVATE_SELECT
                if dialect == "postgresql"
                else (import_module(prefix + "agents.conversations.queries").SELECT_PRIVATE_SESSION)
            )
            ownership = import_module(
                prefix
                + "governance.identity."
                + ("resource_ownership" if dialect == "postgresql" else "ownership")
            )
            messages = import_module(prefix + "relevance.messages")
        self.ownership = getattr(ownership, _PREFIX[dialect] + "ResourceOwnershipStore")
        self.batch_query = ownership._BATCH_QUERY
        self.message = getattr(messages, _PREFIX[dialect] + "MessageRelevanceSource")._decode

    def parts(self, request, *, conversation_ids=()):
        bind = (
            (lambda name: ":" + name)
            if self.dialect in ("sqlite", "oracle")
            else (lambda name: "%(" + name + ")s")
        )
        values = {
            f"material_id_{index}": identity for index, identity in enumerate(request.message_ids)
        }
        selected = ",".join(bind(name) for name in values)
        values.update(
            material_principal=request.principal.principal_id,
            material_space=request.principal.private_space_id,
            material_exclusion_kind=RESTORED_DELETION_EVENT,
        )
        message = "SELECT * FROM conversation_relevance_messages WHERE " + (
            "message_id IN (" + selected + ")" if selected else "1=0"
        )
        conversation_selection = "b.id IN (SELECT conversation_id FROM material_message)"
        if conversation_ids:
            extra = {
                f"material_conversation_{index}": value
                for index, value in enumerate(conversation_ids)
            }
            values.update(extra)
            conversation_selection = (
                "("
                + conversation_selection
                + " OR b.id IN ("
                + (",".join(bind(name) for name in extra))
                + "))"
            )
        private = self.private_select + (
            " AND own.principal_id="
            + bind("material_principal")
            + " AND own.private_space_id="
            + bind("material_space")
            + " AND "
            + conversation_selection
        )
        scalar_from = " FROM dual" if self.dialect == "oracle" else ""
        exclusions = (
            "SELECT CASE WHEN EXISTS (SELECT 1 FROM core_history_deletion_exclusions) "
            "OR EXISTS (SELECT 1 FROM events WHERE event_type="
            + bind("material_exclusion_kind")
            + ") THEN 1 ELSE 0 END AS present"
            + scalar_from
        )
        result = []
        for role, query, fields in (
            ("material_message", message, _MESSAGE_FIELDS),
            ("material_conversation", private, _CONVERSATION_FIELDS),
            ("material_exclusion", exclusions, ("present",)),
        ):
            null = "CAST(NULL AS bigint)" if self.dialect == "postgresql" else "NULL"
            result.append(
                (
                    [role + " AS (" + query + ")"],
                    [
                        f"SELECT '{role}' AS record_role,'1' AS record_key,{null} AS record_position{scalar_from}"
                    ],
                    [f"{role}.{name} AS {role}_{name}" for name in fields],
                    [f"LEFT JOIN {role} ON k.record_role='{role}'"],
                    values if not result else {},
                )
            )
        return tuple(result)

    @staticmethod
    def _rows(records, role, fields, primary):
        values = [
            {name: row[role + "_" + name] for name in fields}
            for row in records
            if row["record_role"] == role
        ]
        if not values:
            raise ValueError("Projection material owner is absent.")
        if any(row[primary] is None for row in values):
            if len(values) != 1 or any(value is not None for value in values[0].values()):
                raise ValueError("Projection material absence is contradictory.")
            return ()
        return values

    def decode(self, connection, records, request, identity, components):
        messages, conversations = self.decode_rows(
            connection, records, request, identity, components
        )
        return tuple(
            ProjectionTextMaterialFact(
                key,
                None if key not in messages else messages[key].conversation_id,
                None if key not in messages else conversations.get(messages[key].conversation_id),
                None if key not in messages else messages[key].eligible,
            )
            for key in request.message_ids
        )

    def decode_rows(
        self, connection, records, request, identity, components, *, conversation_ids=()
    ):
        """Share the exact original canonical message/metadata/ownership validators."""
        if (
            identity is None
            or PrincipalScope(identity.principal_id, identity.private_space_id) != request.principal
        ):
            raise ValueError("Projection material personal authority changed.")
        exclusions = self._rows(records, "material_exclusion", ("present",), "present")
        if len(exclusions) != 1 or exclusions[0]["present"] != 0:
            raise ValueError("Initial-history projection material has permanent exclusions.")
        messages, conversations = {}, {}
        for row in self._rows(records, "material_message", _MESSAGE_FIELDS, "message_id"):
            value = self.message(row)
            if value.message_id in messages or value.message_id not in request.message_ids:
                raise ValueError("Projection material has duplicate or foreign messages.")
            messages[value.message_id] = value
        wanted_conversations = {value.conversation_id for value in messages.values()} | set(
            conversation_ids
        )
        for row in self._rows(
            records, "material_conversation", _CONVERSATION_FIELDS, "conversation_id"
        ):
            value = self.metadata._session_record(row)
            if (
                value.conversation_id in conversations
                or value.conversation_id not in wanted_conversations
            ):
                raise ValueError("Projection material has duplicate or foreign conversations.")
            conversations[value.conversation_id] = self.metadata._ownership_record(
                row, request.principal
            )
        if conversations:
            parameters = {
                "kind": RESOURCE_OWNERSHIP_RELATION_TYPE,
                "wanted": json.dumps(
                    [
                        {
                            "resource_id": value.resource_id,
                            "relation_id": value.ownership_relation_id,
                            "event_id": value.source_event_id,
                        }
                        for value in conversations.values()
                    ]
                ),
            }
            # Reuse the native bounded canonical graph query and pure validator.
            # Match the native fixed-query selector threshold. Small JSON binds
            # need no temporary LOB; large batches retain the original CLOB path.
            if self.dialect == "oracle":
                rows = components.statements.rows(
                    connection,
                    self.batch_query,
                    parameters,
                    clob_parameters=(
                        ("wanted",) if len(parameters["wanted"].encode("utf-8")) > 4000 else ()
                    ),
                )
            else:
                rows = components.read(connection, self.batch_query, parameters)
            grouped = {key: [] for key in conversations}
            for row in rows:
                if row["n_id"] not in grouped or len(grouped[row["n_id"]]) >= 8:
                    raise ValueError("Projection material canonical graph exceeds its bound.")
                grouped[row["n_id"]].append(row)
            for key, ownership in conversations.items():
                self.ownership._require_ownership_records(ownership, grouped[key])
        return messages, conversations
