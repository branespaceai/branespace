"""Exact refresh grant, recipient denial and prospective identity witnesses."""

import hashlib
import json
from dataclasses import dataclass

from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_EVENT_SOURCE,
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    refresh_grant_key,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    digest,
    identity,
)

_KEY_FIELDS = (
    "caller_plugin_id",
    "capability_name",
    "risk_class",
    "authority_scope_schema_id",
    "authority_scope_digest",
)
_RECORD_FIELDS = (*_KEY_FIELDS, "granted_by", "granted_at", "status", "revoked_by", "revoked_at")
_EVENT_FIELDS = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_INDEX_FIELDS = ("coordinate_key", "caller_key", "capability_key", "scope_key")


@dataclass(frozen=True, slots=True)
class RefreshAuthorityFacts:
    grant: ScopedPermissionGrantRecord
    grant_event: object
    absent_subjects: frozenset[str]
    binding_digest: str

    def require_grant(self, *, authority, revision=None, before_sequence=None):
        if (
            self.grant.authority_scope != authority
            or revision is not None
            and revision != self.grant_event.sequence
            or before_sequence is not None
            and self.grant_event.sequence >= before_sequence
        ):
            raise AuthorizationCeremonyConflict
        return self.grant_event.sequence


def _bound(sql, limit, dialect):
    if dialect == "sqlserver":
        return sql.replace("SELECT ", f"SELECT TOP ({limit}) ", 1)
    return sql + (f" FETCH FIRST {limit} ROWS ONLY" if dialect == "oracle" else f" LIMIT {limit}")


def _coordinate_key(dialect, values):
    if dialect not in ("mysql", "oracle", "sqlserver"):
        raise AuthorizationCeremonyUnavailable
    # Matches the existing native permission-coordinate encoding; all five key
    # components are strings, including the closed risk-class string enum.
    encoded = json.dumps(list(values), allow_nan=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).digest()


def current_authority_query_parts(*, authority, binding_digest, new_subjects=(), bind, dialect):
    key = refresh_grant_key(authority)
    digest(binding_digest)
    subjects = tuple(identity(value) for value in new_subjects)
    if len(subjects) > 4 or len(set(subjects)) != len(subjects):
        raise AuthorizationCeremonyUnavailable
    native_keys = dialect in ("mysql", "oracle", "sqlserver")
    parameters = {
        "authority_" + name: value
        for name, value in key.items()
        if not native_keys or name == "authority_scope_digest"
    }
    parameters["authority_binding"] = binding_digest
    if native_keys:
        parameters["authority_coordinate"] = _coordinate_key(dialect, key.values())
        predicate = "coordinate_key=" + bind("authority_coordinate")
    else:
        predicate = " AND ".join(name + "=" + bind("authority_" + name) for name in _KEY_FIELDS)
    ctes = [
        "authority_grant AS (SELECT * FROM scoped_permission_grants WHERE " + predicate + ")",
        "authority_grant_event AS ("
        + _bound(
            "SELECT * FROM events WHERE oauth_refresh_scope_digest="
            + bind("authority_authority_scope_digest")
            + " ORDER BY sequence DESC",
            1,
            dialect,
        )
        + ")",
        "authority_denial AS ("
        + _bound(
            "SELECT binding_digest FROM oauth_recipient_rejections WHERE binding_digest="
            + bind("authority_binding"),
            1,
            dialect,
        )
        + ")",
    ]
    # The marker table supplies one scalar row without a dialect-specific dummy table.
    keys = [
        "SELECT 'authority_grant' AS record_role,'1' AS record_key,NULL AS record_position "
        "FROM oauth_ceremony_projection_state WHERE singleton=1"
    ]
    columns = [
        "ag." + name + " AS authority_grant_" + name
        for name in (*_RECORD_FIELDS, "authority_scope_json")
    ]
    columns.extend("ae." + name + " AS authority_event_" + name for name in _EVENT_FIELDS)
    if native_keys:
        columns.extend("ag." + name + " AS authority_index_" + name for name in _INDEX_FIELDS)
    columns.append("ad.binding_digest AS authority_denial_binding")
    joins = [
        "LEFT JOIN authority_grant ag ON k.record_role='authority_grant'",
        "LEFT JOIN authority_grant_event ae ON k.record_role='authority_grant'",
        "LEFT JOIN authority_denial ad ON k.record_role='authority_grant'",
    ]
    for index, subject in enumerate(subjects):
        name = "authority_subject_" + str(index)
        parameters[name] = subject
        ctes.append(
            name
            + " AS ("
            + _bound(
                "SELECT id FROM events WHERE oauth_ceremony_subject_id="
                + bind(name)
                + " ORDER BY sequence",
                1,
                dialect,
            )
            + ")"
        )
        columns.append(name + ".id AS " + name)
        joins.append("LEFT JOIN " + name + " ON k.record_role='authority_grant'")
    return ctes, keys, columns, joins, parameters


def _decode_current_authority_records(
    records, *, authority, binding_digest, new_subjects=(), event, dialect
):
    if len(records) != 1 or len(new_subjects) > 4:
        raise AuthorizationCeremonyUnavailable
    row = records[0]
    if (row["record_role"], row["record_key"], row["record_position"]) != (
        "authority_grant",
        "1",
        None,
    ):
        raise AuthorizationCeremonyUnavailable
    key = refresh_grant_key(authority)
    expected = dict(key, authority_scope=authority)
    fact = event({name: row["authority_event_" + name] for name in _EVENT_FIELDS})
    record = ScopedPermissionGrantRecord(
        **{name: row["authority_grant_" + name] for name in _RECORD_FIELDS},
        authority_scope=json.loads(
            row["authority_grant_authority_scope_json"],
            object_pairs_hook=json_object_without_duplicate_keys,
        ),
    )
    if (
        fact.source != SCOPED_PERMISSION_EVENT_SOURCE
        or fact.event_type != SCOPED_PERMISSION_GRANTED_EVENT_TYPE
        or fact.payload != expected
        or {name: getattr(record, name) for name in _KEY_FIELDS} != key
        or record.authority_scope != authority
        or record.status is not ScopedPermissionGrantStatus.ACTIVE
        or row["authority_denial_binding"] is not None
    ):
        raise AuthorizationCeremonyConflict
    if dialect in ("mysql", "oracle", "sqlserver"):
        indexes = {
            "coordinate_key": key.values(),
            "caller_key": (key["caller_plugin_id"],),
            "capability_key": (key["capability_name"],),
            "scope_key": tuple(key[name] for name in _KEY_FIELDS[:3]),
        }
        if any(
            row["authority_index_" + name] != _coordinate_key(dialect, values)
            for name, values in indexes.items()
        ):
            raise AuthorizationCeremonyUnavailable
    subjects = frozenset(identity(value) for value in new_subjects)
    if len(subjects) != len(new_subjects) or any(
        row["authority_subject_" + str(index)] is not None for index in range(len(new_subjects))
    ):
        raise AuthorizationCeremonyConflict
    return RefreshAuthorityFacts(record, fact, subjects, digest(binding_digest))


def decode_current_authority_records(
    records, *, authority, binding_digest, new_subjects=(), event, dialect
):
    """Malformed evidence is unavailable; a proved denial remains a conflict."""
    try:
        return _decode_current_authority_records(
            records,
            authority=authority,
            binding_digest=binding_digest,
            new_subjects=new_subjects,
            event=event,
            dialect=dialect,
        )
    except AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable:
        raise
    except KeyError, TypeError, ValueError, AttributeError:
        raise AuthorizationCeremonyUnavailable from None
