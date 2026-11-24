from __future__ import annotations

from dataclasses import dataclass

from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_DISABLED_EVENT_TYPE,
    PLUGIN_ENABLED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PLUGIN_INSTALLED_EVENT_TYPE,
    PLUGIN_RELEASE_REPLACED_EVENT_TYPE,
    PLUGIN_UNINSTALLED_EVENT_TYPE,
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginLifecycleValidationError,
    validate_lifecycle_identifier,
)
from branespace.kernel.ports.extensions.plugins import PluginLifecycleStore
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import TransactionManager
from branespace.kernel.services.extensions.plugins.source_catalog import (
    SourcePluginDiscovery,
    SourcePluginRecord,
)


@dataclass(frozen=True)
class PluginInstallOutcome:
    record: PluginLifecycleRecord
    already_installed: bool
    release_replaced: bool


class PluginLifecycleService:
    def __init__(
        self,
        *,
        lifecycle: PluginLifecycleStore,
        events: EventAppender,
        transactions: TransactionManager,
    ) -> None:
        self._lifecycle = lifecycle
        self._events = events
        self._transactions = transactions

    def install_from_source_catalog(
        self,
        *,
        plugin_id: str,
        source_catalog: SourcePluginDiscovery,
        actor_id: str | None,
    ) -> PluginLifecycleRecord:
        return self.install_from_source_catalog_with_outcome(
            plugin_id=plugin_id,
            source_catalog=source_catalog,
            actor_id=actor_id,
        ).record

    def install_from_source_catalog_with_outcome(
        self,
        *,
        plugin_id: str,
        source_catalog: SourcePluginDiscovery,
        actor_id: str | None,
    ) -> PluginInstallOutcome:
        normalized_plugin_id = validate_lifecycle_identifier("plugin_id", plugin_id)
        source_record = source_record_for_plugin(source_catalog, normalized_plugin_id)

        with self._transactions.transaction():
            existing = self._lifecycle.get(normalized_plugin_id)
            if existing is not None:
                if release_identity_matches(existing, source_record):
                    return PluginInstallOutcome(
                        record=existing,
                        already_installed=True,
                        release_replaced=False,
                    )

                replaced = self._lifecycle.replace_release(
                    plugin_id=source_record.manifest.id,
                    name=source_record.manifest.name,
                    version=source_record.manifest.version,
                    source_root=source_record.source_root,
                    manifest_path=source_record.manifest_path,
                )
                self._events.append(
                    event_type=PLUGIN_RELEASE_REPLACED_EVENT_TYPE,
                    actor_id=actor_id,
                    source=PLUGIN_EVENT_SOURCE,
                    payload={
                        "plugin_id": replaced.plugin_id,
                        "before": release_event_snapshot(existing),
                        "after": release_event_snapshot(replaced),
                    },
                )
                return PluginInstallOutcome(
                    record=replaced,
                    already_installed=False,
                    release_replaced=True,
                )

            installed = self._lifecycle.install(
                plugin_id=source_record.manifest.id,
                name=source_record.manifest.name,
                version=source_record.manifest.version,
                source_root=source_record.source_root,
                manifest_path=source_record.manifest_path,
            )
            self._events.append(
                event_type=PLUGIN_INSTALLED_EVENT_TYPE,
                actor_id=actor_id,
                source=PLUGIN_EVENT_SOURCE,
                payload={
                    "plugin_id": installed.plugin_id,
                    "name": installed.name,
                    "version": installed.version,
                    "state": installed.state.value,
                    "source_root": installed.source_root,
                    "manifest_path": installed.manifest_path,
                },
            )
            return PluginInstallOutcome(
                record=installed,
                already_installed=False,
                release_replaced=False,
            )

    def enable_plugin(self, *, plugin_id: str, actor_id: str | None) -> PluginLifecycleRecord:
        return self._transition_to_enabled_or_disabled(
            plugin_id=plugin_id,
            next_state=PluginLifecycleState.ENABLED,
            event_type=PLUGIN_ENABLED_EVENT_TYPE,
            actor_id=actor_id,
        )

    def disable_plugin(self, *, plugin_id: str, actor_id: str | None) -> PluginLifecycleRecord:
        return self._transition_to_enabled_or_disabled(
            plugin_id=plugin_id,
            next_state=PluginLifecycleState.DISABLED,
            event_type=PLUGIN_DISABLED_EVENT_TYPE,
            actor_id=actor_id,
        )

    def uninstall_plugin(self, *, plugin_id: str, actor_id: str | None) -> PluginLifecycleRecord:
        plugin_id = validate_lifecycle_identifier("plugin_id", plugin_id)
        with self._transactions.transaction():
            current = self._required_record(plugin_id)
            if current.state is PluginLifecycleState.ENABLED:
                self._change_state(
                    current, PluginLifecycleState.DISABLED, PLUGIN_DISABLED_EVENT_TYPE, actor_id
                )
            self._lifecycle.remove(plugin_id)
            self._events.append(
                event_type=PLUGIN_UNINSTALLED_EVENT_TYPE,
                actor_id=actor_id,
                source=PLUGIN_EVENT_SOURCE,
                payload=release_event_snapshot(current),
            )
            return current

    def _transition_to_enabled_or_disabled(
        self,
        *,
        plugin_id: str,
        next_state: PluginLifecycleState,
        event_type: str,
        actor_id: str | None,
    ) -> PluginLifecycleRecord:
        normalized_plugin_id = validate_lifecycle_identifier("plugin_id", plugin_id)

        with self._transactions.transaction():
            current = self._required_record(normalized_plugin_id)
            if current.state is next_state:
                return current
            if (
                next_state is PluginLifecycleState.DISABLED
                and current.state is not PluginLifecycleState.ENABLED
            ):
                return current

            return self._change_state(current, next_state, event_type, actor_id)

    def _change_state(
        self,
        current: PluginLifecycleRecord,
        next_state: PluginLifecycleState,
        event_type: str,
        actor_id: str | None,
    ) -> PluginLifecycleRecord:
        updated = self._lifecycle.update_state(
            plugin_id=current.plugin_id,
            state=next_state,
        )
        self._events.append(
            event_type=event_type,
            actor_id=actor_id,
            source=PLUGIN_EVENT_SOURCE,
            payload={
                "plugin_id": updated.plugin_id,
                "from_state": current.state.value,
                "to_state": updated.state.value,
            },
        )
        return updated

    def _required_record(self, plugin_id: str) -> PluginLifecycleRecord:
        record = self._lifecycle.get(plugin_id)
        if record is None:
            raise PluginLifecycleValidationError(f"plugin is not installed: {plugin_id}.")
        return record


