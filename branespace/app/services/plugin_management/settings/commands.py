from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import closing
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugin_sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTION_INSPECTION_REJECTED,
    inspect_model_provider_option,
)
from branespace.app.services.plugin_runtime import (
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.plugin_settings.schema_current import (
    SQLitePluginSettingsSchemaCurrentReader,
    read_current_plugin_settings_schema,
)
from branespace.data_layer.sqlite.plugin_settings.store import (
    PluginSettingsReadError,
    PluginSettingsStorageError,
    SQLitePluginSettingsStore,
    read_plugin_settings,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import (
    SQLiteUnitOfWork,
    TransactionError,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_REPLACE_COMMAND_NAME,
    PluginSettingsSchemaArtifact,
    PluginSettingsValidationError,
    ValidatedPluginSettingsDocument,
    validate_plugin_settings_document,
    validate_plugin_settings_plugin_id,
    validate_plugin_settings_revision,
)
from branespace.kernel.domain.extensions.plugins import PluginLifecycleRecord
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.substrate.events import (
    Event,
    EventValidationError,
)
from branespace.kernel.ports.plugin_settings import PluginSettingsSchemaActivationResolver
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.plugin_settings import (
    PluginSettingsPersistenceError,
    PluginSettingsSchemaDriftError,
    PluginSettingsService,
)
from branespace.kernel.services.plugin_settings import (
    PluginSettingsRevisionConflictError as KernelPluginSettingsRevisionConflictError,
)
from branespace.kernel.services.plugins.activated_contracts import (
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.plugins.activation import activation_statuses_from_events

from .dtos import PluginSettingsSnapshotResult
from .queries import plugin_settings_snapshot_result

PLUGIN_SETTINGS_REPLACE_COMMAND = PLUGIN_SETTINGS_REPLACE_COMMAND_NAME
PLUGIN_SETTINGS_COMMAND_ALLOWED_ORIGINS = (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
PLUGIN_SETTINGS_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=PLUGIN_SETTINGS_REPLACE_COMMAND,
            allowed_origins=PLUGIN_SETTINGS_COMMAND_ALLOWED_ORIGINS,
        ),
    )
)
PLUGIN_SETTINGS_COMMAND_UNAVAILABLE_REASON = "plugin settings service is unavailable."
PLUGIN_SETTINGS_CONTRACT_UNAVAILABLE_REASON = "plugin settings contract unavailable."
PLUGIN_SETTINGS_MODEL_TARGET_REJECTED_REASON = (
    "plugin settings model target was rejected by trusted provider options."
)


class PluginSettingsCommandError(RuntimeError):
    """Base failure for the typed operational settings replacement command."""


class PluginSettingsCommandValidationError(PluginSettingsCommandError):
    """Raised when command input or the complete document is invalid."""


class PluginSettingsRevisionConflictError(PluginSettingsCommandError):
    """Raised when the expected opaque settings revision is no longer current."""


class PluginSettingsUnavailableError(PluginSettingsCommandError):
    """Raised when required trusted settings authority cannot be established."""


class PluginSettingsContractResolutionError(RuntimeError):
    """Raised when an exact activated settings schema cannot be trusted."""


def resolve_activated_plugin_settings_schema(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    plugin_id: str,
) -> PluginSettingsSchemaArtifact:
    """Seal one exact current activation's inert settings schema artifact."""

    try:
        normalized_plugin_id = validate_plugin_settings_plugin_id(plugin_id)
    except PluginSettingsValidationError as exc:
        raise PluginSettingsContractResolutionError(
            PLUGIN_SETTINGS_CONTRACT_UNAVAILABLE_REASON
        ) from exc
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise PluginSettingsContractResolutionError(PLUGIN_SETTINGS_CONTRACT_UNAVAILABLE_REASON)

    artifact = read_current_plugin_settings_schema(
        db_path,
        resolver=_settings_schema_activation_resolver(
            plugin_source_roots=tuple(plugin_source_roots),
            plugin_id=normalized_plugin_id,
        ),
    )
    if artifact is None:
        raise PluginSettingsContractResolutionError(PLUGIN_SETTINGS_CONTRACT_UNAVAILABLE_REASON)
    return artifact


def _settings_schema_activation_resolver(
    *,
    plugin_source_roots: tuple[Path, ...],
    plugin_id: str,
) -> PluginSettingsSchemaActivationResolver:
    def resolve(
        *,
        lifecycle_records: tuple[PluginLifecycleRecord, ...],
        activation_events: tuple[Event, ...],
    ) -> PluginSettingsSchemaArtifact | None:
        return _resolve_activated_plugin_settings_schema_from_facts(
            plugin_source_roots=plugin_source_roots,
            plugin_id=plugin_id,
            lifecycle_records=lifecycle_records,
            activation_events=activation_events,
        )

    return resolve


def _resolve_activated_plugin_settings_schema_from_facts(
    *,
    plugin_source_roots: tuple[Path, ...],
    plugin_id: str,
    lifecycle_records: tuple[PluginLifecycleRecord, ...],
    activation_events: tuple[Event, ...],
) -> PluginSettingsSchemaArtifact | None:
    """Resolve source schema identity against one coherent durable snapshot."""

    try:
        normalized_plugin_id = validate_plugin_settings_plugin_id(plugin_id)
        discovery = discover_source_plugins(plugin_source_roots)
        activation_candidates = discover_activation_manifest_candidates(discovery)
        activation_statuses = activation_statuses_from_events(activation_events)
        matches = tuple(
            activated
            for activated in currently_activated_plugin_manifests(
                lifecycle_records=lifecycle_records,
                activation_candidates=activation_candidates,
                activation_statuses=activation_statuses,
            )
            if activated.plugin_id == normalized_plugin_id
            and bool(activated.manifest.settings_schema)
        )
        if len(matches) != 1:
            return None
        match = matches[0]
        return PluginSettingsSchemaArtifact(
            plugin_id=match.plugin_id,
            plugin_version=match.version,
            manifest_digest=match.manifest_digest,
            schema=match.manifest.settings_schema,
        )
    except (
        EventValidationError,
        PluginSettingsValidationError,
        KeyError,
        OSError,
        TypeError,
        ValueError,
    ):
        return None


def replace_plugin_settings(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    plugin_id: str,
    settings: Mapping[str, Any],
    expected_revision: str | None,
    command_origin: str | None,
    actor_id: str | None = None,
    runtime_snapshot: PluginRuntimeLoadingResult | None = None,
) -> PluginSettingsSnapshotResult:
    """Replace one complete plugin-owned settings document under revision CAS."""

    _require_command_allowed(command_origin=command_origin, actor_id=actor_id)
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise PluginSettingsUnavailableError(
            "Branespace home is not initialized; run `branespace init` first."
        )
    try:
        normalized_plugin_id = validate_plugin_settings_plugin_id(plugin_id)
        normalized_expected_revision = validate_plugin_settings_revision(expected_revision)
    except PluginSettingsValidationError as exc:
        raise PluginSettingsCommandValidationError(str(exc)) from exc

    # This storage-only precheck deliberately precedes schema/runtime discovery and
    # provider metadata.  The service repeats the CAS inside BEGIN IMMEDIATE.
    _require_expected_revision_current(
        db_path=db_path,
        plugin_id=normalized_plugin_id,
        expected_revision=normalized_expected_revision,
    )

    source_roots = tuple(plugin_source_roots)
    try:
        schema_artifact = resolve_activated_plugin_settings_schema(
            home=app_home,
            plugin_source_roots=source_roots,
            plugin_id=normalized_plugin_id,
        )
    except PluginSettingsContractResolutionError as exc:
        raise PluginSettingsUnavailableError(PLUGIN_SETTINGS_COMMAND_UNAVAILABLE_REASON) from exc
    try:
        document = validate_plugin_settings_document(settings, schema_artifact.schema)
    except PluginSettingsValidationError as exc:
        raise PluginSettingsCommandValidationError(str(exc)) from exc

    _validate_model_selectors(
        app_home=app_home,
        plugin_source_roots=source_roots,
        runtime_snapshot=runtime_snapshot,
        document=document,
    )

    try:
        with closing(connect_existing_database(db_path)) as connection:
            current_schema_artifact = SQLitePluginSettingsSchemaCurrentReader(
                connection=connection,
                resolver=_settings_schema_activation_resolver(
                    plugin_source_roots=source_roots,
                    plugin_id=normalized_plugin_id,
                ),
            )
            service = PluginSettingsService(
                settings=SQLitePluginSettingsStore(connection),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )
            snapshot = service.replace(
                schema_artifact=schema_artifact,
                document=document,
                expected_revision=normalized_expected_revision,
                actor_id=actor_id,
                current_schema_artifact=current_schema_artifact,
            )
    except KernelPluginSettingsRevisionConflictError as exc:
        raise PluginSettingsRevisionConflictError("plugin settings revision conflict.") from exc
    except (
        EventValidationError,
        PluginSettingsPersistenceError,
        PluginSettingsSchemaDriftError,
        PluginSettingsStorageError,
        PluginSettingsValidationError,
        TransactionError,
        *DATABASE_OPERATION_ERRORS,
    ) as exc:
        raise PluginSettingsUnavailableError(PLUGIN_SETTINGS_COMMAND_UNAVAILABLE_REASON) from exc

    result = plugin_settings_snapshot_result(snapshot)
    return PluginSettingsSnapshotResult(
        plugin_id=result.plugin_id,
        plugin_version=result.plugin_version,
        manifest_digest=result.manifest_digest,
        revision=result.revision,
        settings=result.settings,
        created_at=result.created_at,
        updated_at=result.updated_at,
    )


def _require_command_allowed(
    *,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    try:
        PLUGIN_SETTINGS_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=PLUGIN_SETTINGS_REPLACE_COMMAND,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise PluginSettingsCommandValidationError(str(exc)) from exc


def _require_expected_revision_current(
    *,
    db_path: Path,
    plugin_id: str,
    expected_revision: str | None,
) -> None:
    try:
        current = read_plugin_settings(db_path, plugin_id=plugin_id)
    except (PluginSettingsReadError, PluginSettingsStorageError, ValueError) as exc:
        raise PluginSettingsUnavailableError(PLUGIN_SETTINGS_COMMAND_UNAVAILABLE_REASON) from exc
    current_revision = None if current is None else current.revision
    if current_revision != expected_revision:
        raise PluginSettingsRevisionConflictError("plugin settings revision conflict.")


def _validate_model_selectors(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult | None,
    document: ValidatedPluginSettingsDocument,
) -> None:
    selectors = tuple(sorted(document.model_selectors, key=lambda selector: selector.field_path))
    if not selectors:
        return
    snapshot = runtime_snapshot
    if snapshot is None:
        try:
            snapshot = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
            )
        except Exception as exc:
            raise PluginSettingsUnavailableError(
                PLUGIN_SETTINGS_COMMAND_UNAVAILABLE_REASON
            ) from exc
    if snapshot is None:
        raise PluginSettingsUnavailableError(PLUGIN_SETTINGS_COMMAND_UNAVAILABLE_REASON)

    rejected = False
    for selector in selectors:
        try:
            inspection = inspect_model_provider_option(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                runtime_snapshot=snapshot,
                provider_id=selector.provider_id,
                model_id=selector.model_id,
                capability_name=selector.capability_name,
            )
        except Exception as exc:
            raise PluginSettingsUnavailableError(
                PLUGIN_SETTINGS_COMMAND_UNAVAILABLE_REASON
            ) from exc
        if inspection.state == MODEL_PROVIDER_OPTION_INSPECTION_REJECTED:
            rejected = True
    if rejected:
        raise PluginSettingsCommandValidationError(PLUGIN_SETTINGS_MODEL_TARGET_REJECTED_REASON)
