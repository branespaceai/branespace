"""Bind first-generation native preparation to one live Observe execution."""

from branespace.app.services.memory.operation_authority.invocation_events import _inspect_intent
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinState,
)
from branespace.app.services.memory.operation_invocations.observe_context_values import (
    _context_unavailable,
)
from branespace.app.services.memory.provider_databases.corpus_binding import observe_corpus_binding
from branespace.kernel.ports.memory.corpus import MemoryCorpusGeneration
from branespace.kernel.ports.memory.native_initial_layouts import (
    MemoryInitialVectorLayoutReceipt,
    MemoryInitialVectorLayoutRequest,
)


class InitialMemoryPreparation:
    def __init__(self, *, mounted_runtime, participant, envelope, intent):
        self.publication = mounted_runtime.loading_result._publication_metadata
        self.intent = _inspect_intent(intent)
        self.binding = observe_corpus_binding(participant, envelope, None)
        self._require_capture(mounted_runtime)
        self.port = self.publication.memory_native_vector_layouts
        self.response_space = None
        self.prepared = None
        self.attempted = False

    def _require_capture(self, mounted_runtime):
        intent = _inspect_intent(self.intent)
        publication = mounted_runtime.loading_result._publication_metadata
        if (
            publication is None
            or publication is not self.publication
            or publication.home != intent._app_home
            or publication.storage_provider is not intent._storage_provider
            or publication.history != intent._storage_history
            or intent._intent_event.payload["binding_digest"]
            != self.binding.operation_binding_digest
            or intent._intent_event.payload["selected_provider_plugin_id"]
            != self.binding.owner.plugin_id
            or intent._parent_operation_id != self.binding.causal_exclusion_id
        ):
            raise _context_unavailable()

    def matches_establishment(self, pin, digest, revision):
        if self.port is None:
            return True
        return self.prepared is not None and (
            self.prepared.generation_pin,
            self.prepared.vector_space.digest,
            self.prepared.desired_settings_revision,
        ) == (pin, digest, revision)

    def prepare(self, controller, *, generation):
        with controller._lock:
            controller._require_embedding_generation_access_locked(database_required=False)
            if (
                type(generation) is not MemoryCorpusGeneration
                or self.attempted
                or controller._embedding_generation_pin_state
                is not _MemoryActiveGenerationPinState.EMPTY
                or not controller._document_embedding_succeeded
                or generation.vector_space != self.response_space
                or generation.desired_settings_revision != controller._desired_embedding_revision
                or controller._database_in_flight
                or controller._retention_inference_in_flight
                or controller._document_embedding_in_flight
                or controller._native_preparation_in_flight
            ):
                controller._mark_failure_locked("provider_failed")
                raise _context_unavailable()
            self.attempted = True
            controller._native_preparation_in_flight = True
        uncertain = False
        try:
            self._require_current(controller)
            if self.port is not None:
                request = MemoryInitialVectorLayoutRequest(
                    self.intent._operation_id,
                    self.intent._intent_event.id,
                    self.binding.owner,
                    self.binding.observation,
                    generation,
                )
                uncertain = True
                receipt = self.port.prepare_initial_layout(request)
                if (
                    type(receipt) is not MemoryInitialVectorLayoutReceipt
                    or receipt.operation_id != request.operation_id
                ):
                    raise _context_unavailable()
                uncertain = False
            self._require_current(controller)
            with controller._lock:
                self.prepared = generation
        except Exception:
            with controller._lock:
                controller._mark_failure_locked("outcome_unknown" if uncertain else "unavailable")
            raise _context_unavailable() from None
        except BaseException as exc:
            with controller._lock:
                if uncertain:
                    controller._mark_failure_locked("outcome_unknown")
                controller._record_fatal_locked(exc)
            raise
        finally:
            with controller._lock:
                controller._native_preparation_in_flight = False

    def _require_current(self, controller):
        self._require_capture(controller._mounted_runtime)
        state = controller._revalidate_current_operation(expected_activity="native_preparation")
        if state is not None:
            with controller._lock:
                controller._mark_failure_locked(state)
            raise _context_unavailable()
