"""Lexical ownership for application operations consuming a loaded runtime."""

from contextlib import contextmanager

from branespace.app.runtime.storage.selection import (
    close_selected_storage,
    report_storage_cleanup_failure,
)


@contextmanager
def runtime_result_scope(runtime, *, owned: bool, preserve_result=None):
    """Close only a runtime created for this operation, after its consumers settle."""
    if runtime is None or not owned:
        yield runtime
        return
    try:
        yield runtime
    except BaseException as error:
        close_selected_storage(runtime, error=error)
        raise
    try:
        runtime.close()
    except Exception:
        # A callback must prove a known result after normal body/session exit.
        if preserve_result is None or not preserve_result():
            raise
        report_storage_cleanup_failure()
