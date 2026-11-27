"""Inert Web activation pins consumed once by a native maintenance owner.

This module conveys neither custody nor selectors. The native supervisor owns
settlement and replay prevention; preparation and activation retain their
existing shared owners and the initiating HTTP actor and command origin.
"""

import hashlib
import secrets
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from uuid import UUID, uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.bootstrap.home.paths import resolve_home
from branespace.bootstrap.storage.runtime import require_storage_maintenance
from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaApprovalChanged,
    RecordSchemaUnavailable,
)
from branespace.kernel.domain.extensions.plugins import (
    validate_lifecycle_identifier,
    validate_lifecycle_version,
)
from branespace.kernel.domain.extensions.runtime_artifacts import validate_runtime_artifact_digest
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.events import validate_optional_actor_id
from branespace.kernel.services.extensions.plugins.activation import (
    ACTIVATION_RECORD_SCHEMA_REQUIRED,
)

from .commands import activate_plugin
from .dtos import PluginActivationCommandResult, PluginLifecycleExpectedIdentity
from .record_preparation import (
    inspect_web_preparation,
    prepare_record_schema_under_maintenance,
)

_SCHEMA = "branespace.plugin_record_preparation_intent.v2"
_PAYLOAD_KEYS = frozenset(
    {
        "schema",
        "request_id",
        "monitor_token_digest",
        "activation_failure_event_id",
        "core_generation_id",
        "command_origin",
        "actor_id",
        "plugin_id",
        "version",
        "manifest_digest",
        "runtime_artifact_revision",
        "storage_binding_digest",
        "storage_history_id",
    }
)


@dataclass(frozen=True, slots=True)
class RecordPreparationIntent:
    request_id: str
    core_generation_id: str
    actor_id: str
    plugin_id: str
    version: str
    manifest_digest: str
    runtime_artifact_revision: str | None
    storage_binding_digest: str
    storage_history_id: str
    monitor_token_digest: str
    activation_failure_event_id: str
    command_origin: str = LOCAL_HTTP_COMMAND_ORIGIN

    def __post_init__(self):
        _validate_uuid(self.request_id, version=4)
        _validate_uuid(self.core_generation_id)
        _validate_uuid(self.activation_failure_event_id)
        _validate_uuid(self.storage_history_id)
        if not _is_hex_digest(self.monitor_token_digest):
            raise ValueError("Preparation monitor identity is invalid.")
        if type(self.command_origin) is not str or self.command_origin != LOCAL_HTTP_COMMAND_ORIGIN:
            raise ValueError("Record preparation requires its initiating HTTP origin.")
        _validate_string(self.actor_id)
        validate_optional_actor_id(self.actor_id)
        _validate_string(self.plugin_id)
        validate_lifecycle_identifier("plugin_id", self.plugin_id)
        _validate_string(self.version)
        validate_lifecycle_version(self.version)
        _validate_digest(self.manifest_digest)
        if self.runtime_artifact_revision is not None:
            _validate_digest(self.runtime_artifact_revision)
        if not _is_hex_digest(self.storage_binding_digest):
            raise ValueError("Record preparation storage identity is invalid.")

    def require_binding(self, selected):
        if _binding_digest(selected) != self.storage_binding_digest:
            raise RecordSchemaApprovalChanged(
                "The selected database changed before plugin preparation."
            )

    def matches_request(self, request):
        return request is not None and _request_identity(request) == (
            self.plugin_id,
            self.version,
            self.manifest_digest,
            self.runtime_artifact_revision,
        )

    def to_payload(self) -> dict[str, object]:
        return {"schema": _SCHEMA, **asdict(self)}

    @classmethod
    def from_payload(cls, payload: object) -> RecordPreparationIntent:
        if (
            type(payload) is not dict
            or payload.keys() != _PAYLOAD_KEYS
            or type(payload["schema"]) is not str
            or payload["schema"] != _SCHEMA
        ):
            raise ValueError("Record preparation intent is invalid.")
        return cls(**{key: value for key, value in payload.items() if key != "schema"})


