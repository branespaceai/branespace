"""Checks shared by native registry source projections."""

from branespace.kernel.domain.extensions.registry_sources import (
    PluginRegistrySourceDocument,
    PluginRegistrySourceRecord,
    PluginRegistrySourceStatus,
    PluginRegistrySourceValidationError,
    PluginRegistryTrustedKey,
    validate_plugin_registry_source_id,
)
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.ports.extensions.plugin_registry_sources import (
    PluginRegistrySourceProjectionError,
    PluginRegistrySourceStoreRevisionConflict,
)


def require_creation(record: PluginRegistrySourceRecord) -> None:
    if record.status is not PluginRegistrySourceStatus.ACTIVE:
        raise PluginRegistrySourceProjectionError("created registry source must be active.")
    if record.created_at != record.updated_at:
        raise PluginRegistrySourceProjectionError(
            "created registry source timestamps must be equal."
        )


def _active_projection(store, source_id: str, expected_revision: str) -> PluginRegistrySourceRecord:
    current = store._required_projection(source_id)
    if (
        current.status is not PluginRegistrySourceStatus.ACTIVE
        or current.revision != expected_revision
    ):
        raise PluginRegistrySourceStoreRevisionConflict(
            "registry source projection revision changed."
        )
    return current


def prior_for_replacement(
    store, record: PluginRegistrySourceRecord, expected_revision: str
) -> PluginRegistrySourceRecord:
    if record.status is not PluginRegistrySourceStatus.ACTIVE:
        raise PluginRegistrySourceProjectionError("replacement registry source must be active.")
    current = _active_projection(store, record.source_id, expected_revision)
    if (
        current.created_at != record.created_at
        or current.document.immutable_identity() != record.document.immutable_identity()
        or record.revision == expected_revision
        or record.updated_at < current.updated_at
    ):
        raise PluginRegistrySourceProjectionError(
            "registry source replacement changed immutable durable identity."
        )
    return current


def prior_for_tombstone(
    store, record: PluginRegistrySourceRecord, expected_revision: str
) -> PluginRegistrySourceRecord:
    if record.status is not PluginRegistrySourceStatus.DELETED:
        raise PluginRegistrySourceProjectionError("registry source tombstone is required.")
    current = _active_projection(store, record.source_id, expected_revision)
    if (
        current.document != record.document
        or current.created_at != record.created_at
        or record.revision == expected_revision
        or record.updated_at < current.updated_at
    ):
        raise PluginRegistrySourceProjectionError(
            "registry source tombstone changed its retained document."
        )
    return current


def _history(self, source_id):
    try:
        return self._validated_history(source_id)
    except PluginRegistrySourceValidationError, EventValidationError:
        raise PluginRegistrySourceProjectionError(
            "Registry canonical history is invalid."
        ) from None


def _require_pending(self, record, current):
    penultimate, latest = self._history(record.source_id)
    if penultimate != current or latest != record:
        raise PluginRegistrySourceProjectionError(
            "Registry projection mutation lacks its exact canonical transition."
        )


def _required_projection(self, source_id):
    current = self._projection(source_id)
    if current is None:
        raise PluginRegistrySourceProjectionError("Registry projection record is missing.")
    return current


def projection_from_row(store, row) -> PluginRegistrySourceRecord | None:
    try:
        return None if row is None else store._record_from_row(row)
    except PluginRegistrySourceValidationError:
        raise PluginRegistrySourceProjectionError("Registry projection is invalid.") from None


def checked_projection(store, source_id: str) -> PluginRegistrySourceRecord | None:
    projected = store._projection(source_id)
    _, canonical = store._history(source_id)
    if canonical != projected:
        raise PluginRegistrySourceProjectionError(
            "Registry projection and canonical history disagree."
        )
    return projected


def updated_record(
    store, record: PluginRegistrySourceRecord, changed: int
) -> PluginRegistrySourceRecord:
    if changed != 1:
        raise PluginRegistrySourceStoreRevisionConflict(
            "registry source projection revision changed."
        )
    return store._required_record(record.source_id)


def inventory_records(
    store, candidates, *, limit: int, include_deleted: bool
) -> list[PluginRegistrySourceRecord]:
    """Check each source against canonical history before filtering out tombstones."""
    records = []
    for row in candidates:
        try:
            source_id = validate_plugin_registry_source_id(row["source_id"])
        except PluginRegistrySourceValidationError:
            raise PluginRegistrySourceProjectionError("Registry inventory is invalid.") from None
        record = store.get(source_id)
        if record is None:
            raise PluginRegistrySourceProjectionError("Registry inventory disappeared.")
        if include_deleted or record.status is PluginRegistrySourceStatus.ACTIVE:
            records.append(record)
            if len(records) == limit:
                break
    return records


def record_from_row(row, key_rows, *, decode_bool) -> PluginRegistrySourceRecord:
    keys = tuple(
        PluginRegistryTrustedKey(
            key_id=key_row["key_id"],
            algorithm=key_row["algorithm"],
            public_key=key_row["public_key"],
            fingerprint=key_row["fingerprint"],
            status=key_row["status"],
        )
        for key_row in key_rows
    )
    return PluginRegistrySourceRecord(
        source_id=row["source_id"],
        document=PluginRegistrySourceDocument(
            kind=row["kind"],
            registry_id=row["registry_id"],
            display_name=row["display_name"],
            base_url=row["base_url"],
            api_base_url=row["api_base_url"],
            protocol_version=row["protocol_version"],
            anonymous_access=decode_bool("anonymous_access", row["anonymous_access"]),
            enabled=decode_bool("enabled", row["enabled"]),
            priority=row["priority"],
            allow_insecure_http=decode_bool(
                "allow_insecure_http",
                row["allow_insecure_http"],
            ),
            identity_digest=row["identity_digest"],
            trusted_keys=keys,
        ),
        revision=row["revision"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        deleted_at=row["deleted_at"],
    )


def integer_write_values(record: PluginRegistrySourceRecord) -> tuple[object, ...]:
    document = record.document
    return (
        record.source_id,
        document.kind.value,
        document.registry_id,
        document.display_name,
        document.base_url,
        document.api_base_url,
        document.protocol_version,
        int(document.anonymous_access),
        int(document.enabled),
        document.priority,
        int(document.allow_insecure_http),
        document.identity_digest,
        record.revision,
        record.created_at,
        record.updated_at,
    )


def integer_replacement_values(
    record: PluginRegistrySourceRecord, expected_revision: str
) -> tuple[object, ...]:
    return (
        record.document.display_name,
        int(record.document.enabled),
        record.document.priority,
        record.revision,
        record.updated_at,
        record.source_id,
        expected_revision,
    )


def tombstone_values(
    record: PluginRegistrySourceRecord, expected_revision: str
) -> tuple[object, ...]:
    return (
        record.revision,
        record.updated_at,
        record.deleted_at,
        record.source_id,
        expected_revision,
    )


def trusted_key_bindings(
    record: PluginRegistrySourceRecord, key: PluginRegistryTrustedKey
) -> dict[str, str]:
    return {
        "source_id": record.source_id,
        "key_id": key.key_id,
        "algorithm": key.algorithm,
        "public_key": key.public_key,
        "fingerprint": key.fingerprint,
        "status": key.status.value,
    }


def trusted_key_values(
    record: PluginRegistrySourceRecord, key: PluginRegistryTrustedKey
) -> tuple[str, ...]:
    return (
        record.source_id,
        key.key_id,
        key.algorithm,
        key.public_key,
        key.fingerprint,
        key.status.value,
    )
