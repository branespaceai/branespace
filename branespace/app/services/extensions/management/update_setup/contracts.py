"""Detached navigation facts; no retained review or workflow authority."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class UpdateSetupTarget:
    kind: str
    plugin_id: str | None = None
    profile_id: str | None = None
    profile_revision: str | None = None
    family: str | None = None
    source_plugin_id: str | None = None
    focus_session_id: str | None = None
    focus_turn_id: str | None = None
    connection_id: str | None = None
    connection_type_id: str | None = None


@dataclass(frozen=True, slots=True)
class UpdateSetupItem:
    owner_kind: str
    owner_id: str
    display_name: str
    state: str
    reason_codes: tuple[str, ...]
    dependency_plugin_ids: tuple[str, ...]
    target: UpdateSetupTarget


@dataclass(frozen=True, slots=True)
class UpdateSetupSnapshot:
    complete: bool
    checked_owner_count: int
    items: tuple[UpdateSetupItem, ...]


def item(kind, owner_id, label, state, dependencies, *, reason=None, **target):
    return UpdateSetupItem(
        kind,
        owner_id,
        label,
        state,
        () if reason is None else (reason,),
        tuple(sorted(set(dependencies))),
        UpdateSetupTarget(kind, **target),
    )