def capture_record_preparation_intent(
    *,
    home,
    plugin_source_roots,
    result,
    core_generation_id,
    actor_id,
    selected_storage=None,
    monitor_token_digest=None,
) -> RecordPreparationIntent:
    """Pin one failed activation while its Core still retains runtime custody."""
    if (
        type(result) is not PluginActivationCommandResult
        or result.failure_code != ACTIVATION_RECORD_SCHEMA_REQUIRED
        or result.activated is not False
    ):
        raise RecordSchemaUnavailable("Record preparation requires an exact activation attempt.")
    home = resolve_home(home)
    with (
        nullcontext(selected_storage) if selected_storage is not None else select_core_storage(home)
    ) as selected:
        request, failure_id, history_id = inspect_web_preparation(
            home=home,
            plugin_source_roots=tuple(plugin_source_roots),
            selected=selected,
            result=result,
            actor_id=actor_id,
        )
        if request is None or _request_identity(request) != (
            result.plugin_id,
            result.version,
            result.manifest_digest,
            result.runtime_artifact_revision,
        ):
            raise RecordSchemaApprovalChanged("The plugin changed after the activation attempt.")
        return RecordPreparationIntent(
            request_id=str(uuid4()),
            monitor_token_digest=(
                secrets.token_hex(32) if monitor_token_digest is None else monitor_token_digest
            ),
            activation_failure_event_id=failure_id,
            core_generation_id=core_generation_id,
            actor_id=actor_id,
            plugin_id=request.plugin_id,
            version=request.plugin_version,
            manifest_digest=request.manifest_digest,
            runtime_artifact_revision=request.runtime_artifact_revision,
            storage_binding_digest=_binding_digest(selected),
            storage_history_id=history_id,
        )


def execute_record_preparation_intent(
    *,
    home,
    plugin_source_roots,
    intent,
    custody,
    progress=None,
    phase_changed=None,
    explicit_resume=False,
):
    """Prepare and activate exact pins under already-held native maintenance."""
    if type(intent) is not RecordPreparationIntent:
        raise RecordSchemaUnavailable("Record preparation intent is unavailable.")
    home = resolve_home(home)
    require_storage_maintenance(custody, home)
    roots = tuple(plugin_source_roots)
    if phase_changed is not None:
        phase_changed("checking")
    with select_core_storage(home) as selected:
        intent.require_binding(selected)
        if phase_changed is not None:
            phase_changed("preparing")
        prepare_record_schema_under_maintenance(
            home=home,
            plugin_id=intent.plugin_id,
            plugin_source_roots=roots,
            custody=custody,
            selected_storage=selected,
            expected_intent=intent,
            progress=progress,
            explicit_resume=explicit_resume,
        )
    if phase_changed is not None:
        phase_changed("activating")
    require_storage_maintenance(custody, home)
    with select_core_storage(home) as selected:
        intent.require_binding(selected)
        result = activate_plugin(
            home=home,
            plugin_id=intent.plugin_id,
            plugin_source_roots=roots,
            command_origin=intent.command_origin,
            actor_id=intent.actor_id,
            expected_identity=PluginLifecycleExpectedIdentity(
                source_version=intent.version,
                source_manifest_digest=intent.manifest_digest,
                lifecycle_version=intent.version,
                lifecycle_state="enabled",
            ),
            storage_provider=selected.conversation_storage(),
        )
        if result.activated is not True:
            raise RecordSchemaUnavailable("The prepared plugin could not be activated.")
        return result


def _request_identity(request):
    return (
        request.plugin_id,
        request.plugin_version,
        request.manifest_digest,
        request.runtime_artifact_revision,
    )


def _binding_digest(selected):
    return hashlib.sha256(selected.binding.to_bytes()).hexdigest()


def _validate_uuid(value, *, version=None):
    if type(value) is not str or len(value) != 36:
        raise ValueError("Record preparation identity is invalid.")
    parsed = UUID(value)
    if str(parsed) != value or (version is not None and parsed.version != version):
        raise ValueError("Record preparation identity is invalid.")


def _validate_string(value):
    if (
        type(value) is not str
        or not 1 <= len(value) <= 128
        or value != value.strip()
        or any(not character.isprintable() for character in value)
    ):
        raise ValueError("Record preparation text identity is invalid.")


def _validate_digest(value):
    if type(value) is not str:
        raise ValueError("Record preparation artifact identity is invalid.")
    validate_runtime_artifact_digest(value)


def _is_hex_digest(value):
    return (
        type(value) is str
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )
