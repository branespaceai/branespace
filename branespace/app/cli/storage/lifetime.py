"""Bounded ownership for CLI commands and their settled consumers."""

import sys
from contextlib import suppress

from branespace.app.runtime.storage.selection import close_selected_storage
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def run_storage_command(args, command, *, selector, selected_storage=None):
    """Own standalone command storage; injected selections remain with their host."""
    owned = selected_storage is None
    try:
        selected = selector(resolve_home(args.home)) if owned else selected_storage
    except CoreStorageUnavailable:
        raise
    except Exception:
        print("Core storage is unavailable; inspect initialization or recovery.", file=sys.stderr)
        return 1
    try:
        result = command(args, selected_storage=selected)
    except BaseException as error:
        if owned:
            close_selected_storage(selected, error=error)
        raise
    if owned:
        try:
            selected.close()
        except BaseException:
            print(
                "Selected storage cleanup could not be confirmed. "
                "The command outcome is as reported above; inspect it before retrying.",
                file=sys.stderr,
            )
            return 1
    return result


def runtime_storage_arguments(selected_storage):
    """Supply all ordinary runtime facets from the command's selected owner."""
    if selected_storage is None:
        return {}
    statistics = None
    with suppress(Exception):
        statistics = selected_storage.native_statistics_repository()
    return {
        "storage_provider": selected_storage.conversation_storage(),
        "native_stats_repository": statistics,
        "memory_native_vector_layouts": selected_storage.memory_native_vector_layouts(),
    }
