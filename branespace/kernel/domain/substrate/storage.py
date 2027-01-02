"""Durable identity of one explicitly initialized Core namespace."""

import hashlib
import json
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING
from uuid import UUID

if TYPE_CHECKING:
    from branespace.kernel.domain.agents.sessions.deletion import PermanentDeletionExclusion

CORE_STORE_BRANE_TYPE = "kernel.storage.namespace.v1"
CORE_STORE_INITIALIZED_EVENT = "kernel.storage.initialized.v1"
CORE_STORE_EVENT_SOURCE = "kernel.storage"
CORE_PROVIDER_ADMITTED_EVENT = "kernel.storage.provider_admitted.v1"
CORE_ANCHOR_ENROLLED_EVENT = "kernel.storage.anchor_enrolled.v1"
CORE_ANCHOR_BRANE_TYPE = "kernel.storage.admission_anchor.v1"
CORE_ANCHOR_RELATION = "kernel.storage.has_admission_anchor.v1"
CORE_HISTORY_TRANSITION_EVENT = "kernel.storage.history_transitioned.v1"
CORE_HISTORY_BRANE_TYPE = "kernel.storage.history.v1"
CORE_HISTORY_RELATION = "kernel.storage.has_history.v1"


class CoreStorageUnavailable(RuntimeError):
    """Storage selection requires explicit recovery; never choose a fallback."""


class BackupCapacityExceeded(CoreStorageUnavailable):
    """Capture could not fit the complete inventory in the supported backup profile."""


