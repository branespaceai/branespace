from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path

from branespace.app.runtime.plugins.catalog_metadata import read_plugin_catalog
from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.management.persistence.storage import (
    plugin_configuration_storage_scope,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import (
    PluginConfigurationProvider,
    PluginConfigurationStorageError,
)
from branespace.kernel.services.extensions.plugins.activation import (
    PluginActivationStatus,
    activation_statuses_from_events,
    manifest_contract_digest,
    plugin_is_currently_activated,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    PluginActivationPreflightRecord,
    build_activation_preflight_report,
)
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourceManifestConflict,
    SourceManifestError,
    SourcePluginDiscovery,
    SourcePluginRecord,
    is_source_only_contract_manifest,
)

from .dtos import (
    PluginListEntry,
    PluginListResult,
    PluginPreflightBlockerResult,
    PluginPreflightEntry,
    PluginPreflightResult,
    PluginSourceConflictResult,
    PluginSourceErrorResult,
)
from .preview import plugin_preview_descriptor


def list_plugins(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_loaded_plugin_ids: Iterable[str] = (),
    storage_provider: PluginConfigurationProvider | None = None,
) -> PluginListResult:
    app_home = resolve_home(home)
    source_roots = tuple(plugin_source_roots)
    runtime_loaded_plugin_ids = frozenset(runtime_loaded_plugin_ids)
    discovery = discover_source_plugins(source_roots)
    (lifecycle_records, lifecycle_error), (activation_statuses, activation_error) = (
        configuration_facts_for_home(app_home, storage_provider=storage_provider)
    )

    return project_plugin_list(
        app_home=app_home,
        source_roots=source_roots,
        discovery=discovery,
        lifecycle_records=lifecycle_records,
        lifecycle_error=lifecycle_error,
        activation_statuses=activation_statuses,
        activation_error=activation_error,
        runtime_loaded_plugin_ids=runtime_loaded_plugin_ids,
    )


def project_plugin_list(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    discovery: SourcePluginDiscovery,
    lifecycle_records: tuple[PluginLifecycleRecord, ...],
    lifecycle_error: str | None,
    activation_statuses: Mapping[str, PluginActivationStatus],
    activation_error: str | None,
    runtime_loaded_plugin_ids: frozenset[str],
) -> PluginListResult:
    """Project supplied configuration facts; catalog files are read without storage."""
    source_by_id = {record.manifest.id: record for record in discovery.records}
    lifecycle_by_id = {record.plugin_id: record for record in lifecycle_records}
    plugin_ids = tuple(sorted(set(source_by_id) | set(lifecycle_by_id)))

    return PluginListResult(
        app_home=app_home,
        source_roots=source_roots,
        source_discovered_count=len(discovery.records),
        source_error_count=len(discovery.errors),
        source_conflict_count=len(discovery.conflicts),
        source_errors=source_error_results(discovery.errors),
        source_conflicts=source_conflict_results(discovery.conflicts),
        lifecycle_record_count=len(lifecycle_records),
        lifecycle_error=lifecycle_error,
        activation_error=activation_error,
        entries=tuple(
            plugin_list_entry(
                plugin_id=plugin_id,
                source_record=source_by_id.get(plugin_id),
                lifecycle_record=lifecycle_by_id.get(plugin_id),
                lifecycle_unavailable=lifecycle_error is not None,
                activation_statuses=activation_statuses,
                runtime_loaded_plugin_ids=runtime_loaded_plugin_ids,
            )
            for plugin_id in plugin_ids
        ),
    )


def preflight_plugins(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    storage_provider: PluginConfigurationProvider | None = None,
) -> PluginPreflightResult:
    if storage_provider is not None and not callable(
        getattr(storage_provider, "runtime_session", None)
    ):
        raise PluginConfigurationStorageError(
            "Plugin activation preflight is unavailable through the configuration-only storage profile."
        )
    app_home = resolve_home(home)
    source_roots = tuple(plugin_source_roots)
    discovery = discover_source_plugins(source_roots)
    (lifecycle_records, lifecycle_error), _ = configuration_facts_for_home(
        app_home, storage_provider=storage_provider
    )

    if lifecycle_error is None:
        activation_candidates = discover_activation_manifest_candidates(discovery)
        report = build_activation_preflight_report(
            lifecycle_records=lifecycle_records,
            activation_candidates=activation_candidates,
            source_conflicts=discovery.conflicts,
        )
        lifecycle_by_id = {record.plugin_id: record for record in lifecycle_records}
        entries = tuple(
            plugin_preflight_entry(
                record,
                lifecycle_record=lifecycle_by_id[record.plugin_id],
            )
            for record in report.records
        )
        if storage_provider is not None:
            from .selected_activation import registration_preflight_entries

            entries = registration_preflight_entries(entries, activation_candidates)
            eligible_count = sum(entry.preflight_state == "eligible" for entry in entries)
            blocked_count = sum(entry.preflight_state == "blocked" for entry in entries)
            skipped_count = len(entries) - eligible_count - blocked_count
        else:
            eligible_count = report.eligible_count
            blocked_count = report.blocked_count
            skipped_count = report.skipped_count
    else:
        entries = ()
        eligible_count = 0
        blocked_count = 0
        skipped_count = 0

    return PluginPreflightResult(
        app_home=app_home,
        source_roots=source_roots,
        source_discovered_count=len(discovery.records),
        source_error_count=len(discovery.errors),
        source_conflict_count=len(discovery.conflicts),
        source_errors=source_error_results(discovery.errors),
        source_conflicts=source_conflict_results(discovery.conflicts),
        lifecycle_record_count=len(lifecycle_records),
        lifecycle_error=lifecycle_error,
        eligible_count=eligible_count,
        blocked_count=blocked_count,
        skipped_count=skipped_count,
        entries=entries,
    )


