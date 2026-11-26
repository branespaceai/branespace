"""Exact selected persistence for the admitted personal function-tool callbacks.

This composes existing participants, not another grant or worker authority.
Lifecycle publication and cross-thread cancellation have separate owners.
"""

from contextlib import contextmanager
from dataclasses import replace
from threading import get_ident
from types import FunctionType
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
    SequentialExecutionLifecycleCurrentnessPhase,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.durable import (
    _phase_states_match,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
    require_private_turn_in_session,
)
from branespace.app.services.agents.sessions.personal.artifacts import (
    require_attachment_facts,
    require_private_attachments,
)
from branespace.app.services.agents.sessions.personal.storage import SELECTED_FUNCTION_TOOL_PROFILES
from branespace.app.services.agents.tools.preparation.profile import _require_typed_authorizations
from branespace.app.services.agents.tools.preparation.services import (
    original_profile_services,
    require_profile_tool_services,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    ACTIVE_INPUT_STATES,
    MAX_PENDING_INPUTS,
    PendingInput,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.runtime import Move, MoveState
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.substrate.json_values import detached_value
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.governance.authority_storage import (
    RuntimeAuthorityFacts,
    RuntimeScopedGrantFacts,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionScopeError,
)
from branespace.kernel.ports.tools.currentness import (
    FunctionToolCurrentnessFacts,
    FunctionToolCurrentnessRequest,
    FunctionToolInvocationCurrentnessFacts,
    FunctionToolInvocationCurrentnessRequest,
    FunctionToolMoveCurrentnessRequest,
    PublicCatalogCompositionUnsupported,
)

from .persistence import RunStorage


class SelectedFunctionToolCurrentness:
    def __init__(self, *, storage, history, profile, authority_scope, computer, remote_context):
        publication = profile.agent.generation._publication_metadata
        resource = computer._run_resource
        origin = authority_scope.payload["initiator"]["command_origin"]
        remote = remote_context
        if origin == "remote.channel":
            from branespace.app.services.governance.remote_channels.run import _RemoteTurnAuthority

            if (
                type(remote) is not _RemoteTurnAuthority
                or remote.initiator.payload != authority_scope.payload["initiator"]
                or remote.home != profile.home
                or remote._history != history
            ):
                raise ValueError("function_tool_selected_remote_custody_unavailable")
        elif origin not in {"local.cli", "local.http"} or remote is not None:
            raise ValueError("function_tool_selected_currentness_unavailable")
        if (
            type(storage) is not RunStorage
            or storage.history != history
            or type(history) is not CoreHistoryAdmission
            or profile.record.document.execution_profile not in SELECTED_FUNCTION_TOOL_PROFILES
            or any(
                tool.binding.payload["authentication_class"]
                not in {"none", "static_bearer", "oauth_bearer"}
                for tool in profile.remote_tools
            )
            or resource._storage_history != history
            or publication is None
            or publication.home != profile.home
            or (publication.cursor.store_id, publication.cursor.history_id)
            != (history.identity.store_id, history.history_id)
        ):
            raise ValueError("function_tool_selected_currentness_unavailable")
        self.storage, self.history = storage, history
        self._remote_context = remote
        self._home = profile.home
        self._execution_profile = profile.record.document.execution_profile

    def require(self, phase, scope=None):
        if self.history != self.storage.history:
            raise ValueError("function_tool_selected_history_changed")
        self.storage.require_phase(phase, scope=scope)

    def require_start_lifetime(self, live, identity):
        """The host's local cancellation/worker gate; no new database read."""
        live._affinity(identity.run_id, identity.binding_digest, identity.worker_generation_id)
        live._require_live_worker(allow_ready=False)

    def require_profile_configuration(self, live, *, cancellation=False, phase=None):
        phase = phase if phase is not None and phase.scope is not None else None
        with self.observe_profile_configuration(live, cancellation=cancellation, phase=phase):
            pass

    @contextmanager
    def observe_profile_configuration(self, live, *, cancellation=False, phase=None):
        """Host metadata joins its guarded phase, never a plugin callback."""
        from branespace.app.services.agents.tools.preparation.profile import (
            FunctionToolProfileConfigurationChanged,
            FunctionToolProfileUnavailable,
        )

        from .currentness import (
            FunctionToolSessionUnavailable,
            _FunctionToolCurrentnessReadUnavailable,
        )

        try:
            if phase is not None:
                self.require(phase, phase.scope)
                with live._profile._configuration_in_storage(
                    phase.session,
                    scope=phase.scope,
                    cancellation=cancellation,
                ):
                    yield
            elif cancellation:
                live._profile._require_configuration_metadata_current()
                yield
            else:
                live._profile._require_configuration_current()
                yield
        except FunctionToolProfileConfigurationChanged:
            raise FunctionToolSessionUnavailable("function_tool_session_profile_changed") from None
        except FunctionToolProfileUnavailable:
            raise _FunctionToolCurrentnessReadUnavailable(
                "function_tool_profile_unavailable"
            ) from None

    def initial_composition(self, live, delegation, selected, *, phase, _remote_observations=None):
        """Initial disclosure owns fresh facts after the prepared resource callback."""
        from branespace.app.services.agents.tools.preparation.profile import (
            FunctionToolProfileConfigurationChanged,
            FunctionToolProfileUnavailable,
        )

        from .currentness import (
            FunctionToolSessionUnavailable,
            _FunctionToolCurrentnessReadUnavailable,
        )

        live._require_composition_binding()
        self.require(phase, phase.scope)
        try:
            with live._profile._configuration_in_storage(phase.session, scope=phase.scope):
                return self.composition(
                    live,
                    delegation,
                    selected,
                    phase=phase,
                    resolve_computer=False,
                    _remote_observations=_remote_observations,
                )
        except FunctionToolProfileConfigurationChanged:
            raise FunctionToolSessionUnavailable("function_tool_session_profile_changed") from None
        except FunctionToolProfileUnavailable:
            raise _FunctionToolCurrentnessReadUnavailable(
                "function_tool_profile_unavailable"
            ) from None

    def composition(
        self,
        live,
        delegation,
        selected,
        *,
        phase,
        connection=None,
        cancellation=False,
        result_release=False,
        persistence=None,
        _remote_observations=None,
        resolve_computer=False,
    ):
        # Owned metadata phases inspect the captured Computer identity. Actual
        # effect admission resolves it outside storage, then reads authority again.
        from branespace.app.services.agents.tools.authority.admission import (
            FunctionToolRuntimeEvidence,
        )

        from .currentness import (
            FunctionToolSessionUnavailable,
            _FunctionToolCurrentnessReadUnavailable,
        )

        profile = live._profile
        if live._memory is not None:
            memory = live._memory.currentness.inspect_bound_memory_pair_currentness(
                binding=live._binding,
                authority_scope=live._authority,
                run_id=live._run.id,
                host_generation_id=live._binding.payload["host_generation_id"],
                storage_session=phase.session,
                transaction_scope=phase.scope,
            )
            if memory is SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED:
                raise FunctionToolSessionUnavailable("function_tool_memory_changed")
            if memory is not SEQUENTIAL_EXECUTION_CURRENT:
                raise _FunctionToolCurrentnessReadUnavailable("function_tool_memory_unavailable")
        from branespace.app.services.agents.tools.authority.grants import (
            NATIVE_GRANT_ROLES,
            optional_role_grants,
            read_current_grant_set,
        )

        native_roles = (
            optional_role_grants(profile, live._binding.payload["agent_provider_plugin_id"])
            if phase is not None and uses_original_invocation_currentness(live)
            else None
        )
        if native_roles:
            records = read_current_grant_set(
                phase.session.scoped_permissions, tuple(selector for selector, _ in native_roles)
            )
            for (selector, authority), record in zip(native_roles, records, strict=True):
                live._require_exact_grant(
                    selector.capability_name,
                    selector.risk_class,
                    authority,
                    phase=phase,
                    connection=connection,
                    persistence=persistence,
                    _current=record,
                )
        else:
            for name, capability in NATIVE_GRANT_ROLES:
                role = getattr(profile, name)
                if role is not None:
                    live._require_exact_grant(
                        capability,
                        RiskClass.HIGH,
                        role.authority_scope,
                        phase=phase,
                        connection=connection,
                        persistence=persistence,
                    )
        computer = live._computer.inspect_fixture_computer_currentness(
            binding=live._binding,
            authority_scope=live._authority,
            delegation=delegation,
            run_id=live._run.id,
            host_generation_id=live._binding.payload["host_generation_id"],
            output_flow_id=SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
            resolve_resource=resolve_computer,
            cancellation_active_operation_id=delegation.active_operation_id
            if cancellation
            else None,
            **(
                {}
                if phase.scope is None and resolve_computer
                else {
                    "storage_session": phase.session,
                    "transaction_scope": phase.scope,
                }
            ),
        )
        if computer is SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED:
            raise FunctionToolSessionUnavailable("function_tool_session_computer_changed")
        if computer is not SEQUENTIAL_EXECUTION_CURRENT:
            raise _FunctionToolCurrentnessReadUnavailable(
                "function_tool_session_computer_unavailable"
            )
        active_plugins = {
            live._binding.payload["agent_provider_plugin_id"],
            live._binding.payload["model_provider_plugin_id"],
        }
        joined = original_profile_services(profile, self.storage.provider)
        from branespace.app.services.agents.tools.execution.provider_entry import TypedProviderRead

        typed = _remote_observations
        _require_typed_authorizations(
            profile,
            selected=selected,
            **(
                {}
                if not joined
                else {
                    "storage_session": phase.session,
                    "transaction_scope": phase.scope,
                    **(
                        {"provider_read": typed}
                        if type(typed) is TypedProviderRead and typed.profile is profile
                        else {}
                    ),
                }
            ),
        )
        if joined and not original_profile_services(profile, self.storage.provider):
            raise FunctionToolSessionUnavailable("function_tool_service_source_changed")
        for binding in profile.record.document.function_tool_bindings.bindings:
            if binding.digest in selected and binding.payload["source_class"] == "typed_capability":
                active_plugins.update(
                    (
                        binding.payload["provider_plugin_id"],
                        binding.payload["contract_steward_plugin_id"],
                    )
                )
        remote_observations = {} if _remote_observations is None else _remote_observations
        for remote in profile.remote_tools:
            if remote.binding.digest in selected:
                if result_release:
                    remote._require_result_release_with_observations(
                        remote_observations,
                        _storage_session=phase.session,
                        _transaction_scope=phase.scope,
                    )
                else:
                    remote._require_admitted_run_current_with_observations(
                        remote_observations,
                        _storage_session=phase.session,
                        _transaction_scope=phase.scope,
                    )
                active_plugins.add(remote.binding.payload["provider_plugin_id"])
        from branespace.app.services.agents.tools.authority.binding_observation import (
            enclosing_model_grant_check,
        )

        if not enclosing_model_grant_check(_remote_observations, live, phase):
            live._require_model_grants(phase=phase, connection=connection, persistence=persistence)
        manifests = tuple(item for item in profile._manifests if item.plugin_id in active_plugins)
        if {item.plugin_id for item in manifests} != active_plugins:
            raise FunctionToolSessionUnavailable("function_tool_session_source_changed")
        return FunctionToolRuntimeEvidence(profile.agent.generation, manifests)

    def turn(self, *, job_id, run_id, phase):
        self.storage.require_phase(phase)
        session = phase.session
        rows = session.function_tool_turns.for_run(job_id=job_id, run_id=run_id)
        if rows is None:
            raise ValueError("function_tool_selected_turn_missing")
        principal = require_personal_scope(session)
        owned = require_private_turn_in_session(session, rows.turn)
        if owned.execution_profile != self._execution_profile:
            raise ValueError("function_tool_selected_turn_changed")
        require_private_attachments(self._home, session, principal, owned.attachments, record=owned)
        return rows

    def lifecycle(self, live, *, phase, scope, job, run, delegation, storage_phase, row_read=None):
        """Acquire the terminal parents and private turn together, then validate.

        The returned rows belong only to this lifecycle inspection. Receipt
        validation observes terminal writes in the same owning transaction.
        """
        if phase not in {
            SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_READBACK,
            SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION,
            SequentialExecutionLifecycleCurrentnessPhase.CANCELLATION_TRANSACTION,
        }:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE, None
        if (
            phase is not SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_READBACK
            and scope is None
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE, None
        self.require(storage_phase, scope)
        session = storage_phase.session
        if not _phase_states_match(
            phase=phase, job=job, run=run, delegation=delegation
        ) or not live._lineage.matches(
            captured_job=live._job,
            captured_run=live._run,
            captured_delegation=live._delegation,
            binding=live._binding,
            authority_scope=live._authority,
            job=job,
            run=run,
            delegation=delegation,
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED, None
        turn = live._turn
        request = FunctionToolInvocationCurrentnessRequest(
            self.history,
            job.id,
            run.id,
            delegation.delegation_id,
            turn.turn_id,
            turn.conversation_id,
            turn.accepted_event_sequence,
            turn.execution_profile,
        )
        if row_read is None:
            facts = session.read_function_tool_invocation_currentness(request, scope=scope)
        else:
            from .terminal_facts import read_terminal_parent_rows

            facts = read_terminal_parent_rows(row_read, live=live, phase=storage_phase)
        _require_private_invocation_facts(facts, request, self._execution_profile)
        if (facts.job, facts.run, facts.delegation) != (job, run, delegation):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED, None
        principal = PrincipalScope(facts.identity.principal_id, facts.identity.private_space_id)
        require_private_attachments(
            self._home,
            session,
            principal,
            facts.turn.turn.attachments,
            record=facts.turn.turn,
        )
        self.require(storage_phase, scope)
        return SEQUENTIAL_EXECUTION_CURRENT, facts.turn

    def require_closed_facts(self, facts, *, request):
        """Validate detached scope and private facts after acquisition cleanup."""
        if (
            type(request)
            not in (FunctionToolCurrentnessRequest, FunctionToolMoveCurrentnessRequest)
            or type(facts) is not FunctionToolCurrentnessFacts
            or type(facts.request) is not type(request)
            or facts.request != request
            or request.history != self.history
            or self.storage.history != self.history
            or facts.history != self.history
            or facts.job is None
            or facts.job.id != request.job_id
            or facts.run is None
            or facts.run.id != request.run_id
            or facts.run.job_id != facts.job.id
            or facts.delegation is None
            or facts.delegation.delegation_id != request.delegation_id
            or facts.turn is None
            or facts.turn.turn != request.expected_turn
            or facts.private_turn != facts.turn.turn
            or facts.profile != request.expected_profile
            or type(facts.moves) is not tuple
            or any(type(move) is not Move for move in facts.moves)
            or facts.identity is None
            or (facts.identity.principal_id, facts.identity.private_space_id)
            != (
                request.expected_principal.principal_id,
                request.expected_principal.private_space_id,
            )
            or facts.conversation_ownership is None
            or (
                facts.conversation_ownership.resource_id,
                facts.conversation_ownership.principal_id,
                facts.conversation_ownership.private_space_id,
            )
            != (
                request.expected_turn.conversation_id,
                request.expected_principal.principal_id,
                request.expected_principal.private_space_id,
            )
            or tuple(item.selector for item in facts.grants) != request.grants
            or tuple(item.attachment for item in facts.attachments)
            != request.expected_turn.attachments
            or (not request.read_steering_inputs and facts.steering_inputs is not None)
            or (
                request.read_steering_inputs
                and (
                    type(facts.steering_inputs) is not tuple
                    or len(facts.steering_inputs) > MAX_PENDING_INPUTS
                    or any(
                        type(item) is not PendingInput
                        or item.session_id != request.expected_turn.conversation_id
                        or item.state not in ACTIVE_INPUT_STATES
                        for item in facts.steering_inputs
                    )
                    or len({item.input_id for item in facts.steering_inputs})
                    != len(facts.steering_inputs)
                )
            )
        ):
            raise ValueError("function_tool_currentness_facts_invalid")
        if type(request) is FunctionToolCurrentnessRequest:
            if facts.moves != request.expected_moves:
                raise ValueError("function_tool_currentness_prefix_invalid")
        elif (
            len(facts.moves) != request.callback_ordinal
            or any(
                move.run_id != request.run_id or move.sequence != ordinal
                for ordinal, move in enumerate(facts.moves, 1)
            )
            or (
                facts.moves
                and (
                    (facts.moves[-1].id, facts.moves[-1].move_type)
                    != (request.move_id, request.move_type)
                    or facts.moves[-1].state not in request.move_states
                )
            )
        ):
            raise ValueError("function_tool_native_currentness_prefix_invalid")
        prefix = facts.move_prefix
        tail = facts.moves[-1] if facts.moves else None
        if prefix is None or (
            prefix.delegation_id,
            prefix.run_id,
            prefix.move_count,
            prefix.last_move_id,
            prefix.last_move_state,
        ) != (
            request.delegation_id,
            request.run_id,
            len(facts.moves),
            None if tail is None else tail.id,
            None if tail is None else tail.state,
        ):
            raise ValueError("function_tool_currentness_prefix_invalid")
        objects = LocalObjectStore(root=self._home / "objects")
        for attachment in facts.attachments:
            require_attachment_facts(attachment, request)
            metadata = objects.inspect_metadata(ObjectId(attachment.attachment.content_object_id))
            if metadata.size_bytes != attachment.attachment.size_bytes:
                raise ValueError("function_tool_currentness_attachment_invalid")
        return facts.turn

    def observe_model_currentness(
        self,
        live,
        *,
        admission,
        moves,
        parents,
        model_policy,
        model_round_ordinal,
        sources,
        selectors,
        read_steering_inputs=False,
        context_request=None,
        provider_entry=False,
    ):
        """Context consumes one fresh read; role admission brackets its callbacks."""
        from branespace.app.services.agents.tools.authority.admission import (
            FunctionToolRuntimeEvidence,
        )
        from branespace.app.services.agents.tools.authority.admission_facts import (
            require_grant_facts,
            require_model_release_facts,
        )
        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _borrow_observed_runtime_sources,
        )
        from branespace.app.services.governance.connections.catalog.bindings import (
            prepare_public_context_sources,
        )

        profile = live._profile
        native = tuple(
            (name, capability, getattr(profile, name))
            for name, capability in (
                ("image_generation", "image.generate"),
                ("web_search", "web.search"),
            )
            if getattr(profile, name) is not None
        )
        caller = live._execution_facts.caller_plugin_id
        selectors = tuple(
            dict.fromkeys(
                (
                    *selectors,
                    *(
                        ScopedPermissionGrant(
                            caller,
                            capability,
                            RiskClass.HIGH,
                            prepared.authority_scope.schema_id,
                            prepared.authority_scope.digest,
                        )
                        for _, capability, prepared in native
                    ),
                )
            )
        )
        active_plugins = {caller, live._binding.payload["model_provider_plugin_id"]}
        for binding in profile.record.document.function_tool_bindings.bindings:
            if binding.digest in sources:
                active_plugins.add(binding.payload["provider_plugin_id"])
                if binding.payload["source_class"] == "typed_capability":
                    active_plugins.add(binding.payload["contract_steward_plugin_id"])
        manifests = tuple(item for item in profile._manifests if item.plugin_id in active_plugins)
        if {item.plugin_id for item in manifests} != active_plugins:
            raise ValueError("function_tool_session_source_changed")
        evidence = FunctionToolRuntimeEvidence(profile.agent.generation, manifests)
        with _borrow_observed_runtime_sources(
            home=profile.home,
            plugin_source_roots=profile.source_roots,
            mounted_runtime=profile.mounted_runtime,
            runtime=profile.agent.generation,
            include_source_inputs=False,
        ) as runtime:
            # Only original warm public metadata joins the callback-free cut.
            plan = (
                prepare_public_context_sources(live, self, sources)
                if context_request is not None and not provider_entry and sources
                else None
            )
            for public in (plan, None) if plan is not None else (None,):
                pure_context = (
                    context_request is not None
                    and not provider_entry
                    and not sources
                    and self._remote_context is None
                ) or public is not None
                boundaries = (1,) if pure_context else (0, 1)
                for boundary in boundaries:
                    runtime.require_current()
                    live._require_live_worker(allow_ready=False)
                    memory_request = self._memory_request(live)
                    observation = profile._capture_configuration_observation()
                    try:
                        request = FunctionToolCurrentnessRequest(
                            acquisition_id=str(uuid4()),
                            history=self.history,
                            job_id=live._job.id,
                            run_id=live._run.id,
                            delegation_id=live._delegation.delegation_id,
                            expected_profile=profile.record,
                            expected_turn=live._turn,
                            expected_principal=live._principal,
                            expected_moves=moves,
                            model_policy=model_policy,
                            model_round_ordinal=model_round_ordinal,
                            grants=tuple(
                                dict.fromkeys(
                                    (
                                        *selectors,
                                        *(
                                            ()
                                            if memory_request is None
                                            else memory_request.scoped_grants
                                        ),
                                    )
                                )
                            ),
                            profile_cursor=observation.cursor,
                            profile_dependencies=observation.dependency_keys,
                            runtime_cursor=self._runtime_cursor(runtime, memory_request),
                            read_steering_inputs=read_steering_inputs and boundary == 1,
                            context=context_request if boundary == 1 else None,
                            public_catalogs=() if public is None else public.selectors,
                            fresh_authority=provider_entry or not pure_context,
                            settings_plugin_ids=()
                            if memory_request is None
                            else memory_request.settings_plugin_ids,
                        )
                    except BaseException:
                        profile._configuration.lease.fail_observation(observation)
                        raise
                    facts = self._acquire_configuration_facts(
                        profile, runtime, observation, request
                    )
                    if facts is NotImplemented:
                        break
                    rows = self.require_closed_facts(facts, request=request)
                    self._require_memory_facts(live, memory_request, facts)
                    live._require_parent_facts(facts.job, facts.run, facts.delegation)
                    if (facts.job, facts.run) != parents or live._require_turn_claim_rows(
                        rows
                    ) != live._turn:
                        raise ValueError("function_tool_session_lineage_changed")
                    move = moves[-1]
                    live._require_model_move_facts(
                        move,
                        facts.move_prefix,
                        move.id,
                        move.sequence,
                        MoveState.RUNNING,
                    )
                    require_model_release_facts(admission, facts, evidence, sources)
                    for _, capability, prepared in native:
                        authority = prepared.authority_scope
                        require_grant_facts(
                            facts,
                            caller,
                            capability,
                            RiskClass.HIGH,
                            authority.schema_id,
                            authority.digest,
                            canonical_json_bytes(authority.payload),
                        )
                    live._require_live_worker(allow_ready=False)
                    if boundary == 0:
                        self._require_callbacks_with_runtime(
                            live,
                            facts,
                            sources,
                            runtime=runtime,
                            resolve_computer=context_request is None or provider_entry,
                        )
                    elif public is not None and public.apply(facts, runtime) is NotImplemented:
                        break
                else:
                    return facts

    def _acquire_configuration_facts(self, profile, runtime, observation, request):
        try:
            facts = self.storage.currentness_facts(request)
        except TransactionAdmissionBusy:
            # This acquisition returned no facts. Other Runs must still prove
            # the Profile in their own fresh read before releasing a result.
            profile._configuration.lease.discard_unstarted_observation(observation)
            raise
        except PublicCatalogCompositionUnsupported:
            if not getattr(request, "public_catalogs", ()):
                profile._configuration.lease.fail_observation(observation)
                raise
            return NotImplemented
        except BaseException:
            profile._configuration.lease.fail_observation(observation)
            raise
        profile._reconcile_configuration_observation(observation, facts.profile_changes)
        runtime.require_current()
        if (
            facts.runtime_changes.cursor != facts.profile_changes.cursor
            or facts.runtime_changes.cursor.sequence < runtime.cursor.sequence
        ):
            raise ValueError("function_tool_runtime_observation_changed")
        return facts

    def observe_move_currentness(
        self,
        live,
        *,
        role,
        move_id,
        callback_ordinal,
        delivery=False,
        expected_moves=None,
    ):
        """Own current facts at the effect or delivery's exact callback tail."""
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolSessionUnavailable,
        )
        from branespace.app.services.agents.tools.authority.admission import (
            FunctionToolAdmissionError,
        )
        from branespace.app.services.agents.tools.authority.admission_facts import (
            require_grant_facts,
        )
        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _borrow_observed_runtime_sources,
        )

        profile, caller = live._profile, live._execution_facts.caller_plugin_id
        if expected_moves is not None and (
            not delivery
            or type(expected_moves) is not tuple
            or any(type(move) is not Move for move in expected_moves)
            or (expected_moves[-1].id if expected_moves else None, len(expected_moves))
            != (move_id, callback_ordinal)
        ):
            raise FunctionToolSessionUnavailable("function_tool_session_delivery_prefix_changed")
        active_plugins = {caller, live._binding.payload["model_provider_plugin_id"]}
        if {
            item.plugin_id for item in profile._manifests if item.plugin_id in active_plugins
        } != active_plugins:
            raise FunctionToolSessionUnavailable("function_tool_session_source_changed")
        authorities = tuple(
            ("model.infer", scope.schema_id, scope.digest, scope.payload_bytes)
            for scope in (live._execution_facts.model_scope, live._execution_facts.context_scope)
        ) + tuple(
            (
                capability,
                prepared.authority_scope.schema_id,
                prepared.authority_scope.digest,
                canonical_json_bytes(prepared.authority_scope.payload),
            )
            for name, capability in (
                ("image_generation", "image.generate"),
                ("web_search", "web.search"),
            )
            if (prepared := getattr(profile, name)) is not None
        )
        selectors = tuple(
            dict.fromkeys(
                ScopedPermissionGrant(caller, capability, RiskClass.HIGH, schema, digest)
                for capability, schema, digest, _ in authorities
            )
        )
        with _borrow_observed_runtime_sources(
            home=profile.home,
            plugin_source_roots=profile.source_roots,
            mounted_runtime=profile.mounted_runtime,
            runtime=profile.agent.generation,
            include_source_inputs=False,
        ) as runtime:
            pure_delivery = delivery and self._remote_context is None
            for boundary in (1,) if pure_delivery else (0, 1):
                runtime.require_current()
                live._require_live_worker(allow_ready=False)
                memory_request = self._memory_request(live)
                observation = profile._capture_configuration_observation()
                try:
                    request = FunctionToolMoveCurrentnessRequest(
                        fresh_authority=True,
                        acquisition_id=str(uuid4()),
                        history=self.history,
                        job_id=live._job.id,
                        run_id=live._run.id,
                        delegation_id=live._delegation.delegation_id,
                        expected_profile=profile.record,
                        expected_turn=live._turn,
                        expected_principal=live._principal,
                        grants=tuple(
                            dict.fromkeys(
                                (
                                    *selectors,
                                    *(
                                        ()
                                        if memory_request is None
                                        else memory_request.scoped_grants
                                    ),
                                )
                            )
                        ),
                        profile_cursor=observation.cursor,
                        profile_dependencies=observation.dependency_keys,
                        runtime_cursor=self._runtime_cursor(runtime, memory_request),
                        move_id=move_id,
                        callback_ordinal=callback_ordinal,
                        move_type=(
                            role.move_type
                            if expected_moves is None
                            else expected_moves[-1].move_type
                            if expected_moves
                            else None
                        ),
                        move_states=(MoveState.COMPLETED, MoveState.FAILED)
                        if delivery
                        else (MoveState.RUNNING,),
                        settings_plugin_ids=()
                        if memory_request is None
                        else memory_request.settings_plugin_ids,
                    )
                except BaseException:
                    profile._configuration.lease.fail_observation(observation)
                    raise
                facts = self._acquire_configuration_facts(profile, runtime, observation, request)
                try:
                    rows = self.require_closed_facts(facts, request=request)
                    self._require_memory_facts(live, memory_request, facts)
                    live._require_parent_facts(facts.job, facts.run, facts.delegation)
                    if live._require_turn_claim_rows(rows) != live._turn:
                        raise ValueError("function_tool_session_turn_changed")
                    state = facts.moves[-1].state if facts.moves else None
                    if delivery and (
                        any(move.state is not MoveState.COMPLETED for move in facts.moves[:-1])
                        or state is MoveState.FAILED
                        and role is not SequentialMoveRole.MEMORY_RECALL
                    ):
                        raise ValueError("function_tool_session_delivery_prefix_changed")
                    if expected_moves is None:
                        live._require_model_move_facts(
                            facts.moves[-1],
                            facts.move_prefix,
                            move_id,
                            callback_ordinal,
                            state if delivery else MoveState.RUNNING,
                            role=role,
                        )
                    elif facts.moves != expected_moves:
                        raise ValueError("function_tool_session_delivery_prefix_changed")
                    for capability, schema, digest, payload in authorities:
                        require_grant_facts(
                            facts,
                            caller,
                            capability,
                            RiskClass.HIGH,
                            schema,
                            digest,
                            payload,
                        )
                except ValueError, FunctionToolAdmissionError:
                    raise FunctionToolSessionUnavailable(
                        "function_tool_session_binding_changed"
                    ) from None
                live._require_live_worker(allow_ready=False)
                if boundary == 0:
                    self._require_callbacks_with_runtime(
                        live, facts, (), runtime=runtime, resolve_computer=not delivery
                    )
                elif pure_delivery:
                    with runtime.namespace_observation(facts.runtime_changes) as observed:
                        self._require_participant_callbacks(
                            live,
                            facts.delegation,
                            (),
                            runtime_observation=observed,
                            resolve_computer=False,
                        )
            return facts

    def _memory_request(self, live):
        if live._memory is None:
            return None
        request = live._memory.currentness._capture_pair_authority_request()
        if request.history != self.history:
            raise ValueError("function_tool_memory_history_changed")
        return request

    @staticmethod
    def _runtime_cursor(runtime, memory_request):
        return min(
            (runtime.cursor, *(() if memory_request is None else memory_request.runtime_cursors)),
            key=lambda cursor: cursor.sequence,
        )

    def _require_memory_facts(self, live, request, facts):
        """Memory policy consumes the Run's fresh grant and runtime rows."""
        from .currentness import (
            FunctionToolSessionUnavailable,
            _FunctionToolCurrentnessReadUnavailable,
        )

        if request is None:
            return
        grants = {item.selector: item for item in facts.grants}
        authority = RuntimeAuthorityFacts(
            replace(request, runtime_cursors=(facts.request.runtime_cursor,)),
            (facts.runtime_changes,),
            facts.settings,
            tuple(
                RuntimeScopedGrantFacts(
                    selector, grants[selector].record, grants[selector].event_revision
                )
                for selector in request.scoped_grants
            ),
            None,
            None,
        )
        state = live._memory.currentness.inspect_bound_memory_pair_currentness(
            binding=live._binding,
            authority_scope=live._authority,
            run_id=live._run.id,
            host_generation_id=live._binding.payload["host_generation_id"],
            authority_facts=authority,
        )
        if state is SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED:
            raise FunctionToolSessionUnavailable("function_tool_memory_changed")
        if state is not SEQUENTIAL_EXECUTION_CURRENT:
            raise _FunctionToolCurrentnessReadUnavailable("function_tool_memory_unavailable")

    def _require_callbacks_with_runtime(
        self, live, facts, sources, *, runtime, resolve_computer=True
    ):
        callback = self._require_participant_callbacks
        # Memory already consumed this operation's facts without a callback.
        # Remote and customized readers retain their original fresh dispatch.
        if (
            self._remote_context is None
            and uses_original_invocation_currentness(live)
            and getattr(callback, "__func__", None) is _ORIGINAL_PARTICIPANT_CALLBACKS
        ):
            with runtime.namespace_observation(facts.runtime_changes) as observed:
                callback(
                    live,
                    facts.delegation,
                    sources,
                    runtime_observation=observed,
                    resolve_computer=resolve_computer,
                )
        else:
            callback(live, facts.delegation, sources, resolve_computer=resolve_computer)

    def _require_participant_callbacks(
        self,
        live,
        delegation,
        sources,
        *,
        runtime_observation=None,
        resolve_computer=True,
        public_catalogs=None,
    ):
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolSessionUnavailable,
            _FunctionToolCurrentnessReadUnavailable,
        )
        from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
            SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
        )

        remote = self._remote_context
        if remote is not None:
            with self.storage.read("model_remote_authority_before") as phase:
                remote.require_in_session(phase.session)
        computer = live._computer.inspect_fixture_computer_currentness(
            binding=live._binding,
            authority_scope=live._authority,
            delegation=delegation,
            run_id=live._run.id,
            host_generation_id=live._binding.payload["host_generation_id"],
            output_flow_id=SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
            resolve_resource=resolve_computer,
            **({} if runtime_observation is None else {"runtime_observation": runtime_observation}),
        )
        if computer is SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED:
            raise FunctionToolSessionUnavailable("function_tool_session_computer_changed")
        if computer is not SEQUENTIAL_EXECUTION_CURRENT:
            raise _FunctionToolCurrentnessReadUnavailable(
                "function_tool_session_computer_unavailable"
            )
        _require_typed_authorizations(live._profile, selected=sources)
        observations = (
            {} if public_catalogs is None else public_catalogs[0].observations(*public_catalogs[1:])
        )
        from branespace.app.services.governance.connections.catalog.bindings import (
            _PUBLIC_CONTEXT_METHODS,
            PreparedRemoteFunctionTool,
        )

        prompt = getattr(self.storage, "_prompt_observations", None)
        for tool in live._profile.remote_tools:
            if tool.binding.digest in sources:
                read = tool._require_result_release_with_observations
                if (
                    prompt is not None
                    and public_catalogs is None
                    and type(tool) is PreparedRemoteFunctionTool
                    and tool._catalog._provider is prompt.provider
                    and all(
                        getattr(getattr(tool, name), "__func__", None) is method
                        for name, method in _PUBLIC_CONTEXT_METHODS
                    )
                ):
                    read(observations, _prompt_observations=prompt)
                else:
                    read(observations)
        if remote is not None:
            with self.storage.read("model_remote_authority_after") as phase:
                remote.require_in_session(phase.session)


