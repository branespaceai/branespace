"""Exact accepted attachment projections on one native turn connection."""

from dataclasses import asdict

from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.data_layer.postgresql.substrate.graph import PostgreSQLRelationStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
    AgentSessionTurnAttachment,
    AgentSessionTurnValidationError,
    validate_agent_session_turn_attachments,
)
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.branes.identity_facts import require_relation_fact

_FIELDS = tuple(AgentSessionTurnAttachment.__dataclass_fields__)
_UNAVAILABLE = "Accepted turn attachment projection is unavailable."


def require_attachment_facts(connection, transactions, record, relation_ids):
    """Rows never authorize selectors absent from their immutable acceptance."""
    try:
        if (
            len(relation_ids) != len(record.attachments)
            or len(set(relation_ids)) != len(relation_ids)
            or len({item.artifact_version_id for item in record.attachments})
            != len(record.attachments)
        ):
            raise ValueError
        events = PostgreSQLEventStore(connection, transactions)
        accepted = events.get_event(record.accepted_event_id)
        if (
            accepted is None
            or accepted.sequence != record.accepted_event_sequence
            or accepted.event_type != AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE
            or accepted.source != AGENT_SESSION_TURN_EVENT_SOURCE
            or accepted.payload.get("turn_id") != record.turn_id
            or to_json_compatible(accepted.payload.get("attachments", []))
            != [asdict(item) for item in record.attachments]
            or type(accepted.payload.get("attachment_egress_confirmed", False)) is not bool
            or accepted.payload.get("attachment_egress_confirmed", False)
            != record.attachment_egress_confirmed
        ):
            raise ValueError
        relations = PostgreSQLRelationStore(connection, transactions)
        current = relations.list_relations_for_target_by_types(
            target_type="brane",
            target_id=record.turn_id,
            relation_types=(CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,),
            limit=9,
        )
        if len(current) != len(relation_ids) or {item.id for item in current} != set(relation_ids):
            raise ValueError
        indexed = {item.id: item for item in current}
        for attachment, relation_id in zip(record.attachments, relation_ids, strict=True):
            relation = indexed[relation_id]
            event = events.get_event(relation.source_event_id)
            require_relation_fact(
                relation,
                event,
                relation_type=CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
                participants=(
                    RelationParticipant("turn", RelationTargetType.BRANE, record.turn_id, 1),
                    RelationParticipant(
                        "artifact_version",
                        RelationTargetType.BRANE,
                        attachment.artifact_version_id,
                        2,
                    ),
                ),
            )
            if event.sequence >= accepted.sequence:
                raise ValueError
    except KeyError, TypeError, ValueError, RecursionError, ResourceAuthorityError:
        raise AgentSessionTurnValidationError(_UNAVAILABLE) from None


def read_attachments(connection, turn_id):
    rows = connection.execute(
        "SELECT * FROM conversation_agent_turn_attachments "
        "WHERE turn_id = %s ORDER BY position LIMIT 9",
        (turn_id,),
    ).fetchall()
    try:
        if any(
            type(row["egress_confirmed"]) is not int or row["egress_confirmed"] != 1 for row in rows
        ):
            raise ValueError
        attachments = tuple(
            AgentSessionTurnAttachment(**{field: row[field] for field in _FIELDS}) for row in rows
        )
        return (
            validate_agent_session_turn_attachments(
                attachments, attachment_egress_confirmed=bool(rows)
            ),
            tuple(row["relation_id"] for row in rows),
        )
    except KeyError, TypeError, ValueError:
        raise AgentSessionTurnValidationError(_UNAVAILABLE) from None


def insert_attachments(connection, record, relation_ids):
    for item, relation_id in zip(record.attachments, relation_ids, strict=True):
        connection.execute(
            "INSERT INTO conversation_agent_turn_attachments "
            "(turn_id, position, relation_id, artifact_id, artifact_version_id, content_object_id, "
            "display_name, media_type, size_bytes, egress_confirmed) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 1)",
            (
                record.turn_id,
                item.position,
                relation_id,
                item.artifact_id,
                item.artifact_version_id,
                item.content_object_id,
                item.display_name,
                item.media_type,
                item.size_bytes,
            ),
        )


def first_appearance_attachment_versions(connection, record):
    rows = connection.execute(
        """
        SELECT attachment.artifact_version_id
        FROM conversation_agent_turn_attachments AS attachment
        JOIN conversation_agent_turns AS current ON current.turn_id = attachment.turn_id
        WHERE current.turn_id = %s AND current.conversation_id = %s
          AND current.accepted_event_sequence = %s
          AND NOT EXISTS (
            SELECT 1
            FROM relation_participants AS version
            JOIN relations AS relation ON relation.id = version.relation_id
            JOIN relation_participants AS origin ON origin.relation_id = relation.id
              AND origin.role = 'turn' AND origin.target_type = 'brane'
            JOIN conversation_agent_turns AS earlier ON earlier.turn_id = origin.target_id
            WHERE version.target_type = 'brane'
              AND version.target_id = attachment.artifact_version_id
              AND ((relation.relation_type = %s AND version.role = 'artifact_version')
                OR (relation.relation_type = %s AND version.role = 'version'))
              AND earlier.conversation_id = current.conversation_id
              AND earlier.accepted_event_sequence < current.accepted_event_sequence
          )
        ORDER BY attachment.position
        LIMIT 8
        """,
        (
            record.turn_id,
            record.conversation_id,
            record.accepted_event_sequence,
            CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
            CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
        ),
    ).fetchall()
    return frozenset(row["artifact_version_id"] for row in rows)