def configuration_facts_for_session(session, *, plugin_ids=None):
    """Read activation facts in the caller's selected snapshot or transaction."""
    facts = session.lifecycle.current_activation_facts(
        **({} if plugin_ids is None else {"plugin_ids": plugin_ids})
    )
    records = tuple(item.lifecycle for item in facts)
    statuses = activation_statuses_from_events(
        item.activation_event for item in facts if item.activation_event is not None
    )
    return records, statuses


def configuration_facts_for_home(app_home, *, storage_provider=None, plugin_ids=None):
    """One selected snapshot for lifecycle and activation facts."""
    try:
        with (
            plugin_configuration_storage_scope(app_home, storage_provider) as provider,
            provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            try:
                lifecycle, statuses = configuration_facts_for_session(
                    session, plugin_ids=plugin_ids
                )
            except (ValueError, KeyError, TypeError) as exc:
                # An exact selected-owner read must not expand into an unrelated
                # catalog acquisition when its own canonical facts are invalid.
                lifecycle = session.lifecycle.list_records() if plugin_ids is None else ()
                return (lifecycle, None), ({}, activation_error_detail(exc))
        return (lifecycle, None), (statuses, None)
    except (
        PluginConfigurationStorageError,
        ConversationStorageError,
        ValueError,
        KeyError,
        TypeError,
    ):
        return ((), "plugin configuration storage unavailable"), (
            {},
            "plugin configuration storage unavailable",
        )


def lifecycle_records_for_home(app_home: Path, *, storage_provider=None):
    return configuration_facts_for_home(app_home, storage_provider=storage_provider)[0]


def activation_statuses_for_home(app_home: Path, *, storage_provider=None):
    return configuration_facts_for_home(app_home, storage_provider=storage_provider)[1]


def activation_error_detail(exc: Exception) -> str:
    if isinstance(exc, KeyError):
        return f"registry invalid: missing activation event payload field: {exc.args[0]}"
    detail = str(exc) or exc.__class__.__name__
    return f"registry invalid: {detail}"


def plugin_list_entry(
    *,
    plugin_id: str,
    source_record: SourcePluginRecord | None,
    lifecycle_record: PluginLifecycleRecord | None,
    lifecycle_unavailable: bool,
    activation_statuses: Mapping[str, PluginActivationStatus],
    runtime_loaded_plugin_ids: frozenset[str],
) -> PluginListEntry:
    if lifecycle_unavailable:
        installed = None
        enabled = None
    elif lifecycle_record is None:
        installed = False
        enabled = False
    else:
        installed = True
        enabled = lifecycle_record.state is PluginLifecycleState.ENABLED

    activated = (
        lifecycle_record is not None
        and source_record is not None
        and plugin_is_currently_activated(
            lifecycle_record=lifecycle_record,
            manifest_path=source_record.manifest_path,
            manifest=source_record.manifest,
            statuses=activation_statuses,
        )
    )
    activation_failure_code = current_activation_failure_code(
        lifecycle_record=lifecycle_record,
        source_record=source_record,
        activation_statuses=activation_statuses,
    )

    catalog = (
        None
        if source_record is None
        else read_plugin_catalog(source_record.manifest_path, plugin_id)
    )
    source_manifest_digest = (
        None if source_record is None else manifest_contract_digest(source_record.manifest)
    )
    return PluginListEntry(
        summary=None if catalog is None else catalog.summary,
        description=None if catalog is None else catalog.description,
        # The declaration only; inventory never opens, inspects or hashes the image.
        preview=(
            None
            if source_record is None or catalog is None or catalog.preview is None
            else plugin_preview_descriptor(
                plugin_id=plugin_id,
                manifest_path=source_record.manifest_path,
                source_manifest_digest=source_manifest_digest,
                preview=catalog.preview,
            )
        ),
        plugin_id=plugin_id,
        name=plugin_name(source_record, lifecycle_record),
        version=plugin_version(source_record, lifecycle_record),
        source_discovered=source_record is not None,
        manifest_path=None if source_record is None else source_record.manifest_path,
        source_version=None if source_record is None else source_record.manifest.version,
        source_manifest_digest=source_manifest_digest,
        installed=installed,
        lifecycle_version=None if lifecycle_record is None else lifecycle_record.version,
        lifecycle_state=None if lifecycle_record is None else lifecycle_record.state.value,
        enabled=enabled,
        activated=activated,
        installed_release_activated=installed_release_activation_succeeded(
            lifecycle_record=lifecycle_record,
            activation_statuses=activation_statuses,
        ),
        activation_failure_code=activation_failure_code,
        runtime_loaded=plugin_id in runtime_loaded_plugin_ids,
        source_only=(
            source_record is not None
            and not activated
            and plugin_id not in runtime_loaded_plugin_ids
            and is_source_only_contract_manifest(source_record.manifest)
        ),
    )


def installed_release_activation_succeeded(
    *,
    lifecycle_record: PluginLifecycleRecord | None,
    activation_statuses: Mapping[str, PluginActivationStatus],
) -> bool:
    """Project prior admission for update planning, never current runtime authority.

    A newer source manifest cannot erase the installed release's phase history.
    Compare exact saved identities without resolving paths against changed files.
    """
    if lifecycle_record is None or lifecycle_record.state is not PluginLifecycleState.ENABLED:
        return False
    status = activation_statuses.get(lifecycle_record.plugin_id)
    return (
        status is not None
        and status.activated
        and status.plugin_id == lifecycle_record.plugin_id
        and status.version == lifecycle_record.version
        and status.manifest_path == lifecycle_record.manifest_path
    )


def current_activation_failure_code(
    *,
    lifecycle_record: PluginLifecycleRecord | None,
    source_record: SourcePluginRecord | None,
    activation_statuses: Mapping[str, PluginActivationStatus],
) -> str | None:
    if lifecycle_record is None or source_record is None:
        return None
    status = activation_statuses.get(lifecycle_record.plugin_id)
    if status is None or status.activated:
        return None
    if (
        status.version != lifecycle_record.version
        or status.manifest_path != source_record.manifest_path
        or status.manifest_digest != manifest_contract_digest(source_record.manifest)
    ):
        return None
    return status.failure_code


def plugin_preflight_entry(
    record: PluginActivationPreflightRecord,
    *,
    lifecycle_record: PluginLifecycleRecord,
) -> PluginPreflightEntry:
    return PluginPreflightEntry(
        plugin_id=record.plugin_id,
        name=lifecycle_record.name,
        lifecycle_state=record.lifecycle_state.value,
        lifecycle_version=record.lifecycle_version,
        preflight_state=plugin_preflight_state(record),
        manifest_version=record.manifest_version,
        manifest_path=record.manifest_path,
        blockers=tuple(
            PluginPreflightBlockerResult(code=blocker.code, detail=blocker.detail)
            for blocker in record.blockers
        ),
    )


def plugin_preflight_state(record: PluginActivationPreflightRecord) -> str:
    if record.eligible:
        return "eligible"
    if record.skipped:
        return "skipped"
    return "blocked"


def plugin_name(
    source_record: SourcePluginRecord | None,
    lifecycle_record: PluginLifecycleRecord | None,
) -> str:
    if source_record is not None:
        return source_record.manifest.name
    if lifecycle_record is not None:
        return lifecycle_record.name
    return "unknown"


def plugin_version(
    source_record: SourcePluginRecord | None,
    lifecycle_record: PluginLifecycleRecord | None,
) -> str:
    if source_record is not None:
        return source_record.manifest.version
    if lifecycle_record is not None:
        return lifecycle_record.version
    return "unknown"


def source_error_results(
    errors: Iterable[SourceManifestError],
) -> tuple[PluginSourceErrorResult, ...]:
    return tuple(
        PluginSourceErrorResult(
            manifest_path=error.manifest_path,
            message=error.message,
        )
        for error in errors
    )


def source_conflict_results(
    conflicts: Iterable[SourceManifestConflict],
) -> tuple[PluginSourceConflictResult, ...]:
    return tuple(
        PluginSourceConflictResult(
            canonical_id=conflict.canonical_id,
            manifest_paths=conflict.manifest_paths,
        )
        for conflict in conflicts
    )