_ORIGINAL_COMPOSITION_READERS = tuple(
    (name, getattr(SelectedFunctionToolCurrentness, name))
    for name in (
        "turn",
        "initial_composition",
        "composition",
        "require_profile_configuration",
        "observe_profile_configuration",
    )
)
_ORIGINAL_PARTICIPANT_CALLBACKS = SelectedFunctionToolCurrentness._require_participant_callbacks
_PUBLIC_CONTEXT_AUTHORIZATION = (_require_typed_authorizations, require_profile_tool_services)
_PUBLIC_CONTEXT_DISPATCH = tuple(
    (name, value)
    for name, value in vars(SelectedFunctionToolCurrentness).items()
    if type(value) in (FunctionType, staticmethod, classmethod, property)
)
_ORIGINAL_TERMINAL_LIFECYCLE = SelectedFunctionToolCurrentness.lifecycle


def uses_original_invocation_currentness(live):
    """Select the known inspection chain before either raw-fact owner acquires."""
    from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
        _CURRENTNESS_INSPECTION_IMPLEMENTATIONS,
        SequentialComputerCurrentnessProof,
    )

    from .currentness import (
        _INVOCATION_IMPLEMENTATIONS,
        _REVALIDATION_IMPLEMENTATIONS,
        FunctionToolRunCurrentness,
    )

    if type(live) is not FunctionToolRunCurrentness:
        return False
    computer, selected = live._computer, live._selected
    methods = (*_REVALIDATION_IMPLEMENTATIONS, *_INVOCATION_IMPLEMENTATIONS)
    return (
        type(selected) is SelectedFunctionToolCurrentness
        and all(
            getattr(getattr(selected, name), "__func__", None) is original
            for name, original in _ORIGINAL_COMPOSITION_READERS
        )
        and all(
            getattr(getattr(live, name), "__func__", None) is original for name, original in methods
        )
        and type(computer) is SequentialComputerCurrentnessProof
        and all(
            getattr(getattr(computer, name), "__func__", None) is original
            for name, original in _CURRENTNESS_INSPECTION_IMPLEMENTATIONS
        )
    )