def source_record_for_plugin(
    source_catalog: SourcePluginDiscovery,
    plugin_id: str,
) -> SourcePluginRecord:
    if source_catalog.errors:
        raise PluginLifecycleValidationError("source catalog has errors.")
    if source_catalog.conflicts:
        raise PluginLifecycleValidationError("source catalog has conflicts.")

    matches = tuple(record for record in source_catalog.records if record.manifest.id == plugin_id)
    if not matches:
        raise PluginLifecycleValidationError(f"source plugin not found: {plugin_id}.")
    if len(matches) > 1:
        raise PluginLifecycleValidationError(f"source plugin is ambiguous: {plugin_id}.")
    return matches[0]


def release_identity_matches(
    lifecycle_record: PluginLifecycleRecord,
    source_record: SourcePluginRecord,
) -> bool:
    manifest = source_record.manifest
    return (
        lifecycle_record.plugin_id == manifest.id
        and lifecycle_record.name == manifest.name
        and lifecycle_record.version == manifest.version
        and lifecycle_record.source_root == source_record.source_root
        and lifecycle_record.manifest_path == source_record.manifest_path
    )


def release_event_snapshot(record: PluginLifecycleRecord) -> dict[str, str]:
    return {
        "plugin_id": record.plugin_id,
        "name": record.name,
        "version": record.version,
        "source_root": record.source_root,
        "manifest_path": record.manifest_path,
        "state": record.state.value,
    }
