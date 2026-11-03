"""Bounded schema projection evidence; full receipt audits belong to maintenance.

Only the exclusive native operator publishes this projection after validating all
migration receipts. Ordinary observations compare its current canonical source
and exact terminal witness. They do not certify arbitrary historical corruption
by a database administrator outside controlled maintenance.
"""

import hashlib
import json
import re
from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module

from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import (
    CORE_HISTORY_TRANSITION_EVENT,
    CORE_PROVIDER_ADMITTED_EVENT,
    CORE_STORE_EVENT_SOURCE,
    CORE_STORE_INITIALIZED_EVENT,
    CoreHistoryTransition,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)

COLUMNS = (
    "singleton",
    "format_version",
    "revision",
    "complete",
    "store_id",
    "initialization_event_id",
    "source_event_id",
    "migration_digest",
    "migration_count",
    "terminal_version",
    "terminal_checksum",
)
_DIGEST = re.compile(r"[a-f0-9]{64}\Z")


@dataclass(frozen=True, slots=True)
class SchemaManifest:
    """Immutable installed-code coordinates; never a database observation."""

    digest: str
    count: int
    terminal_version: str
    terminal_name: str
    terminal_checksum: str

    def __post_init__(self):
        if (
            type(self.count) is not int
            or self.count < 1
            or any(
                type(value) is not str or not value or value != value.strip()
                for value in (
                    self.digest,
                    self.terminal_version,
                    self.terminal_name,
                    self.terminal_checksum,
                )
            )
            or not _DIGEST.fullmatch(self.digest)
            or not _DIGEST.fullmatch(self.terminal_checksum)
            or len(self.terminal_version) > 40
        ):
            raise CoreStorageUnavailable("Selected schema manifest is unavailable.")


def compiled_manifest(migrations):
    """Compile the selected artifact once; retain no mutable storage fact."""
    selected = tuple((item.version, item.name, item.checksum) for item in migrations)
    if not selected or len({item[0] for item in selected}) != len(selected):
        raise CoreStorageUnavailable("Selected schema manifest is unavailable.")
    return SchemaManifest(
        hashlib.sha256(json.dumps(selected, separators=(",", ":")).encode()).hexdigest(),
        len(selected),
        *selected[-1],
    )


@lru_cache(maxsize=5)
def installed_schema(dialect):
    """Loaded bundled code, not current database or operator-audit evidence.

    Storage code changes require restart. Keep its immutable migration values
    and manifest for that process; explicit migration inputs and the native
    maintenance loaders remain uncached and are validated independently.
    """
    if dialect not in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
        raise ValueError("Installed storage adapter is unavailable.")
    module = "manager" if dialect == "sqlite" else "migrations"
    migrations = import_module(
        f"branespace.data_layer.{dialect}.database.{module}"
    ).load_migrations()
    return migrations, compiled_manifest(migrations)


def require_schema_current(row, terminal, *, manifest, identity, initialization, provider):
    """Validate exact supplied current witnesses, without SQL or history repair."""
    try:
        if (
            type(manifest) is not SchemaManifest
            or type(identity) is not CoreStoreIdentity
            or type(initialization) is not Event
            or set(row) != set(COLUMNS)
            or type(row["singleton"]) is not int
            or row["singleton"] != 1
            or type(row["format_version"]) is not int
            or row["format_version"] != 1
            or type(row["revision"]) is not int
            or not 1 <= row["revision"] < 2**63
            or type(row["complete"]) is not int
            or row["complete"] != 1
            or type(row["migration_count"]) is not int
            or row["migration_count"] != manifest.count
            or any(
                type(row[name]) is not str
                for name in (
                    "store_id",
                    "initialization_event_id",
                    "source_event_id",
                    "migration_digest",
                    "terminal_version",
                    "terminal_checksum",
                )
            )
            or (initialization.event_type, initialization.source, initialization.actor_id)
            != (CORE_STORE_INITIALIZED_EVENT, CORE_STORE_EVENT_SOURCE, "local.node.operator")
            or initialization.payload != identity.to_payload()
            or row["store_id"] != identity.store_id
            or row["initialization_event_id"] != initialization.id
            or row["migration_digest"] != manifest.digest
            or row["terminal_version"] != manifest.terminal_version
            or row["terminal_checksum"] != manifest.terminal_checksum
            or dict(terminal)
            != {
                "version": manifest.terminal_version,
                "name": manifest.terminal_name,
                "checksum": manifest.terminal_checksum,
                "outcome": "applied",
            }
        ):
            raise ValueError
        source = initialization if provider is None else provider
        if (
            type(source) is not Event
            or source.source != CORE_STORE_EVENT_SOURCE
            or source.actor_id != "local.node.operator"
            or row["source_event_id"] != source.id
            or source.sequence < initialization.sequence
        ):
            raise ValueError
        if provider is not None:
            if source.event_type == CORE_PROVIDER_ADMITTED_EVENT:
                payload = source.payload
                if set(payload) != {
                    "identity",
                    "revision",
                    "artifact_digest",
                    "binding_digest",
                    "previous_binding_digest",
                    "migration_digest",
                }:
                    raise ValueError
                revision = CoreStorageRevision(
                    CoreStoreIdentity(**payload["identity"]),
                    payload["revision"],
                    payload["artifact_digest"],
                    payload["binding_digest"],
                )
                if (
                    revision.identity != identity
                    or revision.revision <= 1
                    or type(payload["previous_binding_digest"]) is not str
                    or not _DIGEST.fullmatch(payload["previous_binding_digest"])
                    or source.sequence <= initialization.sequence
                ):
                    raise ValueError
                digest = source.payload["migration_digest"]
            elif source.event_type == CORE_HISTORY_TRANSITION_EVENT:
                transition = CoreHistoryTransition.from_payload(source.payload)
                if transition.identity != identity or transition.recovery is None:
                    raise ValueError
                digest = transition.recovery.migration_digest
            else:
                raise ValueError
            if digest != manifest.digest:
                raise ValueError
    except ValueError, TypeError, KeyError, AttributeError:
        raise CoreStorageUnavailable("Current schema evidence is unavailable or changed.") from None
