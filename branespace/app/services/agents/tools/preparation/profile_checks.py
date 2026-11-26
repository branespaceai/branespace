"""Validate configured profile identity, reviewed bindings and local computer custody."""

from __future__ import annotations

from contextlib import contextmanager
from threading import get_ident

from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    SequentialRunComputerResourcePreparation,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    _sequential_binding_matches_direct,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.preparation import (
    _memory_disabled_binding_fields,
)
from branespace.app.services.agents.tools.authority.execution_facts import (
    function_tool_profile_binding_payload,
)
from branespace.app.services.agents.tools.preparation.configuration import (
    FunctionToolProfileConfigurationChanged,
    FunctionToolProfileUnavailable,
)
from branespace.app.services.agents.tools.preparation.index import ProfilePreparationStale
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunMemoryMode,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes


def _require_steward_package(source, sidecar):
    # These retained-role stewards supply inert packages; runtime activation is
    # not a prerequisite for declaring an exact native or computer contract.
    packages = tuple(
        package
        for package in source.catalog.packages()
        if (
            package.declared_steward_plugin_id,
            package.capability_name,
            package.contract_id,
            package.contract_digest,
        )
        == (
            sidecar.steward_plugin_id,
            sidecar.capability_name,
            sidecar.contract_id,
            sidecar.contract_digest,
        )
    )
    if len(packages) != 1:
        raise ValueError


def _require_computer_custody(profile, computer, *, preliminary=False, storage_session=None):
    """Validate the retained resource, presenter and storage pins locally."""
    catalog = computer._catalog
    with catalog._lock:
        resource = catalog._require_live_preparation_locked(
            computer._prepared_resource_for_currentness()
        )
        catalog._require_current_challenge_runtime_identity_locked(resource)
    if computer._used or not _sequential_binding_matches_direct(
        sequential=computer.binding, direct=computer._direct_binding_for_currentness()
    ):
        raise ValueError
    context = computer._web_presenter_context_for_operation_approval()
    if (
        context is not None
        and context.registry.resolve_active_successor(
            preliminary=preliminary,
            storage_session=storage_session,
            presenter_session_id=context.session.presenter_session_id,
            shell_origin=context.shell_origin,
            actor_id="local.node.operator",
            authority_scope=f"app_home:{profile.home}",
            host_generation_id=computer.binding["host_generation_id"],
        )
        is None
    ):
        raise ValueError
    runtime = profile.agent.generation
    published = runtime._publication_metadata is not None
    if published and (
        computer._storage_history.identity.store_id,
        computer._storage_history.history_id,
    ) != (
        runtime._publication_metadata.cursor.store_id,
        runtime._publication_metadata.cursor.history_id,
    ):
        raise ValueError("computer_storage_history_changed")
    return resource


class _PreparedProfileChecks:
    """Validate configured profile identity, reviewed bindings and local computer custody."""

    __slots__ = ()

    @contextmanager
    def _configuration_in_storage(self, session, *, scope, cancellation=False):
        if not cancellation and self.owner_thread != get_ident():
            raise FunctionToolProfileUnavailable("function_tool_profile_stale")
        self._require_configuration_identity()
        try:
            with self._configuration.observe_profile_in_storage(self, session, scope=scope):
                yield
            self._require_configuration_identity()
        except ProfilePreparationStale as error:
            self._configuration_failure(error)

    def _require_configuration_current(self) -> None:
        if self.owner_thread != get_ident():
            raise FunctionToolProfileUnavailable("function_tool_profile_stale")
        self._require_configuration_metadata_current()

    def _require_configuration_metadata_current(self) -> None:
        """Inspect immutable metadata/lease for cancellation; never admit execution."""
        self._require_configuration_identity()
        try:
            self._configuration.require_profile(self)
        except ProfilePreparationStale as error:
            self._configuration_failure(error)

    def _capture_configuration_observation(self):
        """Host request preparation before a callback-free native acquisition."""
        if self.owner_thread != get_ident():
            raise FunctionToolProfileUnavailable("function_tool_profile_stale")
        self._require_configuration_identity()
        try:
            return self._configuration.capture_profile_observation(self)
        except ProfilePreparationStale as error:
            self._configuration_failure(error)

    def _reconcile_configuration_observation(self, observation, changes):
        """Consume detached changes after native cleanup, never inside its lease."""
        if self.owner_thread != get_ident():
            raise FunctionToolProfileUnavailable("function_tool_profile_stale")
        self._require_configuration_identity()
        try:
            self._configuration.reconcile_profile_observation(self, observation, changes)
        except ProfilePreparationStale as error:
            self._configuration_failure(error)

    @staticmethod
    def _configuration_failure(error):
        if str(error) == "profile_preparation_stale":
            raise FunctionToolProfileConfigurationChanged("function_tool_profile_stale") from None
        raise FunctionToolProfileUnavailable("function_tool_profile_unavailable") from None

    def _capture_review_binding(
        self, *, computer, memory=None, _preliminary=False, storage_session=None
    ):
        """Construct local review facts; inspection owns the fresh authority read."""
        binding = SequentialAgentRunBinding(
            function_tool_profile_binding_payload(
                self, computer, self._binding_fields(computer, memory)
            )
        )
        self._require_captured_binding(
            binding,
            computer=computer,
            memory=memory,
            _preliminary=_preliminary,
            storage_session=storage_session,
        )
        return binding

    @staticmethod
    def _require_binding_payload(binding, payload):
        if type(binding) is not SequentialAgentRunBinding or canonical_json_bytes(
            binding.payload
        ) != canonical_json_bytes(payload):
            raise ValueError

    def _binding_fields(self, computer, memory):
        from branespace.app.services.agents.runs.sequential.memory.preparation.bound_preparation import (
            _SequentialBoundMemoryPreparation,
        )

        document = self.record.document
        if document.memory_mode is SequentialAgentRunMemoryMode.DISABLED:
            if memory is not None:
                raise ValueError
            memory_fields = _memory_disabled_binding_fields()
        else:
            if type(memory) is not _SequentialBoundMemoryPreparation:
                raise ValueError
            memory_fields = memory.binding_fields()
            if any(
                memory_fields[key] != getattr(document, key)
                for key in (
                    "memory_plugin_id",
                    "memory_recall_provider_id",
                    "memory_observe_provider_id",
                    "memory_scope_id",
                )
            ):
                raise ValueError
        if (
            type(computer) is not SequentialRunComputerResourcePreparation
            or computer._catalog is not self.mounted_runtime.computer_resources
            or computer._app_home != self.home
            or computer.binding["resource_reference"] != self.computer_resource_reference
            or computer.binding["host_generation_id"]
            != self.mounted_runtime.computer_resources.host_generation_id
        ):
            raise ValueError
        return memory_fields
