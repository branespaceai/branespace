"""Display labels for exact record revisions named by a verified local tool result."""

from collections.abc import Mapping

from branespace.app.services.agents.tools.preparation.tools import resolve_typed_tool_projection
from branespace.app.services.extensions.domain_records.authority import (
    resolve_domain_record_authority,
)
from branespace.app.services.extensions.domain_records.catalog import (
    list_activated_domain_record_types,
)
from branespace.app.services.extensions.runtime import current_runtime_loading_result
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.storage import (
    RecordFieldsIntegrityError,
    RecordSchemaUnavailable,
)
from branespace.kernel.domain.extensions.domain_records import (
    project_domain_record_text,
    validate_domain_record_revision,
    validate_domain_record_uuid,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray
from branespace.kernel.services.extensions.plugins.declaration_identity_history import (
    DOMAIN_RECORD_DECLARATION_DIGESTS_FIELD,
)
from branespace.kernel.services.extensions.records.references import resolve_historical_version

_RECORD_SERVICE = "domain.records.service.v1"


def _captured_rows(data):
    rows = data.get("rows")
    if not isinstance(rows, list | FrozenJsonArray) or not 1 <= len(rows) <= 50:
        return ()
    coordinates = []
    for row in rows:
        if not isinstance(row, Mapping):
            return ()
        coordinates.append(
            (
                validate_domain_record_uuid("record_id", row.get("record_id")),
                validate_domain_record_revision(row.get("revision")),
            )
        )
    if len({record_id for record_id, _ in coordinates}) != len(coordinates):
        return ()
    return tuple(coordinates)


def _can_read_type(resolved, binding, view, record_type):
    family = resolved.family
    if (
        family.execution_context is None
        or family.execution_context_digest != binding["execution_context_digest"]
        or resolved.provider_contribution.plugin_id != view["declaring_plugin_id"]
        or resolved.provider_contribution.activated_manifest_digest != view["manifest_digest"]
        or resolved.provider_contribution.runtime_artifact_revision
        != view["runtime_artifact_revision"]
        or any(
            resolved.projection.payload[key] != binding[key]
            for key in (
                "provider_id",
                "capability_name",
                "contract_id",
                "contract_digest",
                "contract_steward_plugin_id",
            )
        )
    ):
        return False
    return any(
        entry["record_type_id"] == record_type and "read" in entry["operations"]
        for service in family.execution_context["host_services"]
        if service["service_id"] == _RECORD_SERVICE
        for entry in service["scope"].get("record_access", ())
    )


def historical_result_labels(*, home, roots, runtime, session, principal, event, view, data):
    binding = event.payload["binding"]
    record_type = data.get("record_type_id")
    if (
        runtime is None
        or type(record_type) is not str
        or not any(
            item["service_id"] == _RECORD_SERVICE for item in binding["host_service_bindings"]
        )
    ):
        return None
    coordinates = _captured_rows(data)
    if not coordinates or all(row.get("record_label") for row in data["rows"]):
        return None
    runtime = current_runtime_loading_result(runtime)
    resolved = resolve_typed_tool_projection(runtime, projection_id=binding["projection_id"])
    if not _can_read_type(resolved, binding, view, record_type):
        return None
    original = event.payload["view"]
    activation = session.events.get_event_at_sequence(original["activation_lifecycle_revision"])
    if (
        activation is None
        or activation.sequence >= event.sequence
        or activation.source != PLUGIN_EVENT_SOURCE
        or activation.event_type != PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
        or activation.payload.get("plugin_id") != view["declaring_plugin_id"]
        or activation.payload.get("manifest_digest") != original["manifest_digest"]
        or activation.payload.get("runtime_artifact_revision")
        != original["runtime_artifact_revision"]
    ):
        return None
    home = resolve_home(home)
    records = list_activated_domain_record_types(
        app_home=home,
        plugin_source_roots=roots,
        storage_session=session,
        publication=runtime._publication_metadata,
    )
    for record in records:
        if (
            record.declaring_plugin_id == view["declaring_plugin_id"]
            and record.declaration.record_type_id == record_type
        ):
            break
    else:
        return None
    identity = {"record_type_id": record_type, "declaration_digest": record.declaration_digest}
    if (
        identity not in activation.payload.get(DOMAIN_RECORD_DECLARATION_DIGESTS_FIELD, ())
        or record.manifest_digest != view["manifest_digest"]
        or record.schema_request is None
    ):
        return None
    label_field = record.declaration.display.label_field.removeprefix("/")
    columns = data.get("columns", [])
    if not isinstance(columns, list | FrozenJsonArray) or label_field in columns:
        return None
    if not resolve_domain_record_authority(
        app_home=home, activated=record, storage_session=session
    ).is_core_local:
        return None
    # This session belongs exclusively to the result read. Both native operations
    # verify ownership of the stable record under the same private principal.
    session.record_fields = session.record_fields.for_private_scope(principal)
    labels = []
    available_bytes = 8 * 1024 - len(coordinates) * 5
    for (record_id, revision), row in zip(coordinates, data["rows"], strict=True):
        if row.get("record_label"):
            labels.append(None)
            continue
        label = None
        try:
            version = resolve_historical_version(
                session,
                record.schema_request,
                record.declaration,
                record_id,
                revision,
                before_sequence=event.sequence,
            )
            document = session.record_fields.read(
                request=record.schema_request, record_type_id=record_type, version=version.key
            )
            candidate = project_domain_record_text(record.declaration, document)[0]
            size = len(canonical_json_bytes(candidate))
            if size <= available_bytes and len(candidate) <= 256:
                label = candidate
                available_bytes -= size
        except RecordFieldsIntegrityError, ValueError:
            pass
        except RecordSchemaUnavailable:
            return None
        labels.append(label)
    return labels if any(labels) else None
