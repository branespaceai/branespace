from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
)
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTION_INSPECTION_REJECTED,
    inspect_model_provider_option,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.domain_record_authorities import (
    domain_record_authority_declaration_digest,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_REPLACE_COMMAND_NAME,
    PluginSettingsSchemaArtifact,
    PluginSettingsSnapshot,
    PluginSettingsValidationError,
    ValidatedPluginSettingsDocument,
    validate_plugin_settings_document,
    validate_plugin_settings_plugin_id,
    validate_plugin_settings_revision,
)
from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginManifest,
)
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
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import (
    PluginConfigurationProvider,
    PluginConfigurationStorageError,
)
from branespace.kernel.ports.extensions.plugin_settings import (
    PluginSettingsSchemaActivationResolver,
)
from branespace.kernel.ports.substrate.events import EventReadError
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.extensions.plugin_settings import (
    PluginSettingsPersistenceError,
    PluginSettingsSchemaDriftError,
    PluginSettingsService,
)
from branespace.kernel.services.extensions.plugin_settings import (
    PluginSettingsRevisionConflictError as KernelPluginSettingsRevisionConflictError,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.extensions.plugins.activation import (
    activation_statuses_from_events,
    manifest_contract_digest,
)

from .domain_record_authority_transition import (
    DomainRecordAuthoritySettingsTransitionAdmission,
    DomainRecordAuthoritySettingsTransitionValidationError,
    require_domain_record_authority_settings_transition_admitted,
)
from .dtos import PluginSettingsSnapshotResult
from .queries import plugin_settings_snapshot_result
from .release_review import settings_release_matches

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


class PluginSettingsReleaseReviewError(PluginSettingsUnavailableError):
    """The saved settings cannot be renewed for the reviewed release."""


class PluginSettingsContractResolutionError(RuntimeError):
    """Raised when an exact activated settings schema cannot be trusted."""


@dataclass(frozen=True, slots=True, repr=False)
class PreparedPluginSettingsReplacement:
    """Validated, effect-free inputs for one exact settings CAS."""

    app_home: Path
    plugin_source_roots: tuple[Path, ...]
    plugin_id: str
    expected_revision: str | None
    schema_artifact: PluginSettingsSchemaArtifact
    document: ValidatedPluginSettingsDocument
    storage_provider: PluginConfigurationProvider
    schema_current_resolver: PluginSettingsSchemaActivationResolver


def resolve_activated_plugin_settings_schema(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    plugin_id: str,
    storage_provider: PluginConfigurationProvider,
) -> PluginSettingsSchemaArtifact:
    """Seal one exact current activation's inert settings schema artifact."""

    try:
        normalized_plugin_id = validate_plugin_settings_plugin_id(plugin_id)
    except PluginSettingsValidationError as exc:
        raise PluginSettingsContractResolutionError(
            PLUGIN_SETTINGS_CONTRACT_UNAVAILABLE_REASON
        ) from exc
    try:
        with (
            storage_provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            artifact = session.settings_schema_reader(
                _settings_schema_activation_resolver(
                    plugin_source_roots=tuple(plugin_source_roots),
                    plugin_id=normalized_plugin_id,
                )
            )()
    except PluginConfigurationStorageError, ConversationStorageError, TransactionError, ValueError:
        raise PluginSettingsContractResolutionError(
            PLUGIN_SETTINGS_CONTRACT_UNAVAILABLE_REASON
        ) from None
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
    _source_discovery=None,
) -> PluginSettingsSchemaArtifact | None:
    """Resolve source schema identity against one coherent durable snapshot."""

    try:
        normalized_plugin_id = validate_plugin_settings_plugin_id(plugin_id)
        discovery = (
            discover_source_plugins(plugin_source_roots)
            if _source_discovery is None
            else _source_discovery
        )
        activation_candidates = discover_activation_manifest_candidates(discovery)
        activation_statuses = activation_statuses_from_events(activation_events)
        activated = currently_activated_plugin_manifests(
            lifecycle_records=lifecycle_records,
            activation_candidates=activation_candidates,
            activation_statuses=activation_statuses,
        )
        return project_plugin_settings_schema(activated, normalized_plugin_id)
    except (
        EventValidationError,
        PluginSettingsValidationError,
        KeyError,
        OSError,
        TypeError,
        ValueError,
    ):
        return None


def project_plugin_settings_schema(
    activated: Iterable[ActivatedPluginManifest],
    plugin_id: str,
) -> PluginSettingsSchemaArtifact | None:
    """Project the exact schema from supplied activated manifests; no storage or discovery."""
    matches = tuple(
        item
        for item in activated
        if item.plugin_id == plugin_id and bool(item.manifest.settings_schema)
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


def replace_plugin_settings(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    plugin_id: str,
    settings: Mapping[str, Any],
    expected_revision: str | None,
    expected_manifest_digest: str | None = None,
    command_origin: str | None,
    actor_id: str | None = None,
    runtime_snapshot: PluginRuntimeLoadingResult | None = None,
    domain_record_authority_transition_admission: (
        DomainRecordAuthoritySettingsTransitionAdmission | None
    ) = None,
    storage_provider: PluginConfigurationProvider,
) -> PluginSettingsSnapshotResult:
    """Replace one complete plugin-owned settings document under revision CAS."""

    prepared = prepare_plugin_settings_replacement(
        home=home,
        storage_provider=storage_provider,
        plugin_source_roots=plugin_source_roots,
        plugin_id=plugin_id,
        settings=settings,
        expected_revision=expected_revision,
        expected_manifest_digest=expected_manifest_digest,
        command_origin=command_origin,
        actor_id=actor_id,
        runtime_snapshot=runtime_snapshot,
        domain_record_authority_transition_admission=(domain_record_authority_transition_admission),
    )

    try:
        with prepared.storage_provider.session() as session:
            current_schema_artifact = session.settings_schema_reader(
                prepared.schema_current_resolver
            )
            service = PluginSettingsService(
                settings=session.settings,
                events=session.events,
                transactions=session,
            )
            snapshot = service.replace(
                schema_artifact=prepared.schema_artifact,
                document=prepared.document,
                expected_revision=prepared.expected_revision,
                actor_id=actor_id,
                current_schema_artifact=current_schema_artifact,
            )
    except KernelPluginSettingsRevisionConflictError as exc:
        raise PluginSettingsRevisionConflictError("plugin settings revision conflict.") from exc
    except TransactionOutcomeUnknownError:
        raise
    except (
        EventValidationError,
        PluginSettingsPersistenceError,
        PluginSettingsSchemaDriftError,
        ConversationStorageError,
        PluginConfigurationStorageError,
        PluginSettingsValidationError,
        TransactionError,
        ValueError,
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


def prepare_plugin_settings_replacement(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    plugin_id: str,
    settings: Mapping[str, Any],
    expected_revision: str | None,
    expected_manifest_digest: str | None = None,
    command_origin: str | None,
    actor_id: str | None = None,
    runtime_snapshot: PluginRuntimeLoadingResult | None = None,
    domain_record_authority_transition_admission: (
        DomainRecordAuthoritySettingsTransitionAdmission | None
    ) = None,
    storage_provider: PluginConfigurationProvider,
) -> PreparedPluginSettingsReplacement:
    """Validate one settings replacement without performing its durable write."""

    _require_command_allowed(command_origin=command_origin, actor_id=actor_id)
    app_home = resolve_home(home)
    try:
        normalized_plugin_id = validate_plugin_settings_plugin_id(plugin_id)
        normalized_expected_revision = validate_plugin_settings_revision(expected_revision)
    except PluginSettingsValidationError as exc:
        raise PluginSettingsCommandValidationError(str(exc)) from exc

    # This storage-only precheck deliberately precedes schema/runtime discovery and
    # provider metadata. The service repeats the CAS inside its write transaction.
    current_snapshot = _require_expected_revision_current(
        storage_provider=storage_provider,
        plugin_id=normalized_plugin_id,
        expected_revision=normalized_expected_revision,
    )

    source_roots = tuple(plugin_source_roots)
    try:
        schema_artifact = resolve_activated_plugin_settings_schema(
            home=app_home,
            storage_provider=storage_provider,
            plugin_source_roots=source_roots,
            plugin_id=normalized_plugin_id,
        )
    except PluginSettingsContractResolutionError as exc:
        raise PluginSettingsUnavailableError(PLUGIN_SETTINGS_COMMAND_UNAVAILABLE_REASON) from exc
    if (
        expected_manifest_digest is not None
        and schema_artifact.manifest_digest != expected_manifest_digest
    ):
        raise PluginSettingsRevisionConflictError("The reviewed plugin release changed.")
    try:
        document = validate_plugin_settings_document(settings, schema_artifact.schema)
    except PluginSettingsValidationError as exc:
        raise PluginSettingsCommandValidationError(str(exc)) from exc

    manifest = _exact_source_manifest_for_settings_artifact(
        plugin_source_roots=source_roots,
        schema_artifact=schema_artifact,
    )
    if (manifest.domain_record_authority is not None or document.model_selectors) and not callable(
        getattr(storage_provider, "runtime_session", None)
    ):
        raise PluginSettingsUnavailableError(
            "Settings requiring runtime authority are unavailable through the configuration-only storage profile."
        )
    declaration = manifest.domain_record_authority
    if declaration is not None:
        if current_snapshot is not None and (
            current_snapshot.plugin_version != schema_artifact.plugin_version
            or current_snapshot.manifest_digest != schema_artifact.manifest_digest
        ):
            try:
                compatible = settings_release_matches(
                    manifest,
                    current_snapshot,
                    document,
                    reviewed_digest=expected_manifest_digest,
                    home=app_home,
                    storage_provider=storage_provider,
                )
            except (
                ConversationStorageError,
                EventReadError,
                PluginConfigurationStorageError,
                TransactionError,
            ) as exc:
                raise PluginSettingsUnavailableError(
                    PLUGIN_SETTINGS_COMMAND_UNAVAILABLE_REASON
                ) from exc
            if not compatible:
                raise PluginSettingsReleaseReviewError(
                    "The saved settings could not be verified against this release."
                )
        authority_digest = domain_record_authority_declaration_digest(
            manifest.id,
            declaration,
            manifest.domain_record_types,
        )
        try:
            require_domain_record_authority_settings_transition_admitted(
                plugin_id=manifest.id,
                plugin_version=manifest.version,
                manifest_digest=schema_artifact.manifest_digest,
                authority_declaration_digest=authority_digest,
                declaration=declaration,
                current_settings=(None if current_snapshot is None else current_snapshot.settings),
                proposed_settings=document.settings,
                expected_revision=normalized_expected_revision,
                admission=domain_record_authority_transition_admission,
            )
        except DomainRecordAuthoritySettingsTransitionValidationError as exc:
            raise PluginSettingsCommandValidationError(str(exc)) from exc

    _validate_model_selectors(
        app_home=app_home,
        plugin_source_roots=source_roots,
        runtime_snapshot=runtime_snapshot,
        document=document,
        storage_provider=storage_provider,
    )
    return PreparedPluginSettingsReplacement(
        app_home=app_home,
        storage_provider=storage_provider,
        plugin_source_roots=source_roots,
        plugin_id=normalized_plugin_id,
        expected_revision=normalized_expected_revision,
        schema_artifact=schema_artifact,
        document=document,
        schema_current_resolver=_settings_schema_activation_resolver(
            plugin_source_roots=source_roots,
            plugin_id=normalized_plugin_id,
        ),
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
    storage_provider: PluginConfigurationProvider,
    plugin_id: str,
    expected_revision: str | None,
) -> PluginSettingsSnapshot | None:
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            current = session.settings.get(plugin_id=plugin_id)
    except (
        PluginConfigurationStorageError,
        ConversationStorageError,
        TransactionError,
        ValueError,
    ) as exc:
        raise PluginSettingsUnavailableError(PLUGIN_SETTINGS_COMMAND_UNAVAILABLE_REASON) from exc
    current_revision = None if current is None else current.revision
    if current_revision != expected_revision:
        raise PluginSettingsRevisionConflictError("plugin settings revision conflict.")
    return current


def _exact_source_manifest_for_settings_artifact(
    *,
    plugin_source_roots: tuple[Path, ...],
    schema_artifact: PluginSettingsSchemaArtifact,
) -> PluginManifest:
    try:
        discovery = discover_source_plugins(plugin_source_roots)
        matches = tuple(
            record.manifest
            for record in discovery.records
            if record.manifest.id == schema_artifact.plugin_id
            and record.manifest.version == schema_artifact.plugin_version
            and manifest_contract_digest(record.manifest) == schema_artifact.manifest_digest
            and record.manifest.settings_schema == schema_artifact.schema
        )
    except (OSError, TypeError, ValueError) as exc:
        raise PluginSettingsUnavailableError(PLUGIN_SETTINGS_COMMAND_UNAVAILABLE_REASON) from exc
    if len(matches) != 1:
        raise PluginSettingsUnavailableError(PLUGIN_SETTINGS_COMMAND_UNAVAILABLE_REASON)
    return matches[0]


def _validate_model_selectors(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult | None,
    document: ValidatedPluginSettingsDocument,
    storage_provider: PluginConfigurationProvider,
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
                storage_provider=storage_provider,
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
                storage_provider=storage_provider,
            )
        except Exception as exc:
            raise PluginSettingsUnavailableError(
                PLUGIN_SETTINGS_COMMAND_UNAVAILABLE_REASON
            ) from exc
        if inspection.state == MODEL_PROVIDER_OPTION_INSPECTION_REJECTED:
            rejected = True
    if rejected:
        raise PluginSettingsCommandValidationError(PLUGIN_SETTINGS_MODEL_TARGET_REJECTED_REASON)
