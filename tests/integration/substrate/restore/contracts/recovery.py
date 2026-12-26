"""Native replacement boundaries and readback after history publication."""

from uuid import uuid4

from branespace.kernel.domain.agents.sessions.deletion import permanent_exclusions_digest
from branespace.kernel.domain.substrate.storage import CoreHistoryTransition


def history_transition(identity, history, departed, head):
    return CoreHistoryTransition(
        identity,
        str(uuid4()),
        "3" * 64,
        departed.history_id,
        departed.generation,
        history.history_id,
        head.id,
        head.sequence,
        str(uuid4()),
        2_000_000_001,
        "4" * 64,
        "5" * 64,
        "6" * 64,
        "7" * 64,
        permanent_exclusions_digest(()),
        history.anchor_id,
        history.anchor_digest,
    )
