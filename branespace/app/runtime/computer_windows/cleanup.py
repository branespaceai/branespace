"""Bounded cleanup of an unpublished worker returned after launch cancellation."""

from __future__ import annotations

import time
from contextlib import suppress

from .custody import WindowsChildCustody
from .native import WindowsProcessReceipt


def reap_late_worker(receipt):
    if type(receipt) is not WindowsProcessReceipt:
        raise RuntimeError("computer supervisor native process custody is unavailable.")
    custody = WindowsChildCustody()
    with suppress(BaseException):
        custody.adopt(receipt)
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        with suppress(BaseException):
            if custody.terminate()[0] in ("EXACT_EXITED", "LOST"):
                return
        time.sleep(0.01)
    # An unpublished worker cannot be left with a live job just because the
    # bounded observation failed. Closing the job also covers its descendants.
    receipt.close_field("job")
    receipt.close_field("thread")
    receipt.close_field("process")
