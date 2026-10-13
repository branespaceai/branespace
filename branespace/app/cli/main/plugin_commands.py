"""Compose plugin CLI operations with the already admitted Core storage."""

from functools import partial

from branespace.app.cli.commands.common import administration
from branespace.app.cli.main.storage import conversation_storage
from branespace.app.services.extensions.management.lifecycle import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
    list_plugins,
    preflight_plugins,
)
from branespace.app.services.extensions.management.settings import (
    get_plugin_settings,
    list_plugin_settings,
    replace_plugin_settings,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

COMMANDS = {
    administration.run_plugins_list: list_plugins,
    administration.run_plugins_preflight: preflight_plugins,
    administration.run_plugins_install: install_plugin,
    administration.run_plugins_enable: enable_plugin,
    administration.run_plugins_disable: disable_plugin,
    administration.run_plugins_activate: activate_plugin,
    administration.run_plugin_settings_list: list_plugin_settings,
    administration.run_plugin_settings_read: get_plugin_settings,
    administration.run_plugin_settings_replace: replace_plugin_settings,
}


def dispatch(args, *, selected_storage):
    if selected_storage is None:
        if args.func in (
            administration.run_plugins_install,
            administration.run_plugins_enable,
            administration.run_plugins_disable,
            administration.run_plugins_activate,
        ):
            raise CoreStorageUnavailable(
                "Branespace home is not initialized; run `branespace init` first."
            )
        provider = conversation_storage(None)
    elif args.func in (
        administration.run_plugins_preflight,
        administration.run_plugins_activate,
        administration.run_plugin_settings_replace,
    ):
        provider = selected_storage.conversation_storage()
    else:
        provider = selected_storage.plugin_configuration_storage()
    return args.func(args, command=partial(COMMANDS[args.func], storage_provider=provider))
