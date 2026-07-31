from __future__ import annotations

from branespace.app.services.plugin_management.lifecycle.commands import (
    PLUGIN_ACTIVATE_COMMAND,
    PLUGIN_DISABLE_COMMAND,
    PLUGIN_ENABLE_COMMAND,
    PLUGIN_INSTALL_COMMAND,
    PluginActivationCommandError,
    PluginInstallError,
    PluginLifecycleChangeError,
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.plugin_management.lifecycle.dtos import (
    PluginActivationCommandResult,
    PluginInstallResult,
    PluginLifecycleChangeResult,
    PluginListEntry,
    PluginListResult,
    PluginPreflightBlockerResult,
    PluginPreflightEntry,
    PluginPreflightResult,
    PluginSourceConflictResult,
    PluginSourceErrorResult,
)
from branespace.app.services.plugin_management.lifecycle.queries import (
    list_plugins,
    preflight_plugins,
)

__all__ = [
    "PLUGIN_ACTIVATE_COMMAND",
    "PLUGIN_DISABLE_COMMAND",
    "PLUGIN_ENABLE_COMMAND",
    "PLUGIN_INSTALL_COMMAND",
    "PluginActivationCommandError",
    "PluginActivationCommandResult",
    "PluginInstallError",
    "PluginInstallResult",
    "PluginLifecycleChangeError",
    "PluginLifecycleChangeResult",
    "PluginListEntry",
    "PluginListResult",
    "PluginPreflightBlockerResult",
    "PluginPreflightEntry",
    "PluginPreflightResult",
    "PluginSourceConflictResult",
    "PluginSourceErrorResult",
    "activate_plugin",
    "disable_plugin",
    "enable_plugin",
    "install_plugin",
    "list_plugins",
    "preflight_plugins",
]
