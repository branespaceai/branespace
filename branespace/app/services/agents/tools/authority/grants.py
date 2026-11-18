"""Exact raw grant sets at existing authority checkpoints, with scalar fallback."""

from dataclasses import asdict, fields

from branespace.app.services.agents.tools.authority.execution_facts import FunctionToolGrantFacts
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    scoped_authority_scope_digest,
)
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError

_GRANT_FIELDS = tuple(field.name for field in fields(ScopedPermissionGrant))


def read_current_grant_set(store, grants):
    """Storage providers may implement set acquisition without replacing policy."""
    grants = tuple(grants)
    unique = tuple(dict.fromkeys(grants))
    acquire = getattr(store, "get_current_set_with_event_revisions", None)
    result = (acquire(grants=unique) if callable(acquire) else tuple(
        store.get_current_with_event_revision(**asdict(grant)) for grant in unique
    ))
    if type(result) is not tuple or len(result) != len(unique):
        raise ScopedPermissionGrantReadError("Scoped grant set is incomplete.")
    for grant, pair in zip(unique, result, strict=True):
        if type(pair) is not tuple or len(pair) != 2:
            raise ScopedPermissionGrantReadError("Scoped grant set is invalid.")
        record, revision = pair
        if record is None and revision is None:
            continue
        if (type(record) is not ScopedPermissionGrantRecord
                or any(getattr(record, name) != getattr(grant, name) for name in _GRANT_FIELDS)
                or type(revision) is not int or not 0 < revision < 2**63):
            raise ScopedPermissionGrantReadError("Scoped grant set has inconsistent evidence.")
    if unique == grants:
        return result
    indexed = dict(zip(unique, result, strict=True))
    return tuple(indexed[grant] for grant in grants)


def _selectors(caller, requirements):
    return tuple(ScopedPermissionGrant(
        caller_plugin_id=caller, capability_name=capability, risk_class=risk,
        authority_scope_schema_id=facts.schema_id, authority_scope_digest=facts.digest,
    ) for capability, risk, facts in requirements)


def read_model_grants(store, facts):
    return read_current_grant_set(store, _selectors(facts.caller_plugin_id, (
        ("model.infer", RiskClass.HIGH, facts.model_scope),
        ("model.infer", RiskClass.HIGH, facts.context_scope),
    )))


def require_grant_set(owner, phase, requirements):
    from .admission import _GRANT_FACT_CHECK

    check = owner._require_grant_facts
    if (getattr(check, "__func__", None) is not _GRANT_FACT_CHECK
            or getattr(check, "__self__", None) is not owner):
        for capability, risk, facts in requirements:
            check(phase, capability, risk, facts)
        return
    records = read_current_grant_set(phase.session.scoped_permissions, _selectors(
        owner._execution_facts.caller_plugin_id, requirements,
    ))
    for (capability, risk, facts), current in zip(requirements, records, strict=True):
        check(phase, capability, risk, facts, _current=current)


def require_grant_scope_pairs(owner, phase, requirements):
    from .admission import _GRANT_SCOPE_CHECK

    check = owner._require_grant
    if (getattr(check, "__func__", None) is not _GRANT_SCOPE_CHECK
            or getattr(check, "__self__", None) is not owner):
        for capability, risk, scope in requirements:
            check(phase, capability, risk, scope.schema_id, scope.payload)
        return
    require_grant_set(owner, phase, tuple(
        (capability, risk, FunctionToolGrantFacts(
            scope.schema_id, scoped_authority_scope_digest(scope.payload),
            canonical_json_bytes(scope.payload),
        )) for capability, risk, scope in requirements
    ))
