"""Private exact-handle lifecycle behind the common supervisor custody object."""

from __future__ import annotations

import ctypes as c
import threading

from .native import DWORD, WindowsProcessReceipt

_FAILURE = "computer supervisor native process custody is unavailable."


class WindowsChildCustody:
    def __init__(self):
        self.lock = threading.RLock()
        self.receipt = None
        self.state = "PENDING_SPAWN"
        self.exit_code = None

    @property
    def exact_pid(self):
        with self.lock:
            if self.receipt is None or self.receipt.pid <= 0:
                raise RuntimeError(_FAILURE)
            return self.receipt.pid

    def adopt(self, receipt):
        with self.lock:
            if type(receipt) is not WindowsProcessReceipt:
                raise RuntimeError(_FAILURE)
            if self.receipt is receipt:
                return
            if self.state != "PENDING_SPAWN" or self.receipt is not None:
                raise RuntimeError(_FAILURE)
            self.receipt = receipt
            self.state = "OWNED_RUNNING"
            if not receipt.launch_succeeded:
                raise RuntimeError(_FAILURE)

    def resolve(self, receipt):
        with self.lock:
            if receipt is not None:
                self.adopt(receipt)
            elif self.state == "PENDING_SPAWN":
                self.state = "NO_CHILD"

    def snapshot(self):
        with self.lock:
            return self.state, self.exit_code

    def observe(self):
        with self.lock:
            receipt = self.receipt
            if self.state in ("EXIT_OBSERVED", "EXACT_EXITED"):
                self._close_observed_receipt()
                self.state = "EXACT_EXITED"
            elif self.state == "LOST_PENDING_CLEANUP":
                receipt.close_field("job")
                self.state = "LOST"
            if self.state != "OWNED_RUNNING":
                return self.snapshot()
            status = receipt.api.wait(receipt.info.process, 0)
            if status == 258:  # WAIT_TIMEOUT: exact handle still owns a live process.
                return self.snapshot()
            if status != 0:
                # An invalid handle cannot establish exit; never reopen by PID.
                if receipt.api.last_error() == 6:
                    self.state = "LOST_PENDING_CLEANUP"
                    receipt.close_field("job")
                    self.state = "LOST"
                raise RuntimeError(_FAILURE)
            code = DWORD()
            if not receipt.api.exit_code(receipt.info.process, c.byref(code)):
                raise RuntimeError(_FAILURE)
            self.exit_code = code.value
            self.state = "EXIT_OBSERVED"
            self._close_observed_receipt()
            self.state = "EXACT_EXITED"
            return self.snapshot()

    def terminate(self):
        with self.lock:
            current = self.observe()
            if current[0] == "OWNED_RUNNING":
                self.receipt.terminate()
            return self.observe()

    def _close_observed_receipt(self):
        # Exit evidence is already retained. A failed close keeps its handle for
        # the next cleanup pass; it cannot synthesize a clean process exit.
        for field in ("job", "thread", "process"):
            self.receipt.close_field(field)

    def __repr__(self):
        return "<private Windows exact child custody>"
