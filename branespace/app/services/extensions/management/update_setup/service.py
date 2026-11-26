"""Compose current setup owners without commands, automatic repair or retained workflow state."""

from dataclasses import replace

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.agents.routing_profiles.candidates import (
    resolve_conversation_companion,
)
from branespace.app.services.agents.routing_profiles.errors import RoutingProfileConflict
from branespace.app.services.agents.routing_profiles.reviews import routing_profile_availability
from branespace.app.services.agents.routing_profiles.service import RoutingProfiles
from branespace.app.services.agents.runs.core.model_authority import (
    AgentRunModelAuthorityRejected,
    inspect_agent_run_model_authority,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityCatalogExpired,
    FunctionToolAuthorityToolsChanged,
)
from branespace.app.services.agents.tools.preparation.tools import selected_typed_release_issue
from branespace.app.services.extensions.management.lifecycle.queries import list_plugins
from branespace.app.services.extensions.management.settings.commands import (
    resolve_activated_plugin_settings_schema,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.presets.routing_presets import ROUTING_PROFILE_FAMILY
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
    sequential_preset_family,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsValidationError,
    validate_plugin_settings_document,
)

from .connections import inspect_connection_setup
from .contracts import UpdateSetupSnapshot, item
from .inventory import expand_dependencies, profile_dependencies, read_inventory
from .relevance import inspect_relevance_setup


