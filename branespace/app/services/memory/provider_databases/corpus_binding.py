"""Host-captured Memory coordinates carried through the existing custody chain."""

from dataclasses import dataclass

from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner, MemoryObservationIdentity

from .corpus_controller import SelectedMemoryCorpusController
from .corpus_view import unavailable


@dataclass(frozen=True, slots=True, repr=False)
class MemoryCorpusOperationBinding:
    owner: MemoryCorpusOwner
    purpose: str
    operation_binding_digest: str
    generation_pin: str | None
    causal_exclusion_id: str
    observation: MemoryObservationIdentity | None

    def __post_init__(self):
        if (
            type(self.owner) is not MemoryCorpusOwner
            or self.purpose not in {"observe", "recall"}
            or (
                self.purpose == "observe"
                and type(self.observation) is not MemoryObservationIdentity
            )
            or (self.purpose == "recall" and self.observation is not None)
            or (
                self.observation is not None
                and (
                    self.observation.operation_binding_digest != self.operation_binding_digest
                    or self.observation.causal_exclusion_id != self.causal_exclusion_id
                )
            )
        ):
            raise unavailable()

    def require_participant(self, participant):
        if (
            self.owner.plugin_id != participant.provider.provider_plugin_id
            or self.owner.memory_scope_id != participant.selection.memory_scope.memory_scope_id
            or self.operation_binding_digest != participant.binding.digest
            or participant.provider.capability_name != "memory." + self.purpose
        ):
            raise unavailable()

    def open(self, prepared, *, require_authority, require_session_authority=None):
        if (
            self.owner.plugin_id != prepared.binding.provider_plugin_id
            or self.operation_binding_digest != prepared.binding.operation_binding_digest
            or prepared.binding.capability_name != "memory." + self.purpose
        ):
            raise unavailable()
        controller = SelectedMemoryCorpusController(
            storage_provider=runtime_storage_provider(
                prepared._app_home, prepared._mounted_runtime.loading_result
            ),
            owner=self.owner,
            purpose=self.purpose,
            generation_pin=self.generation_pin,
            causal_exclusion_id=self.causal_exclusion_id,
            observation=self.observation,
            require_authority=require_authority,
            require_session_authority=require_session_authority,
        )
        return controller.__enter__()


def observe_corpus_binding(participant, envelope, active_pin):
    from branespace.app.services.memory.operation_contracts.observations import (
        _SealedMemoryObserveEnvelope,
    )

    if type(envelope) is not _SealedMemoryObserveEnvelope:
        raise unavailable()
    envelope.__post_init__()
    return _binding(
        participant,
        "observe",
        active_pin,
        envelope.causal_exclusion_id,
        MemoryObservationIdentity(
            envelope.observation_id, participant.binding.digest, envelope.causal_exclusion_id
        ),
    )


def recall_corpus_binding(participant, causal_exclusion_id, active_pin):
    return _binding(participant, "recall", active_pin, causal_exclusion_id, None)


def _binding(participant, purpose, active_pin, causal_id, observation):
    binding = MemoryCorpusOperationBinding(
        MemoryCorpusOwner(
            participant.provider.provider_plugin_id,
            participant.selection.memory_scope.memory_scope_id,
        ),
        purpose,
        participant.binding.digest,
        None if active_pin is None else active_pin._reveal_for_same_provider_context(),
        causal_id,
        observation,
    )
    binding.require_participant(participant)
    return binding
