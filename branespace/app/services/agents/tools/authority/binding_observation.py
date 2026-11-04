"""Raw saved-catalog facts shared only within one exact admitted host check."""

from contextlib import ExitStack, contextmanager
from threading import get_ident
from types import FunctionType

from branespace.app.services.agents.tools.preparation.configuration import (
    _TRANSFER_DISPATCH as configuration_dispatch,
)
from branespace.app.services.agents.tools.preparation.configuration import (
    _PreparedFunctionToolConfiguration,
)
from branespace.app.services.agents.tools.preparation.profile import (
    _TRANSFER_DISPATCH as profile_dispatch,
)
from branespace.app.services.agents.tools.preparation.profile import (
    PreparedFunctionToolProfile,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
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
    CoreWriterReadObservation,
    TransactionScopeError,
)


def _original_methods(owner, methods):
    return all(getattr(getattr(owner, name), "__func__", None) is original
               and getattr(getattr(owner, name), "__self__", None) is owner
               for name, original in methods)



def _original_dispatch(owner, expected_type, dispatch):
    if type(owner) is not expected_type:
        return False
    for name, descriptor in dispatch:
        if expected_type.__dict__.get(name) is not descriptor:
            return False
        if isinstance(descriptor, property):
            continue
        actual = getattr(owner, name)
        if (type(descriptor) is FunctionType and getattr(actual, "__self__", None) is not owner
                or isinstance(descriptor, classmethod)
                and getattr(actual, "__self__", None) is not expected_type):
            return False
        expected = descriptor if type(descriptor) is FunctionType else descriptor.__func__
        if getattr(actual, "__func__", actual) is not expected:
            return False
    return True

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
        result_release or type(owner) is not FunctionToolRunAdmission
        or owner._requirements is None or type(live) is not FunctionToolRunCurrentness
        or not uses_original_invocation_currentness(live)
        or getattr(boundary, "__func__", None) not in tuple(x[1] for x in currentness_methods[:2])
        or not _original_methods(owner, admission_methods)
        or not _original_methods(live, currentness_methods)
        or owner._storage is not live._storage or owner._binding is not live._binding
        or owner._execution_facts != live._execution_facts
        or owner._history != live._storage.history
    ):
        return None
    profile = live._profile
    if (not _original_dispatch(profile, PreparedFunctionToolProfile, profile_dispatch)
            or not _original_dispatch(profile._configuration, _PreparedFunctionToolConfiguration,
                                      configuration_dispatch)
            or not profile._configuration.cacheable):
        return None
    tools = tuple(owner._remote_tools[key] for key in selected if key in owner._remote_tools)
    if not tools or any(type(tool) is not PreparedRemoteFunctionTool
                        or not _original_methods(tool, remote_methods) for tool in tools):
        return None
    # Source construction/loading callbacks retain their original uncached path.
    for tool in tools:
        catalog = tool._catalog
        if (not _original_dispatch(catalog, RemoteCatalogDiscovery, catalog_dispatch)
                or not _original_dispatch(catalog._authority, RemoteCatalogAuthority, authority_dispatch)
                or not _original_dispatch(catalog._authority._options, RemoteToolClientOptionsCatalog,
                                          options_dispatch)):
            return None
        generation = tool._route._runtime_snapshot
        if (generation is not profile.agent.generation
                or generation._publication_metadata is None
                or catalog._mounted is not profile.mounted_runtime
                or catalog._provider is not owner._storage.provider):
            return None
    return live, profile, tools


@contextmanager
def binding_observation_transfer(owner, boundary, phase, scope, selected, *, result_release):
    eligible = _eligible(owner, boundary, selected, result_release)
    if eligible is None:
        yield None
        return
    live, profile, tools = eligible
    transfer = None
    try:
        with ExitStack() as lifetime:
            # This fresh publication fence is independent of the writer's RR
            # visibility. Missing complete inputs keep original preparation.
            sources = {}
            for tool in tools:
                catalog, generation = tool._catalog, tool._route._runtime_snapshot
                key = id(catalog._mounted), id(generation)
                if key not in sources:
                    inputs = lifetime.enter_context(_borrow_published_runtime_sources(
                        home=catalog._authority._home, plugin_source_roots=catalog._authority._roots,
                        mounted_runtime=catalog._mounted, runtime=generation,
                    ))
                    if inputs is None:
                        lifetime.close()
                        yield None
                        return
                    sources[key] = inputs
            transfer = _BindingObservationTransfer(
                owner, live, profile, tools, phase, scope, selected, source_inputs=sources,
            )
            yield transfer
            transfer.require_native()
        # Closing the independent source fence must not alter this owner either.
        transfer.require_native()
    finally:
        if transfer is not None:
            transfer.close()


