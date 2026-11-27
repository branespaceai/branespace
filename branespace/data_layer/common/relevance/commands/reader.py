"""Reuse the native current-fact query without widening its public contract."""

from dataclasses import dataclass

from branespace.data_layer.common.relevance.current.phase import _CurrentFactsReader


@dataclass(frozen=True, slots=True)
class _Selectors:
    record: object
    grant: object
    mode: str = "execute"
    material: object = None


def read_command_facts(session, command, *, dialect):
    reader = _CurrentFactsReader(
        session,
        _Selectors(
            command.record,
            None if command.authority_scope is None else command.authority_scope.grant,
        ),
        dialect,
    )
    # Every writer acquires all current raw facts under its original exclusion.
    # Read-phase retention does not become a writer authority cache.
    reader.retention = None
    return reader.read(session._connection)
