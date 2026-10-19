"""Prepare one installed record schema under existing exclusive setup custody.

The installed lifecycle coordinator may invoke this while Core is stopped. It is
not an HTTP DDL endpoint or an extra user-facing maintenance command.
"""

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.bootstrap.home.paths import resolve_home
from branespace.bootstrap.storage.runtime import require_storage_maintenance
from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaRequest,
    RecordSchemaUnavailable,
)
from branespace.kernel.services.extensions.plugins.activation import (
    activation_candidate_for,
    manifest_contract_digest,
    preflight_record_for,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    build_activation_preflight_report,
)


def prepare_record_schema_under_maintenance(
    *,
    home,
    plugin_id,
    plugin_source_roots,
    custody,
    vault=None,
    expected_request=None,
):
    home = resolve_home(home)
    require_storage_maintenance(custody, home)
    selected = select_core_storage(home, vault=vault)
    request = _preparation_request(home, plugin_id, plugin_source_roots, selected)
    if expected_request is not None and request != expected_request:
        raise RecordSchemaUnavailable("The plugin changed before record schema preparation.")
    if request is None:
        return None
    port = selected.record_schema_maintenance()
    if port is None:
        raise RecordSchemaUnavailable("The selected adapter cannot prepare native record schemas.")
    # This receipt is not activation. Activation repeats current candidate and
    # artifact admission and verifies this exact native receipt in its writer.
    return port.prepare(request)


def inspect_record_schema_preparation(*, home, plugin_id, plugin_source_roots, selected):
    """Capture exact inert preparation inputs before an installed service stops.

    The caller retains ordinary runtime custody. Immutable local artifact staging
    conveys no DDL authority; the coordinator checks the preceding exact attempt.
    """
    return _preparation_request(resolve_home(home), plugin_id, plugin_source_roots, selected)


def _preparation_request(home, plugin_id, plugin_source_roots, selected):
    from .commands import (
        activation_runtime_artifact_phase_is_current,
        activation_runtime_artifact_phase_result,
    )

    discovery = discover_source_plugins(tuple(plugin_source_roots))
    candidates = discover_activation_manifest_candidates(discovery)
    candidate = activation_candidate_for(plugin_id, candidates)
    if candidate is None or candidate.manifest is None:
        raise RecordSchemaUnavailable("Record preparation requires an exact installed candidate.")
    manifest = candidate.manifest
    if not manifest.domain_record_types:
        return None
    with (
        selected.conversation_storage().runtime_session(readonly=True) as session,
        session.read_snapshot(),
    ):
        preflight = preflight_record_for(
            plugin_id,
            build_activation_preflight_report(
                lifecycle_records=session.lifecycle.list_records(),
                activation_candidates=candidates,
                source_conflicts=discovery.conflicts,
            ),
        )
        if not preflight.eligible or preflight.skipped:
            raise RecordSchemaUnavailable("The plugin is not eligible for record preparation.")
        # Active work is never stopped implicitly by preparing a schema.
        if session.plugin_activity.has_pending_agent_activity():
            raise RecordSchemaUnavailable("Active work postpones record schema preparation.")
    port = selected.record_schema_maintenance()
    if port is None:
        raise RecordSchemaUnavailable("The selected adapter cannot prepare native record schemas.")
    phase = activation_runtime_artifact_phase_result(
        app_home=home,
        plugin_id=plugin_id,
        activation_candidates=candidates,
    )
    if manifest.runtime_artifacts and (
        phase is None
        or not activation_runtime_artifact_phase_is_current(app_home=home, phase=phase)
    ):
        raise RecordSchemaUnavailable("Record preparation requires verified plugin artifacts.")
    return RecordSchemaRequest(
        manifest.id,
        manifest.version,
        manifest_contract_digest(manifest),
        None if phase is None else phase.runtime_artifact_revision,
        manifest.domain_record_types,
    )