class UpdateSetupInspection:
    def __init__(
        self,
        *,
        home,
        storage_provider,
        plugin_source_roots=(),
        mounted_runtime=None,
        function_tool_reviews=None,
        maintenance_authorization=None,
        relevance_query=None,
    ):
        if storage_provider is None:
            raise ValueError("Core storage provider is required for update setup.")
        self.storage_provider = storage_provider
        self.home = resolve_home(home)
        self.roots, self.mounted = tuple(plugin_source_roots), mounted_runtime
        self.reviews = function_tool_reviews
        self.maintenance = maintenance_authorization
        self.relevance = relevance_query

    def inspect(
        self,
        *,
        updated_plugin_ids=(),
        affected_profile_ids=(),
        computer_allowance=None,
        delegation_lifetime_seconds=None,
        focus_session_id=None,
        focus_turn_id=None,
        authority_scope=None,
        shell_origin=None,
        presenter_session_id=None,
    ):
        return self._inspect(
            updated_plugin_ids=frozenset(updated_plugin_ids),
            affected_profile_ids=frozenset(affected_profile_ids),
            computer_allowance=computer_allowance,
            delegation_lifetime_seconds=delegation_lifetime_seconds,
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            authority_scope=authority_scope,
            shell_origin=shell_origin,
            presenter_session_id=presenter_session_id,
        )

    def _inspect(
        self,
        *,
        updated_plugin_ids,
        affected_profile_ids,
        computer_allowance,
        delegation_lifetime_seconds,
        focus_session_id,
        focus_turn_id,
        **surface,
    ):
        catalog = list_plugins(
            storage_provider=self.storage_provider, home=self.home, plugin_source_roots=self.roots
        )
        if catalog.lifecycle_error or catalog.activation_error:
            raise RuntimeError("update_setup_inventory_unavailable")
        plugins = {entry.plugin_id: entry for entry in catalog.entries if entry.installed}
        saved, profiles, routers = read_inventory(self.storage_provider, plugins)
        manifests = {
            record.manifest.id: record.manifest
            for record in discover_source_plugins(self.roots).records
        }
        # Unknown contribution metadata cannot establish that an update is unrelated.
        possible_computer_updates = {
            plugin_id
            for plugin_id in updated_plugin_ids
            if (manifest := manifests.get(plugin_id)) is None
            or (
                any(
                    provided.name == COMPUTER_EXECUTE_CAPABILITY_NAME
                    for provided in manifest.capabilities.provides
                )
                or any(
                    contract.capability_name == COMPUTER_EXECUTE_CAPABILITY_NAME
                    for contract in manifest.capabilities.contracts
                )
            )
        }
        settings_items, edges = self._settings(plugins, saved, manifests)
        dependencies = {
            (family, record.preset_id): expand_dependencies(profile_dependencies(record), edges)
            for _, family, record in profiles
        }
        current_destinations = {
            (family, record.preset_id, record.revision) for _, family, record in profiles
        }

        unknown_computer = set()
        for kind, family, record in profiles:
            if kind != "agent_profile":
                continue
            try:
                owner = self.mounted.computer_resources.selection_provider_plugin_id(
                    record.document.computer_selection_id
                )
            except Exception:
                owner = None
            identity = (family, record.preset_id)
            if owner is None:
                unknown_computer.add(identity)
            else:
                dependencies[identity].update(expand_dependencies({owner}, edges))

        def selected(values):
            return not updated_plugin_ids or bool(updated_plugin_ids & set(values))

        selected_routers, router_destinations = [], set()
        for record in routers:
            deps = {record.document.router_plugin_id}
            if record.document.compaction_provider_plugin_id is not None:
                deps.add(record.document.compaction_provider_plugin_id)
            destinations = set()
            for candidate in record.document.candidates:
                identity = (candidate.family, candidate.preset_id)
                deps.update(dependencies.get(identity, ()))
                destinations.add((*identity, candidate.preset_revision))
            deps = expand_dependencies(deps, edges)
            # A stale pinned destination may no longer expose its old provider dependencies.
            # Preserve its review instead of treating a filtered scan as complete.
            stale_destination = not destinations.issubset(current_destinations)
            unknown_destination = bool(possible_computer_updates) and any(
                (candidate.family, candidate.preset_id) in unknown_computer
                for candidate in record.document.candidates
            )
            affected_destination = any(
                identity in affected_profile_ids for _, identity, _ in destinations
            )
            if (
                not selected(deps)
                and not stale_destination
                and not unknown_destination
                and not affected_destination
            ):
                continue
            selected_routers.append((record, deps))
            # The router may explicitly adopt a new revision. Show that same saved
            # profile's independent access alongside the router, even in a filtered update.
            router_destinations.update((family, identity) for family, identity, _ in destinations)

        results = [
            value for value in settings_items.values() if selected(value.dependency_plugin_ids)
        ]
        results.extend(
            inspect_connection_setup(
                self.home,
                self.roots,
                plugins,
                updated_plugin_ids,
                storage_provider=self.storage_provider,
            )
        )
        for kind, family, record in profiles:
            identity = (family, record.preset_id)
            deps = dependencies[identity]
            unknown_affected = bool(possible_computer_updates) and identity in unknown_computer
            if (
                not selected(deps)
                and not unknown_affected
                and identity not in router_destinations
                and not (kind == "agent_profile" and record.preset_id in affected_profile_ids)
            ):
                continue
            stale_rows = tuple(
                settings_items[key]
                for key in deps
                if settings_items.get(key) is not None
                and settings_items[key].state == "settings_review"
            )
            if stale_rows:
                results.extend(stale_rows)
                state, reason = "unavailable", "settings_review_required"
            elif unknown_affected and not selected(deps):
                state, reason = "unavailable", "review_required"
            elif kind == "basic_profile":
                state, reason = self._basic(record)
            else:
                state, reason = self._agent(
                    record, computer_allowance, delegation_lifetime_seconds, surface
                )
            results.append(
                item(
                    kind,
                    record.preset_id,
                    record.document.display_name,
                    state,
                    deps,
                    reason=reason,
                    profile_id=record.preset_id,
                    profile_revision=record.revision,
                    family=family,
                )
            )
        for record, deps in selected_routers:
            stale_rows = tuple(
                settings_items[key]
                for key in deps
                if settings_items.get(key) is not None
                and settings_items[key].state == "settings_review"
            )
            if stale_rows:
                results.extend(stale_rows)
                state, reason = "unavailable", "settings_review_required"
            else:
                state, reason = self._router(record)
            results.append(
                item(
                    "routing_profile",
                    record.profile_id,
                    record.document.display_name,
                    state,
                    deps,
                    reason=reason,
                    profile_id=record.profile_id,
                    profile_revision=record.revision,
                    family=ROUTING_PROFILE_FAMILY,
                )
            )
        try:
            results.extend(
                inspect_relevance_setup(
                    self,
                    updated_plugin_ids,
                    edges,
                    plugins,
                    focus_session_id,
                    focus_turn_id,
                    settings_items=settings_items,
                )
            )
        except Exception:
            results.append(
                item(
                    "semantic_indexing",
                    "semantic_indexing",
                    "Semantic indexing",
                    "unavailable",
                    (),
                    reason="owner_unavailable",
                )
            )
        # Indexing sources can report the same settings or connection review.
        merged = {(value.owner_kind, value.owner_id): value for value in results}
        rows = tuple(merged[key] for key in sorted(merged))
        return UpdateSetupSnapshot(all(value.state == "ready" for value in rows), len(rows), rows)

    def _settings(self, plugins, saved, manifests):
        rows, edges = {}, {}
        runtime = None
        if self.mounted is not None:
            runtime = self.mounted.loading_result_for_host(
                app_home=self.home, source_roots=self.roots
            )
        for plugin_id, plugin in plugins.items():
            snapshot = saved.get(plugin_id)
            if not plugin.activated:
                # Inactive installed plugins have no currently executable setup owner.
                continue
            manifest = manifests.get(plugin_id)
            if manifest is not None and not manifest.settings_schema:
                continue
            try:
                artifact = resolve_activated_plugin_settings_schema(
                    home=self.home,
                    plugin_source_roots=self.roots,
                    plugin_id=plugin_id,
                    storage_provider=self.storage_provider,
                )
                if not artifact.schema and snapshot is None:
                    continue
                state, reason = "ready", None
                if snapshot is not None and (snapshot.plugin_version, snapshot.manifest_digest) != (
                    artifact.plugin_version,
                    artifact.manifest_digest,
                ):
                    state, reason = "settings_review", "settings_release_changed"
                try:
                    validated = validate_plugin_settings_document(
                        {} if snapshot is None else snapshot.settings, artifact.schema
                    )
                    if runtime is not None:
                        for selector in validated.model_selectors:
                            for provider in runtime.active_capabilities.descriptors_for(
                                selector.capability_name
                            ):
                                if provider.provider_id == selector.provider_id:
                                    edges.setdefault(plugin_id, set()).add(
                                        provider.provider_plugin_id
                                    )
                except PluginSettingsValidationError:
                    state, reason = "settings_review", "settings_incomplete"
            except Exception:
                state, reason = "unavailable", "owner_unavailable"
            rows[plugin_id] = item(
                "plugin_settings",
                plugin_id,
                plugin.name or plugin_id,
                state,
                {plugin_id},
                reason=reason,
                plugin_id=plugin_id,
            )
        # Model selectors are schema-owned references, never arbitrary settings strings.
        for key, value in rows.items():
            rows[key] = replace(
                value, dependency_plugin_ids=tuple(sorted(expand_dependencies({key}, edges)))
            )
        return rows, edges

    def _basic(self, record):
        return self._model_profile(record)

    def model_authority_selection(self, record, *, native=False):
        """Exact saved text-only selections for the existing model authority owner."""
        doc = record.document
        selection = dict(
            agent_provider_id=doc.agent_provider_id,
            expected_agent_provider_plugin_id=doc.agent_provider_plugin_id,
            model_provider_id=doc.model_provider_id,
            expected_model_provider_plugin_id=doc.model_provider_plugin_id,
            model_id=doc.model_id,
            preset_id=record.preset_id,
            expected_preset_revision=record.revision,
            execution_profile=AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
        )
        if not native:
            return selection
        if sequential_preset_family(doc) != SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5:
            raise AgentRunModelAuthorityRejected("Saved native Agent family is unavailable.")
        with self.storage_provider.session(readonly=True) as session, session.read_snapshot():
            current = session.agent_profile_presets.get(record.preset_id)
            if current != record:
                raise AgentRunModelAuthorityRejected("Saved native Agent changed.")
            companion = resolve_conversation_companion(record, session.presets).document
        selection.update(
            execution_profile=AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
            conversation_authority_agent_provider_id=companion.agent_provider_id,
            expected_conversation_authority_agent_provider_plugin_id=companion.agent_provider_plugin_id,
            **{
                name: getattr(doc, name)
                for name in (
                    "memory_mode",
                    "memory_plugin_id",
                    "memory_recall_provider_id",
                    "memory_observe_provider_id",
                    "memory_scope_id",
                    "image_generation_provider_id",
                    "image_generation_provider_plugin_id",
                    "image_generation_model_id",
                    "web_search_provider_id",
                    "web_search_provider_plugin_id",
                    "web_search_model_id",
                )
            },
        )
        return selection

    def _model_profile(self, record, *, native=False):
        try:
            result = inspect_agent_run_model_authority(
                storage_provider=self.storage_provider,
                home=self.home,
                runtime_snapshot=self.mounted,
                plugin_source_roots=self.roots,
                command_origin="local.http",
                **self.model_authority_selection(record, native=native),
            )
            return (
                ("ready", None)
                if result.conjunction_active
                else ("permissions", "permissions_required")
            )
        except AgentRunModelAuthorityRejected, RoutingProfileConflict:
            return "profile_review", "profile_binding_changed"
        except Exception:
            return "unavailable", "review_required"

    def _agent(self, record, allowance, lifetime, surface):
        if (
            sequential_preset_family(record.document)
            != SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
        ):
            return self._model_profile(record, native=True)
        runtime = self.mounted.loading_result if self.mounted is not None else None
        if runtime is not None and selected_typed_release_issue(
            record.document.function_tool_bindings.bindings, runtime.activated_manifest_digests
        ):
            return "profile_review", "profile_binding_changed"
        if self.reviews is None or allowance is None or lifetime is None:
            return "unavailable", "review_required"
        try:
            result = self.reviews.inspect_status(
                **surface,
                preset_id=record.preset_id,
                expected_revision=record.revision,
                computer_allowance=allowance,
                delegation_lifetime_seconds=lifetime,
            )
            ready = all(
                requirement.grant_status == "active"
                for requirement in result.inspection.requirements
            )
            return ("ready", None) if ready else ("permissions", "permissions_required")
        except FunctionToolAuthorityToolsChanged:
            return "profile_review", "profile_binding_changed"
        except FunctionToolAuthorityCatalogExpired:
            return "profile_review", "profile_catalog_expired"
        except Exception:
            return "unavailable", "review_required"

    def _router(self, record):
        try:
            profiles = RoutingProfiles(
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                storage_provider=self.storage_provider,
            )
            return {
                "available": ("ready", None),
                "needs_permission": ("permissions", "permissions_required"),
                "configuration_changed": ("profile_review", "profile_binding_changed"),
                "destination_tools_changed": (
                    "profile_review",
                    "routing_destination_tools_changed",
                ),
                "unavailable": ("unavailable", "review_required"),
            }[routing_profile_availability(profiles, record)]
        except RoutingProfileConflict:
            return "profile_review", "profile_binding_changed"
        except Exception:
            return "unavailable", "review_required"
