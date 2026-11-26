"""One pending-review fact program inside each existing approval observation.

Publication, refresh and a human decision remain independent observations.
The original history and grant validators consume rows from this observation.
Only the public-MCP path additionally lends its source namespace.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from types import MethodType

from branespace.app.services.agents.tools.authority.binding_observation import (
    _eligible,
    _original_dispatch,
    _plain_fields,
    original_profile_configuration,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_observed_runtime_sources,
)
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant


def _capture(owner, pending):
    from branespace.app.services.agents.runs.function_tools.execution import currentness
    from branespace.app.services.governance.connections.catalog.bindings import (
        _public_context_original,
    )

    from .admission import (
        _PENDING_FACTS_DISPATCH as admission_dispatch,
    )
    from .admission import FunctionToolRunAdmission
    from .operation_approval import (
        _PENDING_FACTS_DISPATCH as review_dispatch,
    )
    from .operation_approval import FunctionToolOperationApprovals

    if not _original_dispatch(owner, FunctionToolOperationApprovals, review_dispatch):
        return None
    if not _plain_fields(owner, ("_admission", "_journal", "_custody")):
        return None
    admission = owner._admission
    if not _original_dispatch(admission, FunctionToolRunAdmission, admission_dispatch):
        return None
    if not _plain_fields(
        admission,
        (
            "_read_current_boundary",
            "_storage",
            "_remote_tools",
            "_binding",
            "_bindings",
            "_history",
            "_execution_facts",
            "_use_scopes",
            "_leaf_scopes",
            "_remote_presenter",
            "_job_id",
        ),
    ):
        return None
    boundary = admission._read_current_boundary
    if type(boundary) is not MethodType:
        return None
    live = boundary.__self__
    if boundary.__func__ not in tuple(
        method for _, method in currentness._REVALIDATION_IMPLEMENTATIONS[:2]
    ) or not _original_dispatch(
        live,
        currentness.FunctionToolRunCurrentness,
        (
            *currentness._REVALIDATION_IMPLEMENTATIONS,
            *currentness._INVOCATION_IMPLEMENTATIONS,
        ),
    ):
        return None
    value = pending.review.approval.payload
    selected = (value["saved_profile_tool_binding_digest"],)
    if pending.review.approval.remembered or admission._remote_presenter is not None:
        return None
    from branespace.app.services.governance.connections.catalog.bindings import (
        PreparedRemoteFunctionTool,
    )

    profile = live._profile
    tool = admission._remote_tools.get(selected[0])
    if (
        type(tool) is not PreparedRemoteFunctionTool
        or not _plain_fields(tool, ("binding",))
        or not original_profile_configuration(profile, consumer_local=True)
        or admission._storage is not live._storage
        or admission._binding is not live._binding
        or admission._execution_facts != live._execution_facts
        or admission._history != live._storage.history
    ):
        return None
    tools = (tool,)
    # Copy inert cursor coordinates only. The original lease and runtime
    # validators still check generation/currentness in their original order.
    profile_cursor = profile._configuration.lease._publication_cursor
    publication = profile.agent.generation._publication_metadata
    if type(profile_cursor) is not ProfilePreparationChangeCursor or publication is None:
        return None
    index = next(
        (
            index
            for index, binding in enumerate(admission._bindings.bindings)
            if binding.digest == selected[0] and binding == tool.binding
        ),
        None,
    )
    if index is None:
        return None
    facts = admission._execution_facts
    requirements = (
        ("model.infer", RiskClass.HIGH, facts.model_scope),
        ("model.infer", RiskClass.HIGH, facts.context_scope),
        ("agent.run.tool_use", RiskClass.CRITICAL, admission._use_scopes[index]),
        (
            tools[0].binding.payload["capability_name"],
            RiskClass(tools[0].binding.payload["effective_policy"]["risk_floor"]),
            admission._leaf_scopes[index],
        ),
    )
    grants = tuple(
        ScopedPermissionGrant(
            caller_plugin_id=facts.caller_plugin_id,
            capability_name=capability,
            risk_class=risk,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
        )
        for capability, risk, scope in requirements
    )
    from .grants import optional_role_grants

    native = optional_role_grants(profile, facts.caller_plugin_id)
    if native is None:
        return None
    grants = tuple(dict.fromkeys((*grants, *(selector for selector, _ in native))))
    public = (
        _public_context_original(live, live._selected, frozenset(selected))
        and _eligible(admission, boundary, selected, False) is not None
    )
    return profile, tools, profile_cursor, publication.cursor, grants, public


@contextmanager
def pending_review_inputs(owner, pending, phase, scope):
    captured = _capture(owner, pending)
    if captured is None:
        yield None
        return
    acquire = getattr(phase.session, "pending_tool_approval_inputs", None)
    if not callable(acquire):
        yield None
        return
    profile, tools, profile_cursor, runtime_cursor, grants, public = captured
    context = acquire(
        scope=scope,
        job_id=owner._admission._job_id,
        run_id=owner._journal._run_id,
        profile_cursor=profile_cursor,
        runtime_cursor=runtime_cursor,
        grants=grants,
    )
    if context is NotImplemented:
        yield None
        return
    with context as program:
        if program is None:
            yield None
            return
        yield _PendingPublicPlan(profile, tools, phase, program) if public else None
        # A late descriptor replacement does not retroactively select fallback
        # after raw acquisition; it refuses this still-provisional observation.
        current = _capture(owner, pending)
        if (
            current is None
            or current[0] is not profile
            or current[2:] != captured[2:]
            or len(current[1]) != len(tools)
            or any(a is not b for a, b in zip(current[1], tools, strict=True))
        ):
            raise ValueError("tool_operation_review_readers_changed")
        program.require()


@dataclass(frozen=True, slots=True)
class _PendingPublicPlan:
    profile: object
    tools: tuple
    phase: object
    program: object

    def require(self):
        self.program.require()
        if self.phase.session is not self.program.session:
            raise ValueError("tool_operation_review_source_owner_changed")

    def wrap(self, catalog, generation, inputs, lifetime):
        self.require()
        if not any(
            tool._catalog is catalog and tool._route._runtime_snapshot is generation
            for tool in self.tools
        ):
            raise ValueError("tool_operation_review_source_changed")
        runtime = lifetime.enter_context(
            _borrow_observed_runtime_sources(
                home=catalog._authority._home,
                plugin_source_roots=catalog._authority._roots,
                mounted_runtime=catalog._mounted,
                runtime=generation,
                include_source_inputs=False,
            )
        )
        return _PendingPublicSources(self, catalog, generation, inputs, runtime)


@dataclass(frozen=True, slots=True)
class _PendingPublicSources:
    plan: _PendingPublicPlan
    catalog: object
    generation: object
    inputs: tuple
    runtime: object

    @contextmanager
    def observe(self, owner, generation, storage, scope):
        self.plan.require()
        if (
            owner is not self.catalog
            or generation is not self.generation
            or storage is not self.plan.phase.session
            or scope is not self.plan.phase.scope
        ):
            raise ValueError("tool_operation_review_source_owner_changed")
        # The existing frontier reader and namespace validator still run here.
        # Its raw rows may be part of this exact pending phase's finite inputs.
        changes = storage.preparation_changes.read(
            cursor=self.runtime.cursor, runtime_only=True, scope=scope
        )
        with self.runtime.namespace_observation(changes) as namespace:
            yield self.inputs, namespace
        self.plan.require()
        self.runtime.require_current()
