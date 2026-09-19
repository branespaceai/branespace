"""Immutable journals for exact selected-v2 local.http publications."""

from __future__ import annotations

from typing import NoReturn

_JOURNAL_GUARD = object()
_UNAVAILABLE = "selected v2 local.http production publication is unavailable."
_PHASES = {
    "foreground": {"deposited", "published", "claimed", "acknowledged"},
    "initialized_live": {"deposited", "published", "claimed", "acknowledged"},
    "operation": {"deposited", "published", "claimed", "acknowledged"},
}
_NEXT_PHASE = {
    "deposited": "published",
    "published": "claimed",
    "claimed": "acknowledged",
}


class _LocalHttpSequentialResponseConstructionPublicationJournal:
    """One redacted immutable phase retaining only exact in-process aliases."""

    __slots__ = ("extra", "kind", "phase", "source", "value")
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        kind: str,
        phase: str,
        source: object,
        value: object,
        extra: object,
    ) -> None:
        if (
            _guard is not _JOURNAL_GUARD
            or kind not in _PHASES
            or phase not in _PHASES[kind]
            or source is None
            or value is None
            and not (kind == "foreground" and extra is True)
        ):
            raise TypeError(_UNAVAILABLE) from None
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "phase", phase)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "value", value)
        object.__setattr__(self, "extra", extra)

    def _advance(self, phase: str, *, value: object | None = None):
        if phase == self.phase and (value is None or value is self.value):
            return self
        if _NEXT_PHASE.get(self.phase) != phase or phase not in _PHASES[self.kind]:
            raise RuntimeError(_UNAVAILABLE) from None
        next_value = self.value if value is None else value
        return _mint_local_http_publication_journal(
            kind=self.kind,
            phase=phase,
            source=self.source,
            value=next_value,
            extra=self.extra,
        )

    def _matches(
        self,
        *,
        kind: str,
        source: object,
        value: object,
        extra: object,
        phases: set[str],
    ) -> bool:
        return (
            self.kind == kind
            and self.phase in phases
            and self.source is source
            and self.value is value
            and self.extra is extra
        )

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __setattr__(self, _name: str, _value: object) -> NoReturn:
        raise AttributeError(_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 local.http publication journal material=redacted>"


def _mint_local_http_publication_journal(
    *,
    kind: str,
    phase: str,
    source: object,
    value: object,
    extra: object = None,
) -> _LocalHttpSequentialResponseConstructionPublicationJournal:
    return _LocalHttpSequentialResponseConstructionPublicationJournal(
        _guard=_JOURNAL_GUARD,
        kind=kind,
        phase=phase,
        source=source,
        value=value,
        extra=extra,
    )


__all__: tuple[str, ...] = ()
