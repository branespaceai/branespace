"""Bounded immutable selection roots for the first current OAuth phase.

These records identify the source/registration roots of the subsequent full
proof. They do not establish selection currentness or authorize an effect.
"""

from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.selection_events import (
    SELECTION_EVENT_SOURCE,
    SELECTION_PUBLISHED_EVENT,
    selection_head,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    identity,
)

_EVENT_COLUMNS = (
    "id",
    "sequence",
    "event_type",
    "actor_id",
    "source",
    "payload_json",
    "created_at",
)
_MAX_SELECTIONS = 20  # At most two approvals for each of ten selected operations.


def query_parts(*, dialect):
    """Compose after ceremony parts, whose finite closure supplies ``approvals``."""
    if dialect not in {"sqlite", "postgresql", "mysql", "oracle", "sqlserver"}:
        raise AuthorizationCeremonyUnavailable
    probe = (
        "SELECT "
        + ("TOP (2) " if dialect == "sqlserver" else "")
        + "id FROM events WHERE oauth_selection_id=seed_root.selection_id ORDER BY sequence"
        + (
            " FETCH FIRST 2 ROWS ONLY"
            if dialect == "oracle"
            else ""
            if dialect == "sqlserver"
            else " LIMIT 2"
        )
    )
    if dialect == "oracle":
        # A correlated IN/FETCH against literal approval roots crashes the
        # native optimizer. Keep the same two-row ambiguity witness in one
        # ordered outer apply, including a missing publication's NULL row.
        hits = (
            "SELECT seed_root.selection_id,seed_event.sequence FROM seed_selection_roots seed_root "
            "OUTER APPLY (" + probe + ") seed_hit "
            "LEFT JOIN events seed_event ON seed_event.id=seed_hit.id"
        )
    elif dialect == "mysql":
        hits = (
            "SELECT seed_root.selection_id,seed_event.sequence FROM seed_selection_roots seed_root "
            "LEFT JOIN LATERAL (" + probe + ") seed_hit ON TRUE "
            "LEFT JOIN events seed_event ON seed_event.id=seed_hit.id"
        )
    else:
        hits = (
            "SELECT seed_root.selection_id,seed_event.sequence FROM seed_selection_roots seed_root "
            "LEFT JOIN events seed_event ON seed_event.id IN (" + probe + ")"
        )
    return (
        (
            "seed_selection_roots AS (SELECT DISTINCT selection_id FROM approvals WHERE selection_id IS NOT NULL)",
            "seed_selection_hits AS (" + hits + ")",
        ),
        (
            "SELECT 'seed_selection' AS record_role,selection_id AS record_key,"
            "sequence AS record_position FROM seed_selection_hits",
        ),
        tuple("seed_event." + name + " AS seed_" + name for name in _EVENT_COLUMNS),
        (
            "LEFT JOIN events seed_event ON k.record_role='seed_selection' "
            "AND seed_event.sequence=k.record_position",
        ),
        {},
    )


def decode_records(records, *, event):
    """Validate exact publications; historical parents/currentness remain separate."""
    try:
        selected = {}
        for row in records:
            role = row["record_role"]
            if role != "seed_selection":
                if type(role) is not str or role.startswith("seed_"):
                    raise AuthorizationCeremonyUnavailable
                continue
            key, position = row["record_key"], row["record_position"]
            identity(key)
            if key in selected or type(position) is not int or position < 1:
                raise AuthorizationCeremonyUnavailable
            fact = event({name: row["seed_" + name] for name in _EVENT_COLUMNS})
            if type(fact) is not Event or (
                fact.sequence,
                fact.event_type,
                fact.source,
                fact.actor_id,
            ) != (
                position,
                SELECTION_PUBLISHED_EVENT,
                SELECTION_EVENT_SOURCE,
                "local.node.operator",
            ):
                raise AuthorizationCeremonyUnavailable
            _, selection = selection_head(fact.event_type, fact.payload)
            if selection.payload["selection_id"] != key:
                raise AuthorizationCeremonyUnavailable
            selected[key] = selection
            if len(selected) > _MAX_SELECTIONS:
                raise AuthorizationCeremonyUnavailable
        return selected
    except AuthorizationCeremonyUnavailable:
        raise
    except KeyError, TypeError, ValueError, AttributeError:
        raise AuthorizationCeremonyUnavailable from None
