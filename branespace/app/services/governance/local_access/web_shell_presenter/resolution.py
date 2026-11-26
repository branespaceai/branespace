"""Read-only presenter resolution without holding local custody across database I/O."""

from datetime import timedelta


def original_snapshot_resolution(registry):
    """Only the fixed Core reader may borrow a consent snapshot or writer."""
    from branespace.app.services.agents.tools.authority.binding_observation import (
        _original_dispatch,
    )
    from branespace.app.services.governance.local_access.browser_bindings.authority_gate import (
        _CANONICAL_SNAPSHOT_ALLOWS,
        BrowserBindingAuthorityGate,
    )

    from .registry import _SNAPSHOT_DISPATCH, InMemoryWebShellPresenterRegistry, _default_utc_now

    if (
        not _original_dispatch(registry, InMemoryWebShellPresenterRegistry, _SNAPSHOT_DISPATCH)
        or registry._utc_now is not _default_utc_now
    ):
        return False
    if registry._binding_authority_validator is None:
        return True
    reader = registry._binding_snapshot_validator
    gate = getattr(reader, "__self__", None)
    return (
        type(gate) is BrowserBindingAuthorityGate
        and gate._history is not None
        and getattr(reader, "__func__", None) is _CANONICAL_SNAPSHOT_ALLOWS
        and type(gate).allows_in_storage is _CANONICAL_SNAPSHOT_ALLOWS
    )


def resolve_binding(
    registry,
    *,
    presenter_session_id,
    shell_origin,
    actor_id,
    authority_scope,
    host_generation_id,
    minimum_expiry,
    minimum_remaining_seconds=None,
    follow_successors=False,
    preliminary=False,
    storage_session=None,
):
    """Join a fresh binding read to the same still-live local presenter.

    A caller may already own storage. Keeping the registry lock while another
    caller waits for storage would invert that order. Capture no key or durable
    authority here: validate outside the lock, then recheck local identity and
    expiry under it. A replaced/retired presenter never inherits this read.
    Proof consumption and its serialized CAS retain their existing owner.
    """
    with registry._lock:
        now = registry._utc_snapshot()
        visited = set()
        candidate = presenter_session_id
        record = None
        while candidate not in visited:
            visited.add(candidate)
            record = registry._live_record(candidate, now=now)
            if record is not None or not follow_successors:
                break
            candidate = registry._successors.get(candidate)
            if candidate is None:
                break
        if record is None:
            return None
        binding = record.binding
        if (
            binding.shell_origin,
            binding.actor_id,
            binding.authority_scope,
            binding.host_generation_id,
        ) != (
            shell_origin,
            actor_id,
            authority_scope,
            host_generation_id,
        ):
            return None
    if not registry._presenter_authority_is_active(
        binding,
        preliminary=preliminary,
        storage_session=storage_session,
    ):
        return None
    with registry._lock:
        now = registry._utc_snapshot()
        if registry._live_record(candidate, now=now) is not record or record.binding is not binding:
            return None
        if minimum_remaining_seconds is not None:
            threshold = now + timedelta(seconds=minimum_remaining_seconds)
            if minimum_expiry is not None:
                threshold = max(threshold, minimum_expiry)
            if record.expires_at <= threshold:
                return None
        elif minimum_expiry is not None and record.expires_at < minimum_expiry:
            return None
        return binding
