"""Compose admitted native layout work before model dispatch and finalization."""

from branespace.kernel.ports.relevance.native_vector_layouts import (
    NativeVectorIndexReceipt,
    NativeVectorLayoutReceipt,
    NativeVectorLayoutRequest,
    NativeVectorLayoutUnavailable,
)


def prepare_native_projection(owner, record, prepared, *, build=False):
    provisioner = owner._native_vector_layouts
    if provisioner is None:
        return
    descriptor = record.ranking_descriptor
    space = prepared.provider_plan.document_embedding_child.binding.vector_space
    with owner._read_storage() as storage:
        owner._require_authorization(prepared.maintenance_authority_scope, storage=storage)
        capabilities = storage.source.session.message_vectors.native_index_capabilities()
    matched = tuple(
        value
        for value in capabilities
        if value.index_kind_id == descriptor.index_kind_id
        and value.index_kind_digest == descriptor.index_kind_digest
        and value.supports(space)
    )
    if not matched:
        return  # Provider-owned exact recipes require no native objects.
    if len(matched) != 1:
        raise NativeVectorLayoutUnavailable("Native projection profile is ambiguous.")
    request = NativeVectorLayoutRequest(
        record.job_id, record.authorization_digest, record.acquisition_generation, space
    )
    owner._require_authorization(prepared.maintenance_authority_scope)
    receipt = (
        provisioner.build_message_index(request)
        if build
        else provisioner.prepare_message_layout(request)
    )
    expected = NativeVectorIndexReceipt if build else NativeVectorLayoutReceipt
    if type(receipt) is not expected or receipt.job_id != record.job_id:
        raise NativeVectorLayoutUnavailable("Native projection preparation is unavailable.")
    owner._require_authorization(prepared.maintenance_authority_scope)
