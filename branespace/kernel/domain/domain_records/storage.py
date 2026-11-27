"""Exact host inputs for selected native record storage and schema maintenance.

Record features consume the existing record boundary. This contract exposes
inert declarations, never a database connection, table name or SQL statement.
"""

import hashlib
from dataclasses import dataclass

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.domain_records import (
    MAX_DOMAIN_RECORD_TYPES,
    DomainRecordTypeDeclaration,
    domain_record_declaration_digest,
    validate_domain_record_revision,
    validate_domain_record_uuid,
)
from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    validate_lifecycle_identifier,
    validate_lifecycle_version,
)
from branespace.kernel.domain.extensions.runtime_artifacts import validate_runtime_artifact_digest
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
)


class RecordFieldsIntegrityError(RuntimeError):
    """Native fields cannot prove the exact immutable version; no document fallback."""


class RecordSchemaUnavailable(CoreStorageUnavailable):
    """Exact native preparation is absent, unsupported, unsettled or inconsistent."""


class RecordSchemaApprovalChanged(RecordSchemaUnavailable):
    """The selected release, installation or database differs from the approved update."""


class RecordSchemaPreparationStopped(RecordSchemaUnavailable):
    """The native owner honored an explicit stop at a preparation checkpoint."""


@dataclass(frozen=True, slots=True)
class RecordSchemaPreparationInputs:
    """Closed operator observation; neither runtime readiness nor DDL authority."""

    plugin_id: str
    revision: CoreStorageRevision
    history: CoreHistoryAdmission
    lifecycle_record: PluginLifecycleRecord | None
    has_pending_agent_activity: bool
    activation_event: Event | None = None
    activation_failure: Event | None = None
    subsequent_decisions: tuple[Event, ...] = ()

    def __post_init__(self):
        validate_lifecycle_identifier("plugin_id", self.plugin_id)
        if (
            type(self.revision) is not CoreStorageRevision
            or type(self.history) is not CoreHistoryAdmission
            or self.history.identity != self.revision.identity
            or type(self.has_pending_agent_activity) is not bool
            or type(self.subsequent_decisions) is not tuple
            or len(self.subsequent_decisions) > 2
            or None in self.subsequent_decisions
            or (self.subsequent_decisions and self.activation_failure is None)
            or any(
                type(event) is not Event or event.payload.get("plugin_id") != self.plugin_id
                for event in (
                    self.activation_event,
                    self.activation_failure,
                    *self.subsequent_decisions,
                )
                if event is not None
            )
            or self.activation_event is not None
            and self.lifecycle_record is None
            or self.lifecycle_record is not None
            and (
                type(self.lifecycle_record) is not PluginLifecycleRecord
                or self.lifecycle_record.plugin_id != self.plugin_id
            )
        ):
            raise RecordSchemaUnavailable("Record preparation input identity is invalid.")
        if self.subsequent_decisions:
            sequence = self.activation_failure.sequence
            for event in self.subsequent_decisions:
                if event.sequence <= sequence:
                    raise RecordSchemaUnavailable("Plugin preparation decisions are out of order.")
                sequence = event.sequence

    @property
    def activation_failure_event_id(self) -> str | None:
        return self.activation_failure.id if self.activation_failure is not None else None


@dataclass(frozen=True, slots=True)
class RecordVersionKey:
    record_id: str
    revision: int
    version_id: str
    content_object_id: str

    def __post_init__(self):
        for name in ("record_id", "version_id"):
            validate_domain_record_uuid(name, getattr(self, name))
        validate_domain_record_revision(self.revision)
        if (
            type(self.content_object_id) is not str
            or len(self.content_object_id) != 64
            or any(c not in "0123456789abcdef" for c in self.content_object_id)
        ):
            raise RecordFieldsIntegrityError("Native record content identity is invalid.")


@dataclass(frozen=True, slots=True)
class RecordVersion(RecordVersionKey):
    lifecycle_event_id: str

    def __post_init__(self):
        RecordVersionKey.__post_init__(self)
        validate_domain_record_uuid("lifecycle_event_id", self.lifecycle_event_id)

    @property
    def key(self):
        return RecordVersionKey(
            self.record_id, self.revision, self.version_id, self.content_object_id
        )


@dataclass(frozen=True, slots=True)
class RecordSchemaRequest:
    """One exact installed release's complete same-plugin declaration set.

    A request is inert and conveys no approval, current selection or operator
    authority. The host must retain exclusive maintenance and revalidate the
    installation candidate before dispatch; the adapter independently proves
    its captured database revision and native exclusion.
    """

    plugin_id: str
    plugin_version: str
    manifest_digest: str
    runtime_artifact_revision: str | None
    declarations: tuple[DomainRecordTypeDeclaration, ...]

    def __post_init__(self):
        object.__setattr__(
            self, "plugin_id", validate_lifecycle_identifier("plugin_id", self.plugin_id)
        )
        object.__setattr__(self, "plugin_version", validate_lifecycle_version(self.plugin_version))
        object.__setattr__(
            self,
            "manifest_digest",
            validate_runtime_artifact_digest(self.manifest_digest, field_name="manifest_digest"),
        )
        if self.runtime_artifact_revision is not None:
            object.__setattr__(
                self,
                "runtime_artifact_revision",
                validate_runtime_artifact_digest(
                    self.runtime_artifact_revision, field_name="runtime_artifact_revision"
                ),
            )
        if (
            type(self.declarations) is not tuple
            or not 1 <= len(self.declarations) <= MAX_DOMAIN_RECORD_TYPES
            or any(type(item) is not DomainRecordTypeDeclaration for item in self.declarations)
            or len({item.record_type_id for item in self.declarations}) != len(self.declarations)
        ):
            raise RecordSchemaUnavailable("Native record declaration set is invalid.")
        identifiers = {item.record_type_id for item in self.declarations}
        if any(
            reference.target_record_type_id not in identifiers
            for item in self.declarations
            for reference in item.record_references
        ):
            raise RecordSchemaUnavailable("Native record reference target is undeclared.")
        object.__setattr__(
            self,
            "declarations",
            tuple(sorted(self.declarations, key=lambda item: item.record_type_id)),
        )

    @property
    def facts(self):
        return {
            "plugin_id": self.plugin_id,
            "plugin_version": self.plugin_version,
            "manifest_digest": self.manifest_digest,
            "runtime_artifact_revision": self.runtime_artifact_revision,
            "declarations": [
                {
                    "record_type_id": item.record_type_id,
                    "declaration_digest": domain_record_declaration_digest(self.plugin_id, item),
                }
                for item in self.declarations
            ],
        }

    @property
    def digest(self):
        return "sha256:" + hashlib.sha256(canonical_json_bytes(self.facts)).hexdigest()


@dataclass(frozen=True, slots=True)
class RecordSchemaReceipt:
    request_digest: str
    completion_event_id: str

    def __post_init__(self):
        validate_runtime_artifact_digest(self.request_digest, field_name="request_digest")
        validate_domain_record_uuid("completion_event_id", self.completion_event_id)
