"""Lexical ownership for application operations consuming a loaded runtime."""

from contextlib import contextmanager

from branespace.app.runtime.storage.selection import (
    close_selected_storage,
    report_storage_cleanup_failure,
)


@contextmanager
def runtime_result_handoff(runtime, *, owned: bool):
    """The returned preparation takes custody only if construction succeeds."""
    try:
        yield
    except BaseException as error:
        if owned and runtime is not None:
            close_selected_storage(runtime, error=error)
        raise


@contextmanager
def runtime_result_scope(runtime, *, owned: bool, preserve_result=None):
    """Close only a runtime created for this operation, after its consumers settle."""
    if runtime is None or not owned:
        yield runtime
        return
    with runtime_result_handoff(runtime, owned=True):
        yield runtime
    try:
        runtime.close()
    except Exception:
        # A callback must prove a known result after normal body/session exit.
        if preserve_result is None or not preserve_result():
            raise
        report_storage_cleanup_failure()