@contextmanager
def invocation_parent_rows(live, phase, *, include_memory=False):
    """Share one set of raw rows within a native-guarded callback interval."""
    from branespace.app.services.agents.tools.execution.model_claim_inputs import (
        current_claim_inputs,
    )

    claim = current_claim_inputs(phase)
    if claim is not None and claim.rows.live is live:
        yield claim.rows
        claim.require()
        return
    turn, native = live._turn, phase.session.transactions._storage_phase
    # After owned writes, ordinary readers own freshness; never rebase admission.
    if (
        turn is None
        or turn.attachments
        or native is not None
        and native._accepted != native._initial
        or not uses_original_invocation_currentness(live)
    ):
        yield None
        return
    owner = _InvocationParentRows(live, phase, include_memory=include_memory)
    try:
        yield owner
        owner.require_native()
    finally:
        owner.close()


class _InvocationParentRows:
    def __init__(self, live, phase, *, include_memory=False):
        from branespace.app.services.agents.runs.sequential.memory.preparation.currentness import (
            invocation_memory_selectors,
        )

        self.live, self.phase, self.storage, self.selected = (
            live,
            phase,
            live._storage,
            live._selected,
        )
        self.session, self.scope, self.transactions = (
            phase.session,
            phase.scope,
            phase.session.transactions,
        )
        self.history, self.thread, self.closed, self.reading = (
            self.storage.history,
            get_ident(),
            False,
            False,
        )
        self.revision, self.facts, self.reader = None, None, None
        self.turn, self.binding, self.profile = live._turn, live._binding, live._profile
        self.execution_profile = self.selected._execution_profile
        memory = live._memory.currentness if include_memory and live._memory is not None else None
        self.request = FunctionToolInvocationCurrentnessRequest(
            self.history,
            live._job.id,
            live._run.id,
            live._delegation.delegation_id,
            self.turn.turn_id,
            self.turn.conversation_id,
            self.turn.accepted_event_sequence,
            self.turn.execution_profile,
            memory_authority=invocation_memory_selectors(memory),
        )
        self.require_current()
        self.checkpoint = self.transactions.phase_checkpoint(self.scope)

    def require_current(self):
        if (
            self.closed
            or get_ident() != self.thread
            or self.live._storage is not self.storage
            or self.live._selected is not self.selected
            or self.live._turn is not self.turn
            or self.live._binding is not self.binding
            or self.live._profile is not self.profile
            or self.storage.history != self.history
            or self.selected.history != self.history
            or self.selected.storage is not self.storage
            or self.selected._execution_profile != self.execution_profile
            or self.phase.session is not self.session
            or self.phase.scope is not self.scope
            or self.session.transactions is not self.transactions
        ):
            raise TransactionScopeError("Invocation facts changed their original host owner.")
        self.storage.require_phase(self.phase, scope=self.scope)
        self.live._check()
        if (self.live._job.id, self.live._run.id, self.live._delegation.delegation_id) != (
            self.request.job_id,
            self.request.run_id,
            self.request.delegation_id,
        ):
            raise TransactionScopeError("Invocation facts changed their original selectors.")

    def require_native(self):
        from branespace.app.services.agents.tools.execution.model_claim_inputs import (
            current_claim_inputs,
        )

        claim = current_claim_inputs(self.phase)
        if claim is not None and claim.rows is self:
            return
        self.require_current()
        self.transactions.require_phase_unchanged(self.scope, self.checkpoint)

    def read(self):
        self.require_current()
        if self.reading:
            raise TransactionScopeError("Invocation facts cannot reenter their acquisition.")
        self.reading = True
        try:
            reader = self.session.read_function_tool_invocation_currentness
            if self.facts is None:
                facts = reader(self.request, scope=self.scope, checkpoint=self.checkpoint)
            else:
                if reader != self.reader:
                    raise TransactionScopeError(
                        "Invocation facts reader changed during its interval."
                    )
                self.require_native()
                self.session.require_participants(self.scope)
                facts = detached_value(self.facts)
            self.require_current()
            self.require_facts(facts)
            if self.revision is not None and facts.revision != self.revision:
                raise TransactionScopeError("Invocation facts changed their storage revision.")
            if self.revision is None:
                self.revision = replace(facts.revision, identity=replace(facts.revision.identity))
                self.facts, self.reader = detached_value(facts), reader
            return facts
        finally:
            self.reading = False

    def require_facts(self, facts):
        _require_private_invocation_facts(facts, self.request, self.execution_profile)
        if facts.turn.turn.attachments:
            raise ValueError("function_tool_invocation_facts_invalid")

    def close(self):
        self.closed, self.revision, self.facts, self.reader = True, None, None, None


def _require_private_invocation_facts(facts, request, execution_profile):
    if (
        type(facts) is not FunctionToolInvocationCurrentnessFacts
        or facts.request != request
        or facts.history != request.history
        or facts.identity is None
        or facts.turn is None
        or facts.private_turn != facts.turn.turn
        or facts.conversation_ownership is None
    ):
        raise ValueError("function_tool_invocation_facts_invalid")
    facts.__post_init__()
    ownership, identity, turn = facts.conversation_ownership, facts.identity, facts.turn.turn
    if turn.execution_profile != execution_profile:
        raise ValueError("function_tool_invocation_profile_changed")
    if (
        turn.turn_id,
        turn.conversation_id,
        turn.accepted_event_sequence,
        turn.execution_profile,
    ) != (
        request.turn_id,
        request.conversation_id,
        request.accepted_event_sequence,
        request.execution_profile,
    ):
        raise ValueError("function_tool_invocation_turn_changed")
    if (ownership.resource_id, ownership.principal_id, ownership.private_space_id) != (
        turn.conversation_id,
        identity.principal_id,
        identity.private_space_id,
    ):
        raise ValueError("function_tool_invocation_private_scope_changed")
