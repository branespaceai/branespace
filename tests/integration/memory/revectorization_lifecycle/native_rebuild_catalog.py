"""Transactional catalog fixture for Memory rebuild recovery tests."""

from __future__ import annotations


class _CatalogBackedNativeProvisioner:
    """Catalog-backed MemoryNativeVectorLayoutProvisioner double with canonical journal events.

    Mirrors PostgreSQL/Oracle _step semantics: durable intent precedes DDL,
    reconcile_rebuild_step verifies catalog presence without emitting DDL or bumping
    acquisition_generation, and absence/mismatch after recorded intent stays unresolved.
    """

    def __init__(
        self,
        *,
        storage_provider_factory,
        create_index_succeeds: bool = True,
        lose_index_ack: bool = True,
        create_table_succeeds: bool = True,
        create_grant_succeeds: bool = True,
        lose_ack_steps: set[str] | None = None,
        wrong_definition_steps: set[str] | None = None,
        catalog_read_error_steps: set[str] | None = None,
        readiness_error_steps: set[str] | None = None,
        precondition_error_on_layout: str | None = None,
        on_ddl=None,
        on_reconcile=None,
    ) -> None:
        self._storage_provider_factory = storage_provider_factory
        self.present: dict[str, bool] = {
            "table": False,
            "grant": False,
            "index": False,
        }
        self.succeeds: dict[str, bool] = {
            "table": create_table_succeeds,
            "grant": create_grant_succeeds,
            "index": create_index_succeeds,
        }
        self.lose_ack_steps: set[str] = (
            set(lose_ack_steps)
            if lose_ack_steps is not None
            else ({"index"} if lose_index_ack else set())
        )
        self.wrong_definition_steps: set[str] = set(wrong_definition_steps or ())
        self.catalog_read_error_steps: set[str] = set(catalog_read_error_steps or ())
        self.readiness_error_steps: set[str] = set(readiness_error_steps or ())
        self.precondition_error_on_layout = precondition_error_on_layout
        self.on_ddl = on_ddl
        self.on_reconcile = on_reconcile

        self.layout_calls = 0
        self.index_calls = 0
        self.reconcile_calls = 0
        self.inspect_calls = 0
        self.ddl_counts: dict[str, int] = {"table": 0, "grant": 0, "index": 0}
        self.journal: dict[tuple[str, str], dict[str, str | None]] = {}
        self.acquisitions: list[int] = []
        self.reconcile_acquisitions: list[int] = []
        self.layout_acquisitions: list[int] = []

    @property
    def ddl_builds(self) -> int:
        return self.ddl_counts["index"]

    @property
    def index_present(self) -> bool:
        return self.present["index"]

    @index_present.setter
    def index_present(self, value: bool) -> None:
        self.present["index"] = value

    def _append_event(self, request, *, step: str, phase: str) -> str:
        event_type = (
            "kernel.storage.native_vector_layout.entered.v1"
            if phase == "entered"
            else "kernel.storage.native_vector_layout.settled.v1"
        )
        with self._storage_provider_factory().session() as session, session.transaction() as scope:
            event = session.events.append_in_current_transaction(
                scope=scope,
                event_type=event_type,
                actor_id="local.node.operator",
                source="kernel.storage.native_vector_layout",
                payload={
                    "schema_version": 1,
                    "job_id": request.job_id,
                    "authorization_digest": request.authorization_digest,
                    "step": step,
                    "target_generation_pin": request.target_generation_pin,
                },
            )
            return event.id

    def _run_step(self, request, *, step: str) -> str:
        from branespace.kernel.ports.memory.native_vector_layouts import (
            MemoryNativeVectorOutcomeUnknown,
            MemoryNativeVectorReadinessUnavailable,
        )

        key = (request.job_id, step)
        entry = self.journal.get(key)
        if entry is None:
            intent_id = self._append_event(request, step=step, phase="entered")
            entry = {"intent_event_id": intent_id, "completion_event_id": None}
            self.journal[key] = entry
            self.ddl_counts[step] += 1
            if self.on_ddl is not None:
                self.on_ddl(step, request)
            if self.succeeds[step]:
                self.present[step] = True
            if step in self.lose_ack_steps or not self.succeeds[step]:
                raise MemoryNativeVectorOutcomeUnknown(
                    f"synthetic lost {step} acknowledgement", reason="unconfirmed"
                )
        if entry["completion_event_id"] is not None:
            if step == "index" and step in self.readiness_error_steps:
                raise MemoryNativeVectorReadinessUnavailable("synthetic readiness failure")
            return entry["completion_event_id"]
        if step in self.catalog_read_error_steps:
            raise MemoryNativeVectorOutcomeUnknown(
                "synthetic catalog read error", reason="catalog_read_error"
            )
        if step in self.wrong_definition_steps:
            raise MemoryNativeVectorOutcomeUnknown(
                "synthetic mismatched definition", reason="mismatched"
            )
        if not self.present[step]:
            raise MemoryNativeVectorOutcomeUnknown(
                f"{step} absent after recorded intent", reason="unconfirmed"
            )
        if step == "index" and step in self.readiness_error_steps:
            raise MemoryNativeVectorReadinessUnavailable("synthetic readiness failure")
        completion_id = self._append_event(request, step=step, phase="settled")
        entry["completion_event_id"] = completion_id
        return completion_id

    def prepare_initial_layout(self, request):
        raise AssertionError("unexpected prepare_initial_layout call")

    def prepare_rebuild_layout(self, request):
        from branespace.kernel.ports.memory.native_vector_layouts import (
            MemoryNativeVectorLayoutReceipt,
            MemoryNativeVectorPreconditionUnavailable,
        )

        self.layout_calls += 1
        self.layout_acquisitions.append(request.acquisition_generation)
        if self.precondition_error_on_layout is not None:
            raise MemoryNativeVectorPreconditionUnavailable(self.precondition_error_on_layout)
        self._run_step(request, step="table")
        completion = self._run_step(request, step="grant")
        return MemoryNativeVectorLayoutReceipt(request.job_id, "sha256:" + "1" * 64, completion)

    def build_rebuild_index(self, request):
        from branespace.kernel.ports.memory.native_vector_layouts import (
            MemoryNativeVectorIndexReceipt,
        )

        self.index_calls += 1
        self.acquisitions.append(request.acquisition_generation)
        completion = self._run_step(request, step="index")
        return MemoryNativeVectorIndexReceipt(request.job_id, "sha256:" + "2" * 64, completion)

    def inspect_rebuild_journal(self, request):
        from branespace.kernel.ports.memory.native_vector_layouts import (
            MEMORY_NATIVE_VECTOR_STEPS,
            MemoryNativeVectorJournalStep,
        )

        self.inspect_calls += 1
        steps = []
        for step in MEMORY_NATIVE_VECTOR_STEPS:
            entry = self.journal.get((request.job_id, step))
            if entry is not None:
                steps.append(
                    MemoryNativeVectorJournalStep(
                        job_id=request.job_id,
                        step=step,
                        request_digest="sha256:" + "1" * 64,
                        intent_event_id=entry["intent_event_id"],
                        completion_event_id=entry["completion_event_id"],
                    )
                )
        return tuple(steps)

    def reconcile_rebuild_step(self, request, *, step):
        from branespace.kernel.ports.memory.native_vector_layouts import (
            MemoryNativeVectorOutcomeUnknown,
            MemoryNativeVectorPreconditionUnavailable,
            MemoryNativeVectorReadinessUnavailable,
            MemoryNativeVectorStepReceipt,
        )

        self.reconcile_calls += 1
        self.reconcile_acquisitions.append(request.acquisition_generation)
        if self.on_reconcile is not None:
            self.on_reconcile(step, request)
        entry = self.journal.get((request.job_id, step))
        if entry is None:
            raise MemoryNativeVectorPreconditionUnavailable("intent missing")
        if step in self.catalog_read_error_steps:
            raise MemoryNativeVectorOutcomeUnknown(
                "synthetic catalog read error", reason="catalog_read_error"
            )
        if step in self.wrong_definition_steps:
            raise MemoryNativeVectorOutcomeUnknown(
                "synthetic mismatched definition", reason="mismatched"
            )
        if not self.present[step]:
            raise MemoryNativeVectorOutcomeUnknown(
                f"{step} absent after recorded intent", reason="unconfirmed"
            )
        if step == "index" and step in self.readiness_error_steps:
            raise MemoryNativeVectorReadinessUnavailable("synthetic readiness failure")
        completion = entry["completion_event_id"]
        if completion is None:
            completion = self._append_event(request, step=step, phase="settled")
            entry["completion_event_id"] = completion
        return MemoryNativeVectorStepReceipt(
            job_id=request.job_id,
            step=step,
            request_digest="sha256:" + "1" * 64,
            intent_event_id=entry["intent_event_id"],
            completion_event_id=completion,
        )
