"""Guarded terminal scrubs for the selected-v2 session handoff."""

from __future__ import annotations


def _scrub_terminal_acknowledged_handoff(handoff: object) -> None:
    _scrub_handoff(
        handoff,
        expected_state="terminal_projection_acknowledged",
        clear_terminal_result=False,
    )


def _scrub_initialized_acknowledged_handoff(handoff: object) -> None:
    _scrub_handoff(
        handoff,
        expected_state="acknowledged",
        clear_terminal_result=True,
    )


def _scrub_abandoned_handoff(handoff: object) -> None:
    _scrub_handoff(
        handoff,
        expected_state="abandoned",
        clear_terminal_result=True,
    )


def _scrub_handoff(
    handoff: object,
    *,
    expected_state: str,
    clear_terminal_result: bool,
) -> None:
    from .response_construction_session_cleanup import (
        _CLEANUP_UNAVAILABLE,
        SequentialResponseConstructionSessionInitializationHandoff,
    )

    if type(handoff) is not SequentialResponseConstructionSessionInitializationHandoff:
        raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
    handoff._require_thread()
    with handoff._lock:
        handoff._require_thread()
        if handoff._state != expected_state:
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
        handoff._live = None
        handoff._cleanup = None
        handoff._challenge_id = None
        handoff._approved_destination = None
        handoff._terminal_projection = None
        if clear_terminal_result:
            handoff._terminal_result = None
        handoff._transition = None
        handoff._pre_live_recovery = None
        handoff._pre_live_lineage_receipt = None


__all__: tuple[str, ...] = ()
