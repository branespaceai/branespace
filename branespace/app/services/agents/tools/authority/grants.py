"""Exact raw grant sets at existing authority checkpoints, with scalar fallback."""

from dataclasses import asdict
from threading import get_ident

from branespace.app.services.agents.tools.authority.execution_facts import FunctionToolGrantFacts
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    scoped_authority_scope_digest,
)
from branespace.kernel.ports.governance.permissions import (
    validate_current_grant_records,
)


def read_current_grant_set(store, grants):
    """Storage providers may implement set acquisition without replacing policy."""
    grants = tuple(grants)
    unique = tuple(dict.fromkeys(grants))
    acquire = getattr(store, "get_current_set_with_event_revisions", None)
    result = (
        acquire(grants=unique)
        if callable(acquire)
        else tuple(store.get_current_with_event_revision(**asdict(grant)) for grant in unique)
    )
    validate_current_grant_records(unique, result)
    if unique == grants:
        return result
    indexed = dict(zip(unique, result, strict=True))
    return tuple(indexed[grant] for grant in grants)


def _selectors(caller, requirements):
    return tuple(
        ScopedPermissionGrant(
            caller_plugin_id=caller,
            capability_name=capability,
            risk_class=risk,
            authority_scope_schema_id=facts.schema_id,
            authority_scope_digest=facts.digest,
        )
        for capability, risk, facts in requirements
    )


def model_grant_selectors(facts, *, risk_class=RiskClass.HIGH):
    return _selectors(
        facts.caller_plugin_id,
        (
            ("model.infer", risk_class, facts.model_scope),
            ("model.infer", risk_class, facts.context_scope),
        ),
    )


def read_model_grants(store, facts):
    return read_current_grant_set(store, model_grant_selectors(facts))


NATIVE_GRANT_ROLES = (("image_generation", "image.generate"), ("web_search", "web.search"))


def optional_role_grants(profile, caller):
    """Inspect only original, inert role fields before the first grant validator runs."""
    from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
        ImageGenerationAuthorityScope,
        PreparedSequentialNativeTool,
        WebSearchAuthorityScope,
    )
    from branespace.app.services.agents.tools.authority.binding_observation import _plain_fields

    if not _plain_fields(profile, tuple(name for name, _ in NATIVE_GRANT_ROLES)):
        return None
    result = []
    for (name, capability), scope_type in zip(
        NATIVE_GRANT_ROLES,
        (ImageGenerationAuthorityScope, WebSearchAuthorityScope),
        strict=True,
    ):
        role = getattr(profile, name)
        if role is None:
            continue
        if type(role) is not PreparedSequentialNativeTool or not _plain_fields(
            role, ("authority_scope",)
        ):
            return None
        scope = role.authority_scope
        if type(scope) is not scope_type:
            return None
        result.append(
            (
                ScopedPermissionGrant(
                    caller, capability, RiskClass.HIGH, scope.schema_id, scope.digest
                ),
                scope,
            )
        )
    return tuple(result)


def require_grant_set(owner, phase, requirements):
    from .admission import _GRANT_FACT_CHECK

    check = owner._require_grant_facts
    if (
        getattr(check, "__func__", None) is not _GRANT_FACT_CHECK
        or getattr(check, "__self__", None) is not owner
    ):
        for capability, risk, facts in requirements:
            check(phase, capability, risk, facts)
        return
    records = read_current_grant_set(
        phase.session.scoped_permissions,
        _selectors(
            owner._execution_facts.caller_plugin_id,
            requirements,
        ),
    )
    for (capability, risk, facts), current in zip(requirements, records, strict=True):
        check(phase, capability, risk, facts, _current=current)


def require_grant_scope_pairs(owner, phase, requirements):
    from .admission import _GRANT_SCOPE_CHECK

    check = owner._require_grant
    if (
        getattr(check, "__func__", None) is not _GRANT_SCOPE_CHECK
        or getattr(check, "__self__", None) is not owner
    ):
        for capability, risk, scope in requirements:
            check(phase, capability, risk, scope.schema_id, scope.payload)
        return
    require_grant_set(owner, phase, scope_grant_requirements(requirements))


def scope_grant_requirements(requirements):
    return tuple(
        (
            capability,
            risk,
            FunctionToolGrantFacts(
                scope.schema_id,
                scoped_authority_scope_digest(scope.payload),
                canonical_json_bytes(scope.payload),
            ),
        )
        for capability, risk, scope in requirements
    )


def model_release_grant_selectors(self, source_binding_digests):
    """Exact immutable query coordinates; this performs no current admission."""
    from .admission import FunctionToolAdmissionError

    if (
        self._closed
        or self._checking
        or get_ident() != self._owner_thread
        or self._requirements is None
        or type(source_binding_digests) is not tuple
        or len(source_binding_digests) > len(self._bindings.bindings)
        or any(type(item) is not str for item in source_binding_digests)
        or len(set(source_binding_digests)) != len(source_binding_digests)
        or not set(source_binding_digests) <= {item.digest for item in self._bindings.bindings}
    ):
        raise FunctionToolAdmissionError("tool_result_source_binding_invalid")
    caller = self._execution_facts.caller_plugin_id
    selectors = list(model_grant_selectors(self._execution_facts))
    for binding, use, leaf in zip(
        self._bindings.bindings, self._use_scopes, self._leaf_scopes, strict=True
    ):
        if binding.digest in source_binding_digests:
            selectors.extend(
                (
                    ScopedPermissionGrant(
                        caller,
                        "agent.run.tool_use",
                        RiskClass.CRITICAL,
                        use.schema_id,
                        use.digest,
                    ),
                    ScopedPermissionGrant(
                        caller,
                        binding.payload["capability_name"],
                        RiskClass(binding.payload["effective_policy"]["risk_floor"]),
                        leaf.schema_id,
                        leaf.digest,
                    ),
                )
            )
    return tuple(dict.fromkeys(selectors))


def original_grant_validators(owner):
    from .admission import _GROUP_GRANT_METHODS, FunctionToolRunAdmission

    return type(owner) is FunctionToolRunAdmission and all(
        getattr(getattr(owner, name), "__func__", None) is method and name not in vars(owner)
        for name, method in _GROUP_GRANT_METHODS
    )
