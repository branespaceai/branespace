"""Original adapter readers for fixed facts in a live projection read phase."""

from importlib import import_module
from inspect import getattr_static

from branespace.data_layer.common.transactions.observations import (
    graph_reader_implementations,
    native_readers_match,
)

_FIELDS = ("lifecycle", "settings", "scoped_permissions", "relevance_projections", "connections")


def planning_reader_implementations(dialect):
    """Capture concrete reader programs at adapter import, never session facts."""
    prefix, module = {
        "sqlite": ("SQLite", "sqlite.agents.conversation_turns.composition"),
        "postgresql": ("PostgreSQL", "postgresql.agents.composition.session"),
        "oracle": ("Oracle", "oracle.agents.composition.session"),
    }[dialect]
    namespace = vars(import_module("branespace.data_layer." + module))
    classes = tuple(
        namespace[prefix + suffix]
        for suffix in (
            "PluginLifecycleStore",
            "PluginSettingsStore",
            "ScopedPermissionGrantStore",
            "RelevanceHostProjectionCoordinationStore",
            "ConnectionStore",
        )
    )
    session_type = namespace[prefix + "ConversationSession"]
    return (
        session_type,
        graph_reader_implementations(*classes),
        getattr_static(session_type, "projection_planning_fixed_facts"),
    )


def original_planning_readers(session, implementations):
    """Decline custom lookup/readers before invoking any of their descriptors."""
    if implementations is None:
        return False
    session_type, readers, method = implementations
    if (
        type(session) is not session_type
        or session_type.__getattribute__ is not object.__getattribute__
        or getattr_static(session_type, "__getattr__", None) is not None
    ):
        return False
    fields = object.__getattribute__(session, "__dict__")
    if (
        getattr_static(session_type, "projection_planning_fixed_facts", None) is not method
        or "projection_planning_fixed_facts" in fields
    ):
        return False
    owners = []
    for name, (cls, methods) in zip(_FIELDS, readers, strict=True):
        owner = fields.get(name)
        if (
            getattr_static(session, name, None) is not owner
            or type(owner) is not cls
            or cls.__getattribute__ is not object.__getattribute__
            or getattr_static(cls, "__getattr__", None) is not None
        ):
            return False
        instance = object.__getattribute__(owner, "__dict__")
        if any(
            getattr_static(cls, key, None) is not value or key in instance for key, value in methods
        ):
            return False
        owners.append(owner)
    return native_readers_match(owners, readers, fields["_connection"])


def acquire_owned_planning_fixed(session, request, *, dialect, implementations, scope=None):
    """Compose fixed inputs inside the original selected phase; never acquire a lease."""
    from branespace.data_layer.common.transactions.phase import (
        owned_storage_phase,
        require_observation,
    )
    from branespace.kernel.ports.relevance.planning_current import ProjectionPlanningCurrentRequest
    from branespace.kernel.ports.substrate.transactions import TransactionScopeError

    from .read import _acquire_fixed

    if not original_planning_readers(session, implementations):
        return NotImplemented
    if type(request) is not ProjectionPlanningCurrentRequest or request.messages is not None:
        raise ValueError("Owned planning requires its exact fixed selectors.")
    request.__post_init__()
    phase = owned_storage_phase(session.transactions, scope)
    if phase is None or phase.session is not session:
        raise TransactionScopeError("Planning facts require their admitted phase owner.")
    phase.require_scope(scope)
    revision, history = session._expected_revision, session._expected_history
    # The existing admission profile may pin history without an artifact revision.
    identity = (
        revision.identity
        if revision is not None
        else history.identity
        if history is not None
        else None
    )
    if identity is None:
        return NotImplemented
    require_observation(phase.observation, identity=identity, revision=revision, history=history)
    if phase.observation.history != request.history:
        raise TransactionScopeError("Planning facts belong to another selected history.")
    checkpoint = phase.checkpoint(scope)
    fixed = _acquire_fixed(session, request, dialect=dialect)
    phase.require_unchanged(scope, checkpoint)
    session._require_read_participants()
    if scope is not None:
        session.require_participants(scope)
    return fixed
