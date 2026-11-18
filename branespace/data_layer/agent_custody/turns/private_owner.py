"""The native personal-turn ownership predicate, independent of SQL acquisition."""

from sys import modules
from types import FunctionType

from branespace.data_layer.transactions.observations import (
    graph_reader_implementations,
    native_readers_match,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnValidationError
from branespace.kernel.domain.governance.identity import ResourceOwnership


def require_turn_ownership(record, owner, ownership):
    if (
        type(ownership) is not ResourceOwnership
        or ownership.resource_id != record.conversation_id
        or (ownership.principal_id, ownership.private_space_id)
        != (owner.principal_id, owner.private_space_id)
    ):
        raise AgentSessionTurnValidationError("Personal turn has no canonical private owner.")


def private_session_reader_implementations(metadata_type, ownership_type, identity_type):
    """Capture native read/validation programs once, never walk them on a hit."""
    from branespace.kernel.domain.agents.sessions import session_turns
    from branespace.kernel.domain.governance import identity
    from branespace.kernel.services.branes import identity_facts

    implementations = graph_reader_implementations(metadata_type, ownership_type, identity_type)
    bindings, seen = [], set()

    def capture(namespace, name, value):
        key = id(namespace), name
        if key not in seen:
            seen.add(key)
            bindings.append((namespace, name, value))

    for module in (modules[__name__], modules[metadata_type.__module__],
                   modules[ownership_type.__module__], modules[identity_type.__module__],
                   session_turns, identity, identity_facts):
        namespace = vars(module)
        for name, value in tuple(namespace.items()):
            if callable(value) or name in (
                '_PRIVATE_SESSION_SELECT', '_PRIVATE_SELECT', '_OWNERSHIP_PREDICATE',
                'SELECT_PRIVATE_SESSION', 'OWNERSHIP', '_FACT_QUERY', '_FACT_COLUMNS',
            ):
                capture(namespace, name, value)
            if isinstance(value, type) and value.__module__.startswith('branespace.'):
                members = vars(value)
                for name, member in members.items():
                    if type(member) in (FunctionType, staticmethod, classmethod):
                        capture(members, name, member)
    return implementations, tuple(bindings)


def private_session_readers_current(store, configuration):
    """Customized metadata or authority readers retain ordinary dispatch."""
    implementations, bindings = configuration
    ownership = store._ownership
    local_identity = ownership._local_identity
    owners = (store, ownership) if local_identity is None else (store, ownership, local_identity)
    return not (
        any(cls.__getattribute__ is not object.__getattribute__ for cls, _ in implementations)
        or not native_readers_match(owners, implementations[:len(owners)], store._connection)
        or ownership._transactions is not store._transactions
        or local_identity is not None and local_identity._transactions is not store._transactions
        or any(namespace.get(name) is not value for namespace, name, value in bindings)
    )
