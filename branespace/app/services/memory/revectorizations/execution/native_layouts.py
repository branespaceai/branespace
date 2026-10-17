"""Host composition of selected Memory maintenance; never plugin SQL or selection."""

from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner
from branespace.kernel.ports.memory.native_vector_layouts import (
    MemoryNativeVectorIndexReceipt,
    MemoryNativeVectorLayoutProvisioner,
    MemoryNativeVectorLayoutReceipt,
    MemoryNativeVectorLayoutRequest,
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
            raise CoreStorageUnavailable("Memory preparation acquisition changed.")
        owner = MemoryCorpusOwner(acquired.provider_plugin_id, acquired.memory_scope_id)
        rebuild = session.memory_corpus.read_rebuild(owner=owner, job_id=acquired.job_id)
        if (
            rebuild is None
            or rebuild.state != ("ready" if build_index else "building")
            or rebuild.target.vector_space.payload != attempt.target_vector_space.payload
            or rebuild.target.desired_settings_revision
            != attempt.desired_embedding_settings_revision
        ):
            raise CoreStorageUnavailable("Memory preparation target is unavailable.")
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
        raise CoreStorageUnavailable("Memory preparation receipt is unavailable.")