class _BindingObservationTransfer:
    def __init__(self, owner, live, profile, tools, phase, scope, selected, *, source_inputs=None):
        self.owner, self.live, self.profile, self.tools = owner, live, profile, tools
        self.phase, self.scope, self.selected = phase, scope, selected
        self.session, self.transactions = phase.session, phase.session.transactions
        self.thread, self.closed, self.retired = get_ident(), False, False
        self.history, self.storage, self.binding = owner._history, owner._storage, owner._binding
        self.provider = self.storage.provider
        self.pins = tuple((tool, tool.binding, tool._catalog, tool._route,
                           tool._route._runtime_snapshot,
                           tool._route._runtime_snapshot._publication_metadata,
                           tool._readiness_revision, tool._catalog._authority,
                           tool._catalog._authority._options, tool._catalog._mounted,
                           tool._catalog._provider, tool._catalog._authority._home,
                           tool._catalog._authority._roots) for tool in tools)
        self.source_inputs = {} if source_inputs is None else dict(source_inputs)
        self.acquired, self.fresh = _BindingObservationValues(self), _BindingObservationValues(self)
        self.require_current()
        self.checkpoint = self.transactions.phase_checkpoint(scope)
        self.before = self.session.observe_core_writer_reads(scope=scope)
        self._require_observation(self.before)
        self.require_native()

    def _require_observation(self, observation):
        if type(observation) is not CoreWriterReadObservation:
            raise TransactionScopeError("MCP binding observation is unavailable.")
        observation.__post_init__()
        if observation.history != self.history:
            raise TransactionScopeError("MCP binding observation changed its history.")

    def require_current(self):
        if (self.closed or get_ident() != self.thread or self.owner._closed
                or self.owner._owner_thread != self.thread or not self.owner._checking
                or self.storage.provider is not self.provider
                or self.owner._storage is not self.storage
                or self.live._storage is not self.storage or self.owner._history != self.history
                or self.storage.history != self.history or self.owner._binding is not self.binding
                or self.live._binding is not self.binding or self.live._profile is not self.profile
                or self.phase.session is not self.session or self.phase.scope is not self.scope
                or self.session.transactions is not self.transactions):
            raise TransactionScopeError("MCP binding observation changed its original owner.")
        self.storage.require_phase(self.phase, scope=self.scope)
        self.live._check()
        self.profile._require_configuration_identity()
        for (tool, binding, catalog, route, runtime, publication, readiness, authority, options,
             mounted, provider, home, roots) in self.pins:
            if (tool.binding is not binding or tool._catalog is not catalog or tool._route is not route
                    or catalog._authority is not authority or authority._options is not options
                    or catalog._mounted is not mounted or catalog._provider is not provider
                    or authority._home != home or authority._roots != roots
                    or tool._readiness_revision != readiness
                    or catalog._closed.is_set() or catalog._authority._closed
                    or route._runtime_snapshot is not runtime
                    or runtime._publication_metadata is not publication
                    or catalog._mounted.loading_result_for_host(
                        app_home=catalog._authority._home, source_roots=catalog._authority._roots
                    ) is not runtime):
                raise TransactionScopeError("MCP binding observation changed its source owner.")
            tool._require_route_current()

    def require_native(self):
        self.require_current()
        self.transactions.require_phase_unchanged(self.scope, self.checkpoint)

    def for_leaf(self):
        self.require_native()
        if self.retired:
            return self.fresh
        current = self.session.observe_core_writer_reads(scope=self.scope)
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
    """Raw metadata plus the exact live owner of its independent source fence."""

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
    transfer.require_native()
    tools = tuple(tool for tool in transfer.tools if tool._catalog is catalog)
    if not tools:
        raise TransactionScopeError("MCP source inputs belong to another catalog.")
    generation = tools[0]._route._runtime_snapshot
    return transfer.source_inputs.get((id(catalog._mounted), id(generation)))


def _capture_currentness_implementations(currentness_type):
    return tuple((name, getattr(currentness_type, name)) for name in (
        'read_current_boundary',
        'read_settlement_boundary',
        'read_initial_boundary',
        '_boundary',
        '_read_boundary',
        '_read_composition',
        '_require_composition_binding',
        '_require_profile_configuration',
        '_rows',
        '_require_model_grants',
    ))
