"""Closed dispatch between two independent embedding contracts."""

from branespace.kernel.domain.models.model_embedding import (
    ModelEmbeddingRequest,
    ModelEmbeddingResponse,
    validate_model_embed_response_for_vector_space,
)
from branespace.kernel.domain.models.model_embedding_multimodal import (
    ModelMultimodalEmbeddingRequest,
    ModelMultimodalEmbeddingResponse,
    validate_model_embed_multimodal_response_for_vector_space,
)

from .binding_evidence import ModelEmbeddingOperationBindingContext
from .multimodal_binding import MultimodalEmbeddingTargetBinding


def request_for_child(*, child, text_inputs, material_inputs=None):
    if type(text_inputs) is not tuple or (material_inputs is not None and text_inputs):
        raise ValueError
    inputs = (
        [{"type": "text", "text": text} for text in text_inputs]
        if material_inputs is None
        else list(material_inputs)
    )
    return request_for_binding(
        child.binding,
        {
            "schema_version": 1,
            "input": inputs,
            "purpose": child.purpose,
            "model": {"requested_model_id": child.binding.model_id},
            "metadata": {},
        },
    )


def request_for_binding(binding, payload):
    if payload.get("model", {}).get("requested_model_id") != binding.model_id:
        raise ValueError("embedding model does not match its exact binding")
    if type(binding) is ModelEmbeddingOperationBindingContext:
        binding.__post_init__()
        return ModelEmbeddingRequest.from_payload(payload)
    if type(binding) is MultimodalEmbeddingTargetBinding:
        binding.__post_init__()
        request = ModelMultimodalEmbeddingRequest.from_payload(payload)
        if request.purpose == "retrieval_query" and any(
            item["type"] != "text" for item in request.payload["input"]
        ):
            raise ValueError("projection queries admit text only")
        return request
    raise ValueError("embedding contract unavailable")


def response_for_binding(binding, request, payload):
    if type(binding) is ModelEmbeddingOperationBindingContext:
        response = ModelEmbeddingResponse.from_payload(payload)
        validate_model_embed_response_for_vector_space(request, response, binding.vector_space)
        return response
    if type(binding) is MultimodalEmbeddingTargetBinding:
        response = ModelMultimodalEmbeddingResponse.from_payload(payload)
        validate_model_embed_multimodal_response_for_vector_space(
            request, response, binding.vector_space
        )
        return response
    raise ValueError("embedding contract unavailable")
