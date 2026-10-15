"""One-time router configuration at trusted setup, never at read or dispatch."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from logging import getLogger
from typing import Literal

from branespace.app.services.extensions.management.settings.commands import (
    PluginSettingsCommandError,
    prepare_plugin_settings_replacement,
)
from branespace.app.services.extensions.management.settings.commands import (
    PluginSettingsRevisionConflictError as PreparedSettingsConflict,
)
from branespace.app.services.extensions.runtime.loading.queries import (
    _ExactProviderRuntimeRouteUnavailable,
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScopeUnavailable,
)
from branespace.app.services.governance.permissions.storage import (
    runtime_authority_snapshot,
    runtime_authority_transaction,
)
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTION_INSPECTION_AVAILABLE,
    inspect_model_provider_option,
)
from branespace.kernel.domain.agents.routing.contract import (
    PROFILE_ROUTING_CAPABILITY_NAME,
    PROFILE_ROUTING_CONTRACT_DIGEST,
    PROFILE_ROUTING_CONTRACT_ID,
    PROFILE_ROUTING_CONTRACT_STEWARD_PLUGIN_ID,
    PROFILE_ROUTING_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.extensions.plugin_settings import (
    PluginSettingsPersistenceError,
    PluginSettingsRevisionConflictError,
    PluginSettingsSchemaDriftError,
    PluginSettingsService,
)

from .inspection import _classifier, _classifier_selector_count, _manifest, _runtime


@dataclass(frozen=True, slots=True)
class RouterClassifierSetupResult:
    plugin_id: str
    state: Literal[
        "configured", "preserved", "not_applicable", "needs_configuration", "outcome_unknown"
    ]


_SETUP_ERRORS = (
    CoreStorageUnavailable,
    PluginSettingsCommandError,
    PluginSettingsPersistenceError,
    PluginSettingsRevisionConflictError,
    PluginSettingsSchemaDriftError,
    PluginRuntimeOperationScopeUnavailable,
    _ExactProviderRuntimeRouteUnavailable,
    ScopedPermissionGrantReadError,
    TransactionError,
    ValueError,
)
_ABSENT = object()
_LOGGER = getLogger(__name__)


def initialize_router_classifiers(
    *,
    home,
    plugin_source_roots,
    mounted_runtime,
    storage_provider,
    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    actor_id=None,
) -> tuple[RouterClassifierSetupResult, ...]:
    """Finish initial settings for ready routing plugins without invoking models.

    The caller is explicit setup or startup reconciliation. A blocked optional
    router does not prevent unrelated plugins or the rest of Core from starting.
    Every later attempt first observes authoritative settings; no retry occurs
    inside this command, including after an uncertain acknowledgement.
    """
    if mounted_runtime is None:
        raise ValueError("Initial router setup requires a mounted runtime.")
    roots = tuple(plugin_source_roots)
    runtime = _runtime(home, roots, mounted_runtime, storage_provider=storage_provider)
    results = []
    seen = set()
    for provider in sorted(
        runtime.active_capabilities.descriptors_for(PROFILE_ROUTING_CAPABILITY_NAME),
        key=lambda item: item.provider_id,
    ):
        plugin_id = provider.provider_plugin_id
        if plugin_id in seen:
            continue
        seen.add(plugin_id)
        try:
            state = _initialize(
                home=home,
                roots=roots,
                runtime=runtime,
                mounted=mounted_runtime,
                storage=storage_provider,
                provider=provider,
                command_origin=command_origin,
                actor_id=actor_id,
            )
        except TransactionOutcomeUnknownError:
            # Observe durable state, but never call it our acknowledged write or
            # turn an absent/unreadable snapshot into an automatic retry.
            state = _observe_existing(storage_provider, plugin_id, "outcome_unknown")
        except PreparedSettingsConflict, PluginSettingsRevisionConflictError:
            state = _observe_existing(storage_provider, plugin_id, "needs_configuration")
        except _SETUP_ERRORS:
            state = "needs_configuration"
        if state == "outcome_unknown":
            _LOGGER.warning(
                "Initial router settings outcome is unknown for %s; inspect settings before retrying.",
                plugin_id,
            )
        results.append(RouterClassifierSetupResult(plugin_id, state))
    return tuple(results)


def _observe_existing(storage, plugin_id, absent_state):
    try:
        with storage.session(readonly=True) as session, session.read_snapshot():
            current = session.settings.get(plugin_id=plugin_id)
        return "preserved" if current is not None else absent_state
    except _SETUP_ERRORS:
        return absent_state


def _initialize(*, home, roots, runtime, mounted, storage, provider, command_origin, actor_id):
    with runtime_authority_snapshot(
        home=home,
        runtime_loading_result=runtime,
        storage_provider=storage,
    ) as session:
        if session.settings.get(plugin_id=provider.provider_plugin_id) is not None:
            return "preserved"
    route = _seal_exact_provider_runtime_route(
        runtime_snapshot=runtime,
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=PROFILE_ROUTING_CAPABILITY_NAME,
        risk_class=PROFILE_ROUTING_REQUIRED_RISK_CLASS,
        contract_steward_plugin_id=PROFILE_ROUTING_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=PROFILE_ROUTING_CONTRACT_ID,
        contract_digest=PROFILE_ROUTING_CONTRACT_DIGEST,
        require_context=True,
    )
    manifest = _manifest(runtime, route._activation)
    schema = manifest.settings_schema
    paths = _required_classifiers(schema)
    if len(paths) != 1 or _classifier_selector_count(schema) != 1:
        return "not_applicable"
    path = paths[0]
    settings = _declared_defaults(schema)
    if settings is _ABSENT:
        settings = {}
    default = None
    preset = None
    if _get_path(settings, path) is _ABSENT:
        with runtime_authority_snapshot(
            home=home,
            runtime_loading_result=runtime,
            storage_provider=storage,
        ) as session:
            default, preset = _inference_default(session)
        if preset is None:
            return "needs_configuration"
        _set_path(
            settings,
            path,
            {
                "provider_id": preset.document.model_provider_id,
                "model_id": preset.document.model_id,
            },
        )
    prepared = prepare_plugin_settings_replacement(
        home=home,
        plugin_source_roots=roots,
        storage_provider=storage,
        plugin_id=manifest.id,
        settings=settings,
        expected_revision=None,
        command_origin=command_origin,
        actor_id=actor_id,
        runtime_snapshot=runtime,
    )
    if prepared.schema_artifact.manifest_digest != route._activation.manifest_digest:
        raise ValueError("Router activation changed during setup.")
    (selector,) = (
        item for item in prepared.document.model_selectors if item.capability_name == "model.infer"
    )
    classifier = _classifier(runtime, selector)
    if (
        preset is not None
        and classifier.provider_plugin_id != preset.document.model_provider_plugin_id
    ):
        return "needs_configuration"
    option = inspect_model_provider_option(
        home=home,
        plugin_source_roots=roots,
        runtime_snapshot=runtime,
        provider_id=selector.provider_id,
        model_id=selector.model_id,
        capability_name="model.infer",
        storage_provider=storage,
    )
    if option.state != MODEL_PROVIDER_OPTION_INSPECTION_AVAILABLE:
        return "needs_configuration"

    def commit():
        if mounted.loading_result_for_host(app_home=home, source_roots=roots) is not runtime:
            raise ValueError("Router runtime changed during setup.")
        with runtime_authority_transaction(
            home=home,
            runtime_loading_result=runtime,
            storage_provider=storage,
        ) as (session, scope):
            # No provider callback under the writer. The exact mounted contracts,
            # canonical runtime publication and default are checked together.
            _revalidate_exact_provider_runtime_route(runtime_snapshot=runtime, seal=route)
            _revalidate_exact_provider_runtime_route(
                runtime_snapshot=runtime, seal=classifier.route
            )
            if default is not None and _inference_default(session) != (default, preset):
                raise ValueError("Basic Inference default changed during setup.")
            PluginSettingsService(
                settings=session.settings,
                events=session.events,
                transactions=session,
            ).replace_in_current_transaction(
                scope=scope,
                schema_artifact=prepared.schema_artifact,
                document=prepared.document,
                expected_revision=None,
                actor_id=actor_id,
                current_schema_artifact=session.settings_schema_reader(
                    prepared.schema_current_resolver
                ),
            )

    with mounted.open_operation_scope() as operation:
        operation._run_while_active(commit)
    return "configured"


def _inference_default(session):
    default = session.presets.get_default()
    if default is None:
        return None, None
    preset = session.presets.get(default.preset_id)
    if preset is None or preset.status != "active" or preset.revision != default.preset_revision:
        return default, None
    return default, preset


def _required_classifiers(schema, path=(), required=True):
    """Only one required object path is unambiguous; never invent array items."""
    if not isinstance(schema, Mapping):
        return ()
    annotation = schema.get("x-branespace-options", {})
    if (
        annotation.get("kind") == "capability-model-selector"
        and annotation.get("capability") == "model.infer"
    ):
        return (path,) if required and path else ()
    return tuple(
        found
        for key, child in schema.get("properties", {}).items()
        for found in _required_classifiers(
            child,
            (*path, key),
            required and key in schema.get("required", ()),
        )
    )


def _declared_defaults(schema):
    if "default" in schema:
        return to_json_compatible(schema["default"])
    if schema.get("type") != "object":
        return _ABSENT
    values = {}
    for key, child in schema.get("properties", {}).items():
        value = _declared_defaults(child)
        if value is not _ABSENT:
            values[key] = value
    return values if values else _ABSENT


def _get_path(settings, path):
    value = settings
    for key in path:
        if not isinstance(value, Mapping):
            raise ValueError("Authored router defaults need explicit configuration.")
        value = value.get(key, _ABSENT)
        if value is _ABSENT:
            return _ABSENT
    return value


def _set_path(settings, path, value):
    target = settings
    for key in path[:-1]:
        target = target.setdefault(key, {})
    target[path[-1]] = value
