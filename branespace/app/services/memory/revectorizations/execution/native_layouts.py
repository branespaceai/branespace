"""Host composition of selected Memory maintenance; never plugin SQL or selection."""

from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.kernel.domain.extensions.runtime import Job, JobState
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    MEMORY_REVECTORIZE_JOB_TYPE,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner
from branespace.kernel.ports.memory.memory_revectorizations import (
    MemoryRevectorizeJobAuthorizationRecord,
)
from branespace.kernel.ports.memory.native_vector_layouts import (
    MEMORY_NATIVE_VECTOR_STEPS,
    MemoryNativeVectorIndexReceipt,
    MemoryNativeVectorJournalStep,
    MemoryNativeVectorLayoutProvisioner,
    MemoryNativeVectorLayoutReceipt,
    MemoryNativeVectorLayoutRequest,
    MemoryNativeVectorPreconditionUnavailable,
    MemoryNativeVectorStep,
)

from .reacquisition import _MemoryRevectorizationReacquiredProviderAttempt


def prepare_rebuild_generation(
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
    provisioner: MemoryNativeVectorLayoutProvisioner,
    *,
    build_index: bool = False,
) -> None:
    acquired = attempt.acquisition.authorization_record
    prepared = attempt.prepared_database
    provider = runtime_storage_provider(
        prepared._app_home, prepared._mounted_runtime.loading_result
    )
    with provider.session(readonly=True) as session, session.read_snapshot():
        current = session.memory_authorizations.get(acquired.job_id)
        if current != acquired:
            raise MemoryNativeVectorPreconditionUnavailable(
                "Memory preparation acquisition changed."
            )
        owner = MemoryCorpusOwner(acquired.provider_plugin_id, acquired.memory_scope_id)
        rebuild = session.memory_corpus.read_rebuild(owner=owner, job_id=acquired.job_id)
        if (
            rebuild is None
            or rebuild.state != ("ready" if build_index else "building")
            or rebuild.target.vector_space.payload != attempt.target_vector_space.payload
            or rebuild.target.desired_settings_revision
            != attempt.desired_embedding_settings_revision
        ):
            raise MemoryNativeVectorPreconditionUnavailable(
                "Memory preparation target is unavailable."
            )
    # The content snapshot has ended. Only the captured adapter opens its
    # separate maintenance connection; it revalidates store/history and Job.
    request = MemoryNativeVectorLayoutRequest(
        acquired.job_id,
        acquired.authorization_digest,
        acquired.acquisition_generation,
        rebuild.target.generation_pin,
    )
    if build_index:
        receipt = provisioner.build_rebuild_index(request)
        expected = MemoryNativeVectorIndexReceipt
    else:
        receipt = provisioner.prepare_rebuild_layout(request)
        expected = MemoryNativeVectorLayoutReceipt
    if type(receipt) is not expected or receipt.job_id != acquired.job_id:
        raise MemoryNativeVectorPreconditionUnavailable(
            "Memory preparation receipt is unavailable."
        )


def build_active_rebuild_native_request(
    storage_provider: ConversationStorageProvider,
    *,
    job_id: str,
    expected_authorization_digest: str | None = None,
    expected_acquisition_generation: int | None = None,
    expected_phase: str | None = None,
) -> tuple[MemoryRevectorizeJobAuthorizationRecord, MemoryNativeVectorLayoutRequest, str] | None:
    """Build one exact native layout request using the Job's existing acquisition generation."""
    with storage_provider.session(readonly=True) as session, session.read_snapshot():
        job = session.runtime.get_job(job_id)
        record = session.memory_authorizations.get(job_id)
        if (
            type(job) is not Job
            or job.job_type != MEMORY_REVECTORIZE_JOB_TYPE
            or job.state not in (JobState.QUEUED, JobState.RUNNING)
            or type(record) is not MemoryRevectorizeJobAuthorizationRecord
            or record.state is not MemoryRevectorizeJobAuthorizationState.ACTIVE
            or record.acquisition_generation < 1
        ):
            return None
        if (
            expected_authorization_digest is not None
            and record.authorization_digest != expected_authorization_digest
        ):
            return None
        if (
            expected_acquisition_generation is not None
            and record.acquisition_generation != expected_acquisition_generation
        ):
            return None
        owner = MemoryCorpusOwner(record.provider_plugin_id, record.memory_scope_id)
        rebuild = session.memory_corpus.read_rebuild(owner=owner, job_id=job_id)
        if rebuild is None or rebuild.state not in ("building", "ready"):
            return None
        if expected_phase is not None and rebuild.state != expected_phase:
            return None
        request = MemoryNativeVectorLayoutRequest(
            record.job_id,
            record.authorization_digest,
            record.acquisition_generation,
            rebuild.target.generation_pin,
        )
        return record, request, rebuild.state


def select_unsettled_native_step(
    steps: tuple[MemoryNativeVectorJournalStep, ...],
) -> MemoryNativeVectorJournalStep | None:
    """Return the earliest unsettled recorded DDL step in canonical order."""
    by_step = {item.step: item for item in steps}
    for name in MEMORY_NATIVE_VECTOR_STEPS:
        entry = by_step.get(name)
        if entry is not None and entry.completion_event_id is None:
            return entry
    return None


def find_recorded_native_step(
    steps: tuple[MemoryNativeVectorJournalStep, ...],
    *,
    step: MemoryNativeVectorStep,
) -> MemoryNativeVectorJournalStep | None:
    for item in steps:
        if item.step == step:
            return item
    return None
