"""Keep native shutdown available while setup owns the pre-Core runtime."""

from __future__ import annotations

import threading
from contextlib import contextmanager

from branespace.app.runtime.web_shell.control import (
    RuntimeControlListener,
    WebShellControlError,
    WebShellControlRequest,
    WebShellControlResult,
    receive_control_payload,
    send_control_payload,
)


@contextmanager
def storage_setup_control(
    listener: RuntimeControlListener, shell_origin: str, *, allow_open: bool = False
):
    """Use the existing owner-only endpoint, without granting Core or setup access.

    Shutdown acknowledges the request, not settlement. The caller fences setup,
    drains entered operations and retains the runtime lock until cleanup ends.
    Join before normal Core takes this same listener, so two readers never race.
    """
    cancelled, finished = threading.Event(), threading.Event()

    def serve():
        while not finished.is_set():
            try:
                connection, _ = listener.socket.accept()
            except TimeoutError:
                continue
            except OSError:
                cancelled.set()
                return
            with connection:
                try:
                    connection.settimeout(2.0)
                    request = WebShellControlRequest.from_payload(
                        receive_control_payload(connection)
                    )
                    shutdown = request.operation == "shutdown"
                    available = shutdown or (allow_open and request.operation in {"open", "status"})
                    if shutdown:
                        cancelled.set()
                    result = WebShellControlResult(
                        request_id=request.request_id,
                        operation=request.operation,
                        state="ok" if available else "error",
                        shell_origin=shell_origin,
                        error_code=None if available else "operation_unavailable",
                    )
                    send_control_payload(connection, result.to_payload())
                except OSError, WebShellControlError:
                    continue

    worker = threading.Thread(target=serve, name="branespace-setup-control")
    worker.start()
    try:
        yield cancelled
    finally:
        finished.set()
        worker.join()