@dataclass(frozen=True, slots=True)
class CoreStoreIdentity:
    store_id: str
    history_id: str
    initialization_id: str
    bootstrap_digest: str

    def __post_init__(self) -> None:
        try:
            for value in (self.store_id, self.history_id, self.initialization_id):
                if type(value) is not str or str(UUID(value)) != value:
                    raise ValueError
            if len({self.store_id, self.history_id, self.initialization_id}) != 3:
                raise ValueError
            if (
                type(self.bootstrap_digest) is not str
                or len(self.bootstrap_digest) != 64
                or any(value not in "0123456789abcdef" for value in self.bootstrap_digest)
            ):
                raise ValueError
        except (ValueError, TypeError, AttributeError) as exc:
            raise CoreStorageUnavailable("Core store identity is invalid.") from exc

    def to_payload(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class CoreStorageRevision:
    """Exact selected artifact revision, independent of immutable namespace identity."""

    identity: CoreStoreIdentity
    revision: int
    artifact_digest: str
    binding_digest: str

    def __post_init__(self) -> None:
        if type(self.identity) is not CoreStoreIdentity:
            raise CoreStorageUnavailable("Core storage revision identity is invalid.")
        if type(self.revision) is not int or not 1 <= self.revision < 2**63:
            raise CoreStorageUnavailable("Core storage revision is invalid.")
        for digest in (self.artifact_digest, self.binding_digest):
            CoreStoreIdentity(
                self.identity.store_id,
                self.identity.history_id,
                self.identity.initialization_id,
                digest,
            )
        if self.revision == 1 and self.binding_digest != self.identity.bootstrap_digest:
            raise CoreStorageUnavailable("Core initial storage revision is inconsistent.")

    def to_payload(self) -> dict:
        return asdict(self)


def _uuid(value):
    try:
        if type(value) is not str or str(UUID(value)) != value:
            raise ValueError
    except ValueError, TypeError, AttributeError:
        raise CoreStorageUnavailable("Core history identity is invalid.") from None


def _digest(value):
    if (
        type(value) is not str
        or len(value) != 64
        or any(c not in "0123456789abcdef" for c in value)
    ):
        raise CoreStorageUnavailable("Core history digest is invalid.")


def _integer(value, *, minimum=1):
    if type(value) is not int or not minimum <= value < 2**63:
        raise CoreStorageUnavailable("Core history integer is invalid.")


def storage_payload_digest(payload):
    """A bounded storage receipt uses one deterministic JSON representation."""
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class CoreAnchorEnrollment:
    """Opaque custody binding; the private deployment anchor's path is never domain data."""

    identity: CoreStoreIdentity
    anchor_id: str
    anchor_digest: str

    def __post_init__(self):
        if type(self.identity) is not CoreStoreIdentity:
            raise CoreStorageUnavailable("Core anchor initialization identity is invalid.")
        _uuid(self.anchor_id)
        _digest(self.anchor_digest)
        if self.anchor_id in {
            self.identity.store_id,
            self.identity.history_id,
            self.identity.initialization_id,
        }:
            raise CoreStorageUnavailable("Core anchor identity is already in use.")

    def to_payload(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class CoreHistoryAdmission:
    """Current admitted history, independent of immutable initialization/provider identity."""

    identity: CoreStoreIdentity
    history_id: str
    transition_event_id: str | None = None
    transition_sequence: int | None = None
    transition_digest: str | None = None
    cutover_iat: int | None = None
    anchor_id: str | None = None
    anchor_digest: str | None = None

    def __post_init__(self):
        if type(self.identity) is not CoreStoreIdentity:
            raise CoreStorageUnavailable("Core history initialization identity is invalid.")
        _uuid(self.history_id)
        if (self.anchor_id is None) != (self.anchor_digest is None):
            raise CoreStorageUnavailable("Core anchor binding is incomplete.")
        if self.anchor_id is not None:
            CoreAnchorEnrollment(self.identity, self.anchor_id, self.anchor_digest)
        if self.history_id == self.identity.history_id:
            if any(
                value is not None
                for value in (
                    self.transition_event_id,
                    self.transition_sequence,
                    self.transition_digest,
                    self.cutover_iat,
                )
            ):
                raise CoreStorageUnavailable("Initial history cannot claim a transition.")
        else:
            _uuid(self.transition_event_id)
            _integer(self.transition_sequence)
            _digest(self.transition_digest)
            _integer(self.cutover_iat)
            if self.anchor_id is None or self.history_id in {
                self.identity.store_id,
                self.identity.initialization_id,
                self.anchor_id,
            }:
                raise CoreStorageUnavailable("Restored history requires its exact anchor.")

    def to_payload(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class CoreStorageRecovery:
    """An exact adapter recovery route retains the later selected revision.

    A forward-schema plan lacks prepared archive facts until native preparation
    succeeds. Only its complete form may enter a canonical restore transition.
    Neither form is a provider-admission event or replacement authority.
    """

    source: CoreStorageRevision
    target: CoreStorageRevision
    fingerprint_digest: str
    migration_digest: str
    route: str = "unchanged_schema.v1"
    source_migration_digest: str | None = None
    transformation_digest: str | None = None
    prepared_fingerprint_digest: str | None = None
    prepared_archive_digest: str | None = None
    prepared_tool_version: str | None = None

    def __post_init__(self):
        if (
            type(self.source) is not CoreStorageRevision
            or type(self.target) is not CoreStorageRevision
            or self.source.identity != self.target.identity
            or self.source.revision >= self.target.revision
            or self.route not in {"unchanged_schema.v1", "forward_schema.v1"}
        ):
            raise CoreStorageUnavailable("Forward recovery requires an exact supported route.")
        _digest(self.fingerprint_digest)
        _digest(self.migration_digest)
        prepared = (
            self.prepared_fingerprint_digest,
            self.prepared_archive_digest,
            self.prepared_tool_version,
        )
        if not self.requires_preparation:
            if any(
                value is not None
                for value in (self.source_migration_digest, self.transformation_digest, *prepared)
            ):
                raise CoreStorageUnavailable(
                    "Unchanged-schema recovery cannot claim a transformation."
                )
            return
        _digest(self.source_migration_digest)
        _digest(self.transformation_digest)
        if self.source_migration_digest == self.migration_digest:
            raise CoreStorageUnavailable("Forward-schema recovery must change its schema.")
        if any(value is not None for value in prepared):
            _digest(self.prepared_fingerprint_digest)
            _digest(self.prepared_archive_digest)
            if (
                type(self.prepared_tool_version) is not str
                or not self.prepared_tool_version
                or len(self.prepared_tool_version) > 256
                or any(ord(c) < 32 or ord(c) > 126 for c in self.prepared_tool_version)
            ):
                raise CoreStorageUnavailable("Prepared recovery tool identity is invalid.")
            if self.prepared_fingerprint_digest == self.fingerprint_digest:
                raise CoreStorageUnavailable(
                    "Forward recovery must bind a distinct prepared snapshot."
                )

    @property
    def requires_preparation(self):
        return self.route == "forward_schema.v1"

    @property
    def prepared(self):
        return not self.requires_preparation or self.prepared_fingerprint_digest is not None

    @property
    def plan(self):
        return replace(
            self,
            prepared_fingerprint_digest=None,
            prepared_archive_digest=None,
            prepared_tool_version=None,
        )

    def to_payload(self):
        result = asdict(self)
        if not self.requires_preparation:
            for name in (
                "source_migration_digest",
                "transformation_digest",
                "prepared_fingerprint_digest",
                "prepared_archive_digest",
                "prepared_tool_version",
            ):
                result.pop(name)
        return result

    @classmethod
    def from_payload(cls, payload):
        try:
            values = dict(payload)
            for name in ("source", "target"):
                revision = dict(values[name])
                revision["identity"] = CoreStoreIdentity(**revision["identity"])
                values[name] = CoreStorageRevision(**revision)
            result = cls(**values)
            # Canonical unchanged-schema receipts retain their original closed
            # shape; private dataclass records also encode explicit None fields.
            if payload not in (asdict(result), result.to_payload()):
                raise ValueError
            return result
        except KeyError, TypeError, ValueError:
            raise CoreStorageUnavailable("Forward recovery provenance is invalid.") from None


@dataclass(frozen=True, slots=True)
class CoreHistoryTransition:
    """One authorized restore's provenance; prior branch references are not local sequences."""

    identity: CoreStoreIdentity
    restore_id: str
    intent_digest: str
    departed_history_id: str
    departed_generation: int
    backup_history_id: str
    backup_event_id: str
    backup_event_sequence: int
    history_id: str
    cutover_iat: int
    backup_digest: str
    fingerprint_digest: str
    tail_digest: str
    review_digest: str
    exclusions_digest: str
    anchor_id: str
    anchor_digest: str
    recovery: CoreStorageRecovery | None = None

    def __post_init__(self):
        CoreAnchorEnrollment(self.identity, self.anchor_id, self.anchor_digest)
        if self.recovery is not None and (
            type(self.recovery) is not CoreStorageRecovery
            or self.recovery.target.identity != self.identity
            or self.recovery.fingerprint_digest != self.fingerprint_digest
            or not self.recovery.prepared
        ):
            raise CoreStorageUnavailable("Restore recovery differs from its fixed source.")
        for value in (
            self.restore_id,
            self.departed_history_id,
            self.backup_history_id,
            self.backup_event_id,
            self.history_id,
        ):
            _uuid(value)
        for value in (
            self.intent_digest,
            self.backup_digest,
            self.fingerprint_digest,
            self.tail_digest,
            self.review_digest,
            self.exclusions_digest,
        ):
            _digest(value)
        _integer(self.departed_generation, minimum=0)
        _integer(self.backup_event_sequence)
        _integer(self.cutover_iat)
        if self.history_id in {
            self.identity.store_id,
            self.identity.history_id,
            self.identity.initialization_id,
            self.departed_history_id,
            self.backup_history_id,
            self.restore_id,
            self.anchor_id,
        }:
            raise CoreStorageUnavailable("Restore must introduce an unused history identity.")

    def to_payload(self):
        result = asdict(self)
        if self.recovery is None:
            result.pop("recovery")
        else:
            result["recovery"] = self.recovery.to_payload()
        return result

    @classmethod
    def from_payload(cls, payload):
        try:
            values = dict(payload)
            values["identity"] = CoreStoreIdentity(**values["identity"])
            if values.get("recovery") is not None:
                values["recovery"] = CoreStorageRecovery.from_payload(values["recovery"])
            result = cls(**values)
            if result.to_payload() != payload:
                raise ValueError
            return result
        except KeyError, TypeError, ValueError:
            raise CoreStorageUnavailable("Restore provenance is invalid.") from None

    @property
    def digest(self):
        return storage_payload_digest(self.to_payload())

    def admission(self, event_id, sequence):
        return CoreHistoryAdmission(
            self.identity,
            self.history_id,
            event_id,
            sequence,
            self.digest,
            self.cutover_iat,
            self.anchor_id,
            self.anchor_digest,
        )


@dataclass(frozen=True, slots=True)
class CoreStorageFingerprint:
    """Content-free digest of one admitted native snapshot, including non-MVCC sequences."""

    history: CoreHistoryAdmission
    migration_digest: str
    schema_digest: str
    rows_digest: str
    sequences_digest: str
    event_id: str
    event_sequence: int
    table_counts: tuple[tuple[str, int], ...]

    def __post_init__(self):
        if type(self.history) is not CoreHistoryAdmission or self.history.anchor_id is None:
            raise CoreStorageUnavailable("Native snapshot requires an enrolled current history.")
        for value in (
            self.migration_digest,
            self.schema_digest,
            self.rows_digest,
            self.sequences_digest,
        ):
            _digest(value)
        _uuid(self.event_id)
        _integer(self.event_sequence)
        # Retained plugin tables count alongside the fixed Core schema, even after uninstall.
        if type(self.table_counts) is not tuple or not self.table_counts:
            raise CoreStorageUnavailable("Native snapshot table roster is invalid.")
        if len(self.table_counts) > MAX_BACKUP_TABLES:
            raise BackupCapacityExceeded("Native snapshot exceeds the backup table limit.")
        names = []
        for pair in self.table_counts:
            if type(pair) is not tuple or len(pair) != 2:
                raise CoreStorageUnavailable("Native snapshot table counts are invalid.")
            name, count = pair
            if (
                type(name) is not str
                or not name
                or not name.isascii()
                or not name.replace("_", "a").isalnum()
            ):
                raise CoreStorageUnavailable("Native snapshot table name is invalid.")
            _integer(count, minimum=0)
            names.append(name)
        if names != sorted(set(names)):
            raise CoreStorageUnavailable("Native snapshot table roster is ambiguous.")

    def to_payload(self):
        return asdict(self)

    @property
    def digest(self):
        return storage_payload_digest(self.to_payload())


# One capture budget for all native adapters and the physical object index.
# Unresolved work and deletion exclusions have a separate recovery budget.
MAX_BACKUP_TABLES = 512
MAX_OBJECT_REFERENCES = 100_000
MAX_RETAINED_RECORDS = 10000
MAX_RETAINED_BYTES = 8 * 1024 * 1024
RETAINED_TERMINAL_STATES = {
    "completed",
    "failed",
    "cancelled",
    "skipped",
    "removed",
    "settled",
    "disposed",
}
RETAINED_WORK_STATES = RETAINED_TERMINAL_STATES | {
    "queued",
    "pending",
    "running",
    "dispatching",
    "applied",
    "held",
    "cancellation_requested",
    "outcome_unknown",
    "unresolved",
}
RETAINED_QUERY_TERMINAL_STATES = {"succeeded", "response_rejected", "failed"}
RETAINED_QUERY_STATES = RETAINED_QUERY_TERMINAL_STATES | {
    "prepared",
    "in_flight",
    "outcome_unknown",
}
RETAINED_WORK_REFERENCES = (
    "job_id",
    "run_id",
    "move_id",
    "turn_id",
    "conversation_id",
    "session_id",
    "input_id",
    "node_id",
    "operation_id",
    "attempt_id",
    "authority_id",
)


@dataclass(frozen=True, slots=True)
class RetainedWorkFact:
    history_id: str
    kind: str
    record_id: str
    event_id: str
    event_sequence: int
    state: str
    event_digest: str
    related: tuple[tuple[str, str], ...] = ()

    def __post_init__(self):
        for value in (self.history_id, self.record_id, self.event_id):
            _uuid(value)
        if (
            self.kind
            not in {"job", "run", "move", "turn", "input", "attempt_authority", "relevance_query"}
            or self.state
            not in (
                RETAINED_QUERY_STATES if self.kind == "relevance_query" else RETAINED_WORK_STATES
            )
            or type(self.event_sequence) is not int
            or self.event_sequence < 1
            or type(self.related) is not tuple
        ):
            raise CoreStorageUnavailable("Retained work facts are invalid.")
        _digest(self.event_digest)
        if len({name for name, _ in self.related}) != len(self.related):
            raise CoreStorageUnavailable("Retained work references are duplicated.")
        for name, value in self.related:
            if name not in RETAINED_WORK_REFERENCES:
                raise CoreStorageUnavailable("Retained work reference is unsupported.")
            _uuid(value)


@dataclass(frozen=True, slots=True)
class CoreRestoreRetention:
    history: CoreHistoryAdmission
    backup_history_id: str
    backup_event_id: str
    backup_event_sequence: int
    head_event_id: str
    head_sequence: int
    event_count: int
    stream_digest: str
    review: tuple[RetainedWorkFact, ...]
    exclusions: tuple[PermanentDeletionExclusion, ...]

    def __post_init__(self):
        from branespace.kernel.domain.agents.sessions.deletion import (
            PermanentDeletionExclusion,
            permanent_exclusions_digest,
        )

        if type(self.history) is not CoreHistoryAdmission:
            raise CoreStorageUnavailable("Retained history is invalid.")
        for value in (self.backup_history_id, self.backup_event_id, self.head_event_id):
            _uuid(value)
        for value in (self.backup_event_sequence, self.head_sequence, self.event_count):
            if type(value) is not int or value < 1:
                raise CoreStorageUnavailable("Retained event prefix is invalid.")
        if self.event_count > self.head_sequence:
            raise CoreStorageUnavailable("Retained event count exceeds its prefix.")
        _digest(self.stream_digest)
        if (
            type(self.review) is not tuple
            or type(self.exclusions) is not tuple
            or len(self.review) + len(self.exclusions) > MAX_RETAINED_RECORDS
            or any(type(value) is not RetainedWorkFact for value in self.review)
            or any(type(value) is not PermanentDeletionExclusion for value in self.exclusions)
        ):
            raise CoreStorageUnavailable("Restore retention exceeds the supported bounded profile.")
        if len({(value.kind, value.record_id) for value in self.review}) != len(self.review):
            raise CoreStorageUnavailable("Retained work identities are duplicated.")
        if self.exclusions != tuple(
            sorted(self.exclusions, key=lambda x: x.deletion.conversation_id)
        ):
            raise CoreStorageUnavailable("Retained exclusions are not canonically ordered.")
        permanent_exclusions_digest(self.exclusions)
        if len(self.to_bytes()) > MAX_RETAINED_BYTES:
            raise CoreStorageUnavailable("Restore retention exceeds the supported byte profile.")

    def payload(self):
        return asdict(self)

    def to_bytes(self):
        return json.dumps(
            self.payload(), sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()

    @classmethod
    def from_payload(cls, value):
        from branespace.kernel.domain.agents.sessions.deletion import PermanentDeletionExclusion

        try:
            history = value["history"]
            return cls(
                **{
                    **value,
                    "history": CoreHistoryAdmission(
                        **{**history, "identity": CoreStoreIdentity(**history["identity"])}
                    ),
                    "review": tuple(
                        RetainedWorkFact(**{**item, "related": tuple(map(tuple, item["related"]))})
                        for item in value["review"]
                    ),
                    "exclusions": tuple(
                        PermanentDeletionExclusion.from_payload(item)
                        for item in value["exclusions"]
                    ),
                }
            )
        except KeyError, ValueError, TypeError:
            raise CoreStorageUnavailable("Retained restore artifact is invalid.") from None

    @property
    def tail_digest(self):
        return storage_payload_digest(
            {
                "history": self.history.to_payload(),
                "head_event_id": self.head_event_id,
                "head_sequence": self.head_sequence,
                "event_count": self.event_count,
                "stream_digest": self.stream_digest,
            }
        )

    @property
    def review_digest(self):
        return storage_payload_digest([asdict(value) for value in self.review])

    @property
    def exclusions_digest(self):
        from branespace.kernel.domain.agents.sessions.deletion import permanent_exclusions_digest

        return permanent_exclusions_digest(self.exclusions)
