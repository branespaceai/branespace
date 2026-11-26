"""Raw saved-catalog facts shared only within one exact admitted host check."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from inspect import getattr_static
from threading import get_ident
from types import FunctionType, MemberDescriptorType

from branespace.app.services.agents.tools.preparation.configuration import (
    _TRANSFER_DISPATCH as configuration_dispatch,
)
from branespace.app.services.agents.tools.preparation.configuration import (
    _PreparedFunctionToolConfiguration,
)
from branespace.app.services.agents.tools.preparation.profile import (
    _INITIAL_READERS as profile_readers,
)
from branespace.app.services.agents.tools.preparation.profile import (
    _TRANSFER_DISPATCH as profile_dispatch,
)
from branespace.app.services.agents.tools.preparation.profile import (
    PreparedFunctionToolProfile,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_observed_runtime_sources,
    _borrow_published_runtime_sources,
)
from branespace.app.services.governance.connections.catalog.authority import (
    _TRANSFER_DISPATCH as authority_dispatch,
)
from branespace.app.services.governance.connections.catalog.authority import (
    RemoteCatalogAuthority,
)
from branespace.app.services.governance.connections.catalog.bindings import (
    _TRANSFER_IMPLEMENTATIONS as remote_methods,
)
from branespace.app.services.governance.connections.catalog.bindings import (
    PreparedRemoteFunctionTool,
)
from branespace.app.services.governance.connections.catalog.client_options import (
    _TRANSFER_DISPATCH as options_dispatch,
)
from branespace.app.services.governance.connections.catalog.client_options import (
    RemoteToolClientOptionsCatalog,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    _TRANSFER_DISPATCH as catalog_dispatch,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscovery,
)
from branespace.kernel.ports.substrate.transactions import (
    CorePromptReadObservation,
    CoreWriterReadObservation,
    TransactionScopeError,
)


def _original_methods(owner, methods):
    return all(
        getattr(getattr(owner, name), "__func__", None) is original
        and getattr(getattr(owner, name), "__self__", None) is owner
        for name, original in methods
    )


def _original_dispatch(owner, expected_type, dispatch):
    if type(owner) is not expected_type:
        return False
    # Method inspection must not invoke a custom, possibly self-restoring lookup.
    lookup = next(
        base.__dict__["__getattribute__"]
        for base in expected_type.__mro__
        if "__getattribute__" in base.__dict__
    )
    plain = tuple.__getattribute__ if issubclass(expected_type, tuple) else object.__getattribute__
    if lookup is not plain or any("__getattr__" in base.__dict__ for base in expected_type.__mro__):
        return False
    for name, descriptor in dispatch:
        if getattr_static(expected_type, name, None) is not descriptor:
            return False
        if isinstance(descriptor, property):
            continue
        actual = getattr(owner, name)
        if (
            type(descriptor) is FunctionType
            and getattr(actual, "__self__", None) is not owner
            or isinstance(descriptor, classmethod)
            and getattr(actual, "__self__", None) is not expected_type
        ):
            return False
        expected = descriptor if type(descriptor) is FunctionType else descriptor.__func__
        if getattr(actual, "__func__", actual) is not expected:
            return False
    return True


# Field inspection is eligibility only. Built-in slot/tuple getters cannot
# execute a supplied property; ordinary dictionary fields have no descriptor.
_TUPLE_FIELD = type(_PreparedFunctionToolConfiguration.lease)
_ABSENT_FIELD = object()


def _plain_fields(owner, names):
    kind = type(owner)
    lookup = next(
        base.__dict__["__getattribute__"]
        for base in kind.__mro__
        if "__getattribute__" in base.__dict__
    )
    plain = tuple.__getattribute__ if issubclass(kind, tuple) else object.__getattribute__
    if lookup is not plain or any("__getattr__" in base.__dict__ for base in kind.__mro__):
        return False
    # Non-slotted dataclasses can leave an inert None default on the class;
    # their live value is an ordinary instance field, not a callback descriptor.
    return all(
        (descriptor := getattr_static(kind, name, _ABSENT_FIELD)) is _ABSENT_FIELD
        or descriptor is None
        or type(descriptor) in (MemberDescriptorType, _TUPLE_FIELD)
        for name in names
    )


def original_profile_configuration(profile, *, consumer_local=False):
    from branespace.app.services.agents.tools.preparation.index import original_generation_lease

    return (
        _original_dispatch(profile, PreparedFunctionToolProfile, profile_dispatch)
        and all(
            PreparedFunctionToolProfile.require_current.__globals__.get(name) is original
            for name, original in profile_readers
        )
        and _plain_fields(
            profile,
            (
                "_configuration",
                "mounted_runtime",
                "agent",
                "record",
                "home",
                "source_roots",
                "projections",
                "image_generation",
                "web_search",
                "_host_tool_services",
                "remote_tools",
            ),
        )
        and (
            not consumer_local
            or _plain_fields(
                profile,
                (
                    "_metadata",
                    "worker_settings",
                    "computer_resource_reference",
                    "_manifests",
                    "owner_thread",
                ),
            )
        )
        and _plain_fields(profile._configuration, ("metadata", "dependency_keys", "lease"))
        and _plain_fields(
            profile.agent, ("generation", "mounted_runtime", "model", "caller_activation")
        )
        and _original_dispatch(
            profile._configuration, _PreparedFunctionToolConfiguration, configuration_dispatch
        )
        and (profile._configuration.cacheable or consumer_local)
        and original_generation_lease(
            profile._configuration, profile.mounted_runtime, profile.agent.generation
        )
    )


def _eligible(owner, boundary, selected, result_release):
    from branespace.app.services.agents.runs.function_tools.execution.currentness import (
        _REVALIDATION_IMPLEMENTATIONS as currentness_methods,
    )
    from branespace.app.services.agents.runs.function_tools.execution.currentness import (
        FunctionToolRunCurrentness,
    )
    from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
        uses_original_invocation_currentness,
    )
    from branespace.app.services.agents.tools.authority.admission import (
        _REVALIDATION_IMPLEMENTATIONS as admission_methods,
    )
    from branespace.app.services.agents.tools.authority.admission import FunctionToolRunAdmission

    live = getattr(boundary, "__self__", None)
    if (
        result_release
        or type(owner) is not FunctionToolRunAdmission
        or owner._requirements is None
        or type(live) is not FunctionToolRunCurrentness
        or not uses_original_invocation_currentness(live)
        or getattr(boundary, "__func__", None) not in tuple(x[1] for x in currentness_methods[:2])
        or not _original_methods(owner, admission_methods)
        or not _original_methods(live, currentness_methods)
        or owner._storage is not live._storage
        or owner._binding is not live._binding
        or owner._execution_facts != live._execution_facts
        or owner._history != live._storage.history
    ):
        return None
    profile = live._profile
    if not original_profile_configuration(profile):
        return None
    tools = tuple(owner._remote_tools[key] for key in selected if key in owner._remote_tools)
    if not tools or any(
        type(tool) is not PreparedRemoteFunctionTool or not _original_methods(tool, remote_methods)
        for tool in tools
    ):
        return None
    # Source construction/loading callbacks retain their original uncached path.
    for tool in tools:
        catalog = tool._catalog
        if (
            not _original_dispatch(catalog, RemoteCatalogDiscovery, catalog_dispatch)
            or not _original_dispatch(
                catalog._authority, RemoteCatalogAuthority, authority_dispatch
            )
            or not _original_dispatch(
                catalog._authority._options, RemoteToolClientOptionsCatalog, options_dispatch
            )
        ):
            return None
        generation = tool._route._runtime_snapshot
        if (
            generation is not profile.agent.generation
            or generation._publication_metadata is None
            or catalog._mounted is not profile.mounted_runtime
            or catalog._provider is not owner._storage.provider
        ):
            return None
    return live, profile, tools


@contextmanager
def binding_observation_transfer(
    owner, boundary, phase, scope, selected, *, result_release, pending_sources=None
):
    eligible = _eligible(owner, boundary, selected, result_release)
    if eligible is None:
        yield None
        return
    live, profile, tools = eligible
    read_proof = None
    if scope is None:
        owner._storage.require_phase(phase, scope=None)
        read_proof = phase.session.observe_prompt_reads()
        if read_proof is None:
            yield None
            owner._storage.require_phase(phase, scope=None)
            return
    transfer = None
    try:
        with ExitStack() as lifetime:
            # Publication facts belong to this admitted phase. Its native and
            # local lifetime guards also cover the immediate pure validators.
            sources = {}
            for tool in tools:
                catalog, generation = tool._catalog, tool._route._runtime_snapshot
                key = id(catalog._mounted), id(generation)
                if key not in sources:
                    inputs = lifetime.enter_context(
                        _borrow_published_runtime_sources(
                            home=catalog._authority._home,
                            plugin_source_roots=catalog._authority._roots,
                            mounted_runtime=catalog._mounted,
                            runtime=generation,
                            storage_session=phase.session,
                            transaction_scope=scope,
                        )
                    )
                    if inputs is None:
                        lifetime.close()
                        yield None
                        return
                    if pending_sources is not None:
                        inputs = pending_sources.wrap(catalog, generation, inputs, lifetime)
                    elif getattr(owner, "_prompt_observations", None) is not None:
                        runtime = lifetime.enter_context(
                            _borrow_observed_runtime_sources(
                                home=catalog._authority._home,
                                plugin_source_roots=catalog._authority._roots,
                                mounted_runtime=catalog._mounted,
                                runtime=generation,
                                include_source_inputs=False,
                            )
                        )
                        inputs = _InvocationPublicSources(
                            catalog, generation, inputs, runtime, phase
                        )
                    sources[key] = inputs
            transfer = _BindingObservationTransfer(
                owner,
                live,
                profile,
                tools,
                phase,
                scope,
                selected,
                source_inputs=sources,
                read_proof=read_proof,
            )
            yield transfer
            transfer.require_native()
        # Closing the source lifetime must not alter this owner either.
        transfer.require_native()
    finally:
        if transfer is not None:
            transfer.close()


@dataclass(frozen=True, slots=True)
class _InvocationPublicSources:
    """Lend a source namespace only inside its existing admitted host phase."""

    catalog: object
    generation: object
    inputs: tuple
    runtime: object
    phase: object

    @contextmanager
    def observe(self, owner, generation, storage, scope):
        if (
            owner is not self.catalog
            or generation is not self.generation
            or storage is not self.phase.session
            or scope is not self.phase.scope
        ):
            raise ValueError("tool_invocation_source_owner_changed")
        self.runtime.require_current()
        checkpoint = storage.transactions.phase_checkpoint(scope)
        changes = storage.preparation_changes.read(
            cursor=self.runtime.cursor, runtime_only=True, scope=scope
        )
        with self.runtime.namespace_observation(changes) as namespace:
            yield self.inputs, namespace
        storage.transactions.require_phase_unchanged(scope, checkpoint)
        self.runtime.require_current()


class _BindingObservationTransfer:
    def __init__(
        self,
        owner,
        live,
        profile,
        tools,
        phase,
        scope,
        selected,
        *,
        source_inputs=None,
        read_proof=None,
    ):
        self.owner, self.live, self.profile, self.tools = owner, live, profile, tools
        self.phase, self.scope, self.selected = phase, scope, selected
        self.session, self.transactions = phase.session, phase.session.transactions
        self.thread, self.closed, self.retired = get_ident(), False, False
        self.history, self.storage, self.binding = owner._history, owner._storage, owner._binding
        self.provider = self.storage.provider
        self.pins = tuple(
            (
                tool,
                tool.binding,
                tool._catalog,
                tool._route,
                tool._route._runtime_snapshot,
                tool._route._runtime_snapshot._publication_metadata,
                tool._readiness_revision,
                tool._catalog._authority,
                tool._catalog._authority._options,
                tool._catalog._mounted,
                tool._catalog._provider,
                tool._catalog._authority._home,
                tool._catalog._authority._roots,
            )
            for tool in tools
        )
        self.provider_binding = None
        self.source_inputs = {} if source_inputs is None else dict(source_inputs)
        self.acquired, self.fresh = _BindingObservationValues(self), _BindingObservationValues(self)
        self.require_current()
        self.checkpoint = self.transactions.phase_checkpoint(scope)
        self.before = self._observe() if read_proof is None else read_proof
        self._require_observation(self.before)
        self.require_native()

    def _require_observation(self, observation):
        expected = CorePromptReadObservation if self.scope is None else CoreWriterReadObservation
        if type(observation) is not expected:
            raise TransactionScopeError("MCP binding observation is unavailable.")
        observation.__post_init__()
        if observation.history != self.history:
            raise TransactionScopeError("MCP binding observation changed its history.")

    def _observe(self):
        return (
            self.session.observe_prompt_reads()
            if self.scope is None
            else self.session.observe_core_writer_reads(scope=self.scope)
        )

    def require_current(self):
        if (
            self.closed
            or get_ident() != self.thread
            or self.owner._closed
            or self.owner._owner_thread != self.thread
            or not self.owner._checking
            or self.storage.provider is not self.provider
            or self.owner._storage is not self.storage
            or self.live._storage is not self.storage
            or self.owner._history != self.history
            or self.storage.history != self.history
            or self.owner._binding is not self.binding
            or self.live._binding is not self.binding
            or self.live._profile is not self.profile
            or self.phase.session is not self.session
            or self.phase.scope is not self.scope
            or self.session.transactions is not self.transactions
        ):
            raise TransactionScopeError("MCP binding observation changed its original owner.")
        self.storage.require_phase(self.phase, scope=self.scope)
        self.live._check()
        self.profile._require_configuration_identity()
        for (
            tool,
            binding,
            catalog,
            route,
            runtime,
            publication,
            readiness,
            authority,
            options,
            mounted,
            provider,
            home,
            roots,
        ) in self.pins:
            if (
                tool.binding is not binding
                or tool._catalog is not catalog
                or tool._route is not route
                or catalog._authority is not authority
                or authority._options is not options
                or catalog._mounted is not mounted
                or catalog._provider is not provider
                or authority._home != home
                or authority._roots != roots
                or tool._readiness_revision != readiness
                or catalog._closed.is_set()
                or catalog._authority._closed
                or route._runtime_snapshot is not runtime
                or runtime._publication_metadata is not publication
                or catalog._mounted.loading_result_for_host(
                    app_home=catalog._authority._home, source_roots=catalog._authority._roots
                )
                is not runtime
            ):
                raise TransactionScopeError("MCP binding observation changed its source owner.")
            tool._require_route_current()

    def require_native(self):
        self.require_current()
        self.transactions.require_phase_unchanged(self.scope, self.checkpoint)

    def for_leaf(self):
        self.require_native()
        if self.retired:
            return self.fresh
        current = self._observe()
        self._require_observation(current)
        self.require_native()
        if current.revision != self.before.revision:
            raise TransactionScopeError("MCP binding observation changed its storage revision.")
        if current != self.before:
            # A valid concurrent change invalidates these facts, not the sealed
            # invocation. The original second check decides present authority.
            self.retired = True
            self.acquired.clear()
            return self.fresh
        return self.acquired

    def close(self):
        self.closed = True
        self.acquired.close()
        self.fresh.close()
        self.source_inputs.clear()


class _BindingObservationValues(dict):
    """Raw metadata plus the exact live owner of its admitted source observation."""

    def __init__(self, transfer):
        super().__init__()
        self.transfer = transfer

    def close(self):
        self.clear()
        self.transfer = None


def borrowed_source_inputs(observations, catalog):
    if type(observations) is not _BindingObservationValues:
        return None
    transfer = observations.transfer
    if transfer is None:
        raise TransactionScopeError("MCP source inputs outlived their publication fence.")
    # This private lookup releases no authority or provider data. The enclosing
    # transfer and actual source callback still own their native checks.
    transfer.require_current()
    tools = tuple(tool for tool in transfer.tools if tool._catalog is catalog)
    if not tools:
        raise TransactionScopeError("MCP source inputs belong to another catalog.")
    generation = tools[0]._route._runtime_snapshot
    return transfer.source_inputs.get((id(catalog._mounted), id(generation)))


def provider_binding_request(observations, tool):
    """Only the selected provider entry may carry its exact endpoint through prefix readback."""
    if type(observations) is not _BindingObservationValues or observations.transfer is None:
        return None
    transfer = observations.transfer
    request = transfer.provider_binding
    if request is None or request.tool is not tool or tool not in transfer.tools:
        return None
    transfer.require_current()
    return request


def enclosing_model_grant_check(observations, live, phase):
    from .grants import original_grant_validators

    if type(observations) is not _BindingObservationValues:
        return False
    transfer = observations.transfer
    if (
        transfer is None
        or observations is not transfer.acquired
        or transfer.closed
        or transfer.retired
        or transfer.live is not live
        or transfer.phase is not phase
        or not transfer.owner._checking
        or transfer.owner._execution_facts != live._execution_facts
        or not original_grant_validators(transfer.owner)
    ):
        return False
    transfer.require_native()
    return True


def borrowed_prompt_observations(observations):
    if type(observations) is not _BindingObservationValues:
        return None
    transfer = observations.transfer
    transfer.require_current()
    # Only a live invocation lends this owner. Review/approval waits never keep
    # a catalog derivation, including fresh observations made while waiting.
    return transfer.owner._prompt_observations


def discard_admission_observations(owner, *, close=False, changed_domains=None):
    options = {} if changed_domains is None else {"changed_domains": changed_domains}
    observed = getattr(owner, "_prompt_observations", None)
    if observed is not None:
        observed.close() if close else observed.discard_prompt_facts(**options)
    history = getattr(owner, "_history_observations", None)
    if history is not None and history is not observed:
        history.discard_prompt_facts(**options)


def _capture_currentness_implementations(currentness_type):
    return tuple(
        (name, getattr(currentness_type, name))
        for name in (
            "read_current_boundary",
            "read_settlement_boundary",
            "read_initial_boundary",
            "_boundary",
            "_read_boundary",
            "_read_composition",
            "_require_composition_binding",
            "_require_profile_configuration",
            "_rows",
            "_require_model_grants",
        )
    )
