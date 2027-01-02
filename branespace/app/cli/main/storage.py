"""CLI storage composition preserving request validation before unavailable I/O."""

import sys
from contextlib import suppress

from branespace.app.cli.storage.lifetime import run_storage_command
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.infrastructure.core_storage import StorageSetupProbeFailure


def setup_failure_message(error):
    code = getattr(error, "code", None) if type(error) is StorageSetupProbeFailure else None
    if type(code) is str and code == "postgresql_version_unsupported":
        return "Branespace requires PostgreSQL 17. Check the target server version."
    if type(code) is str and code == "oracle_version_unsupported":
        return "Branespace requires Oracle Database major version 23 (23ai or 26ai). Check the target server version."
    return "Check the selected database and account prerequisites before continuing."


def conversation_storage(selected):
    return _UnavailableStorage() if selected is None else selected.conversation_storage()


def invocation_storage_arguments(selected, *, include_memory=False):
    statistics = None
    if selected is not None:
        with suppress(Exception):
            statistics = selected.native_statistics_repository()
    arguments = dict(
        storage_provider=conversation_storage(selected), native_stats_repository=statistics
    )
    if include_memory:
        arguments["memory_native_vector_layouts"] = (
            None if selected is None else selected.memory_native_vector_layouts()
        )
    return arguments


class _UnavailableStorage:
    def runtime_catalog_facts(self, *, expected_history=None):
        raise PluginConfigurationStorageError("Core storage binding has not been initialized.")

    def runtime_session(self, *, readonly=False):
        raise PluginConfigurationStorageError("Core storage binding has not been initialized.")

    def phase_session(self, *, readonly=False, wait_for_locks=True, expected_history=None):
        raise ConversationStorageError("Core storage binding has not been initialized.")

    def session(self, *, readonly=False, wait_for_locks=True):
        raise ConversationStorageError("Core storage binding has not been initialized.")


def dispatch_with_storage(args, *, dispatch, selector, activation_handler):
    try:
        return _dispatch_with_storage(
            args,
            dispatch=dispatch,
            selector=selector,
            activation_handler=activation_handler,
        )
    except StorageSetupProbeFailure as error:
        print(setup_failure_message(error), file=sys.stderr)
        return 1
    except CoreStorageUnavailable as error:
        print(f"Branespace storage recovery required: {error}", file=sys.stderr)
        return 1


def _dispatch_with_storage(args, *, dispatch, selector, activation_handler):
    """Retain one selected runtime until command consumers have settled."""
    from branespace.app.cli.commands.common import administration, onboarding, web_shell
    from branespace.app.cli.main import node
    from branespace.bootstrap.storage.runtime import personal_storage_runtime

    if args.func is administration.run_plugins_activate:
        return activation_handler(args)
    if args.func in (
        web_shell.run_web_shell_open,
        web_shell.run_web_shell_pair,
        web_shell.run_web_shell_status,
        web_shell.run_web_shell_shutdown,
    ):
        return dispatch(args, selected_storage=None)
    if getattr(args, "oauth_action", None) == "recover-tool-use":
        selected_home = resolve_home(args.home)
        with personal_storage_runtime(selected_home, require_existing=True):
            selected = selector(selected_home)
        # Recovery requires exclusive custody after startup admission is released.
        return run_storage_command(args, dispatch, selector=lambda _: selected)
    if (
        hasattr(args, "home")
        and args.command
        not in {"storage-maintain", "storage-provider", "managed-service", "backup"}
        and not node.owns_native_runtime_admission(args)
    ):
        selected_home = resolve_home(args.home)
        if selected_home.exists():
            if args.func is node.run_init and not (selected_home / "config").exists(
                follow_symlinks=False
            ):
                # Init verifies the selected empty directory before creating the gates it owns.
                return dispatch(args, selected_storage=None)
            with personal_storage_runtime(selected_home):
                if args.command in {"init", "dev", "doctor", "serve"} or (
                    args.func is onboarding.run_onboarding_plan
                ):
                    return dispatch(args, selected_storage=None)
                return run_storage_command(args, dispatch, selector=selector)
    return dispatch(args, selected_storage=None)


def command_uses_selected_storage(function):
    """Closed CLI dispatch inventory for commands borrowing the retained owner."""
    from functools import partial

    from branespace.app.cli.commands.agentic import (
        agent_sessions,
        agent_tool_consents,
        agent_tool_setup,
        agent_tools,
        computer_executions,
        construction,
        memory,
    )
    from branespace.app.cli.commands.common import channels, spatial
    from branespace.app.cli.sequential import function_tool_run, sequential_agent_runs

    return function in (
        *agent_sessions.STORAGE_COMMANDS,
        spatial.run_spatial_neighborhood,
        channels.run,
        agent_tools.run_remote_sources,
        agent_tool_setup.run_setup,
        construction.run_construction_apply,
        function_tool_run.run,
        sequential_agent_runs.run_agent_runs_sequential_invoke,
        sequential_agent_runs.run_agent_runs_sequential_approve,
        memory.run_memory_revectorize_start,
        memory.run_memory_revectorize_cancel,
        memory.run_memory_revectorize_status,
        computer_executions.run_computer_resources_list,
        computer_executions.run_computer_executions_execute,
        computer_executions.run_computer_executions_approve,
        computer_executions.run_computer_executions_show,
    ) or (isinstance(function, partial) and function.func is agent_tool_consents.run_consents)


def command_uses_conversation_storage(function):
    from branespace.app.cli.commands.agentic import (
        agents,
        artifacts,
        capabilities,
        model_embedding_presets,
    )
    from branespace.app.cli.commands.common import managed_contexts, managed_nodes, onboarding
    from branespace.app.cli.sequential import sequential_agent_run_presets

    return function in (
        *capabilities.STORAGE_COMMANDS,
        artifacts.run_artifact_import,
        onboarding.run_onboarding_status,
        managed_contexts.run_managed_context,
        managed_nodes.run_managed_node,
        agents.run_agent_run_presets_list,
        agents.run_agent_run_presets_show,
        agents.run_agent_run_presets_create,
        agents.run_agent_run_presets_replace,
        agents.run_agent_run_presets_delete,
        agents.run_agent_run_presets_set_default,
        agents.run_agent_run_presets_clear_default,
        model_embedding_presets.run_model_embedding_presets_list,
        model_embedding_presets.run_model_embedding_presets_show,
        model_embedding_presets.run_model_embedding_presets_create,
        model_embedding_presets.run_model_embedding_presets_replace,
        model_embedding_presets.run_model_embedding_presets_delete,
        model_embedding_presets.run_model_embedding_presets_set_default,
        model_embedding_presets.run_model_embedding_presets_clear_default,
        sequential_agent_run_presets.run_list,
        sequential_agent_run_presets.run_show,
        sequential_agent_run_presets.run_delete,
        sequential_agent_run_presets.run_set_default,
        sequential_agent_run_presets.run_clear_default,
    )
