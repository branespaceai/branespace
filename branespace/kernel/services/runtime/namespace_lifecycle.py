"""Closed managed namespace transitions, separate from effects and user roles."""

from branespace.kernel.ports.substrate.namespace import (
    NamespaceAdmissionError,
    NamespacePhase,
    NamespaceStamp,
)


def require_admission(
    *, current: NamespaceStamp, expected: NamespaceStamp, phase: NamespacePhase
) -> None:
    if current != expected or phase != "ready":
        raise NamespaceAdmissionError("Managed namespace is unavailable for new work.")


def require_transition(current: NamespacePhase, target: NamespacePhase) -> None:
    allowed = {
        "ready": {"draining"},
        "draining": {"migrating"},
        "migrating": {"ready", "recovery"},
        "recovery": {"migrating"},
    }
    if target not in allowed.get(current, set()):
        raise NamespaceAdmissionError("Managed namespace transition is not admitted.")
