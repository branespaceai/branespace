"""Temporary native-owner listener and progress state for a single preparation."""

import hashlib
import hmac
import socket
import threading
import webbrowser
from contextlib import contextmanager
from uuid import uuid4

from branespace.app.services.extensions.management.lifecycle.preparation_claim import (
    exchange_native_preparation_claim,
    native_preparation_launch,
    read_preparation_status,
)
from branespace.kernel.domain.domain_records.storage import RecordSchemaPreparationStopped
from branespace.surfaces.http.features.extensions.plugin_management.preparation_monitor import (
    create_preparation_monitor_app,
)


class PreparationMonitor:
    def __init__(
        self, intent, *, is_alive, home=None, shell_origin=None, recovery_launch_sink=None
    ):
        self._intent = intent
        self._is_alive = is_alive
        self._home = home
        self._shell_origin = shell_origin
        self._recovery_launch_sink = recovery_launch_sink
        self._phase = "checking"
        self._reason = None
        self._completed = self._total = None
        self._stop_requested = False
        self._attempt_id = str(uuid4())
        self._resume_id = None
        self._lock = threading.Lock()
        self._resume = threading.Event()
        self._closed = threading.Event()

    def authorize(self, token: str) -> bool:
        candidate = hashlib.sha256(token.encode("ascii")).hexdigest()
        if hmac.compare_digest(candidate, self._intent.monitor_token_digest):
            return True
        if self._home is None:
            return False
        retained = read_preparation_status(self._home, token=token, shell_origin=self._shell_origin)
        return retained is not None and retained.intent == self._intent

    def claim(self, token):
        if self._home is None or self._closed.is_set():
            return None
        return exchange_native_preparation_claim(
            self._home,
            shell_origin=self._shell_origin,
            token=token,
            expected_intent=self._intent,
        )

    def action(self, action, action_id=None):
        with self._lock:
            if self._closed.is_set():
                return None
            if action == "stop":
                if action_id is None or action_id != self._attempt_id:
                    return None
                self._stop_requested = True
            if action == "resume":
                if action_id is None or action_id != self._resume_id:
                    return None
                self._resume_id = None
                self._attempt_id = str(uuid4())
                self._phase = "checking"
                self._reason = None
                self._stop_requested = False
                self._resume.set()
            return {
                "request_id": self._intent.request_id,
                "phase": self._phase,
                "completed": self._completed,
                "total": self._total,
                "stop_requested": self._stop_requested,
                "attempt_id": self._attempt_id,
                "resume_id": self._resume_id,
                **({"reason": self._reason} if self._reason else {}),
            }

    def _require_continue(self):
        if self._stop_requested or self._closed.is_set() or not self._is_alive():
            raise RecordSchemaPreparationStopped("Plugin preparation was stopped.")

    def phase_changed(self, phase):
        with self._lock:
            # Once activation wins this lock, a late stop cannot claim to have
            # interrupted a possibly committed activation.
            self._require_continue()
            self._phase = phase
            if phase == "activating":
                self._attempt_id = None

    def progress(self, completed, total):
        with self._lock:
            self._require_continue()
            self._phase = "preparing"
            self._completed, self._total = completed, total

    def settled(self, phase, *, can_resume=False, reason=None):
        with self._lock:
            self._phase = phase
            self._reason = reason if phase == "failed" else None
            self._completed = self._total = None
            self._stop_requested = phase == "stopped"
            self._attempt_id = None
            self._resume_id = str(uuid4()) if can_resume else None
            sink = self._recovery_launch_sink if can_resume else None
            if sink is not None:
                self._recovery_launch_sink = None
        if sink is not None:
            # A browser launch can fail in a headless session. Keep servicing
            # the original browser and allow a later native Open to try again.
            try:
                url = native_preparation_launch(self._home, shell_origin=self._shell_origin)
                if url is not None:
                    sink(url)
            except OSError, RuntimeError, webbrowser.Error:
                pass

    def wait_for_resume(self):
        while self._is_alive() and not self._closed.is_set():
            if self._resume.wait(0.1):
                self._resume.clear()
                return True
        return False

    def close(self):
        self._closed.set()


@contextmanager
def serve_preparation_monitor(listener, shell_origin, monitor):
    """Borrow the retained Core socket until all monitor HTTP work has settled."""
    import uvicorn

    address, port = listener.getsockname()[:2]
    if address != "127.0.0.1":
        raise ValueError("Plugin preparation requires the reserved loopback listener.")
    app = create_preparation_monitor_app(
        listener_host=f"{address}:{port}",
        shell_origin=shell_origin,
        authorize=monitor.authorize,
        action=monitor.action,
        claim=monitor.claim,
    )
    ready = threading.Event()
    stopped = threading.Event()

    class MonitorServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            ready.set()

    server = MonitorServer(
        uvicorn.Config(
            app,
            http="h11",
            ws="none",
            lifespan="off",
            access_log=False,
            log_config=None,
            log_level="critical",
            proxy_headers=False,
            server_header=False,
            timeout_graceful_shutdown=2,
        )
    )
    listener.listen(socket.SOMAXCONN)
    with listener.dup() as serving_socket:

        def serve():
            try:
                server.run(sockets=[serving_socket])
            finally:
                monitor.close()
                stopped.set()
                ready.set()

        thread = threading.Thread(target=serve, name="plugin-preparation-monitor")
        thread.start()
        try:
            ready.wait()
            if not server.started or stopped.is_set():
                raise RuntimeError("Plugin preparation monitoring is unavailable.")
            yield
        finally:
            monitor.close()
            server.should_exit = True
            thread.join()
