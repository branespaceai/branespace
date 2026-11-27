"""Real commit and result-delivery faults for the shared fixed event command."""

from contextlib import contextmanager
from unittest.mock import patch

from branespace.data_layer.common.transactions.canonical_commands import event_commands
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError


@contextmanager
def canonical_event_fault(phase):
    """Keep native persistence intact; fail command result delivery or cleanup.

    Existing fixture labels readback/missing now mean loss of the committed
    command result. Normal appends no longer acquire a second receipt snapshot.
    """
    if phase == "cleanup":
        writer = event_commands._writer

        @contextmanager
        def fail_cleanup(*args, **kwargs):
            with writer(*args, **kwargs) as owner:
                yield owner
            raise CoreStorageUnavailable("synthetic event writer cleanup failure")

        with patch.object(event_commands, "_writer", fail_cleanup):
            yield
        return
    if phase not in {"readback", "missing"}:
        raise ValueError("Unknown canonical event fault phase.")
    append = event_commands.append_canonical_event

    def fail_result(*args, **kwargs):
        append(*args, **kwargs)
        if phase == "missing":
            return None
        raise TransactionOutcomeUnknownError("synthetic committed event result unavailable")

    with patch.object(event_commands, "append_canonical_event", fail_result):
        yield
