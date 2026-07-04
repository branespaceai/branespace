from __future__ import annotations

from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME

OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
OPENAI_PROVIDER_ID = "ai.branespace.provider.openai.default"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
OPENAI_PROVIDER_CLASS = "cloud_api"
OPENAI_DATA_EGRESS_CLASS = "external_provider"


def handle_model_infer(request, context):
    raise RuntimeError("OpenAI provider runtime is not implemented.")


def register(context) -> None:
    context.provide_capability(
        provider_id=OPENAI_PROVIDER_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class="high",
        handler=handle_model_infer,
    )
    context.declare_model_inference_authority(
        provider_id=OPENAI_PROVIDER_ID,
        provider_class=OPENAI_PROVIDER_CLASS,
        data_egress_class=OPENAI_DATA_EGRESS_CLASS,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
    )
