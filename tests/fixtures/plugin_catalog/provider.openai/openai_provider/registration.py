"""Register exact OpenAI contracts, authorities, and discovery facets."""

from branespace.plugin_api.contracts.models.embed_v1 import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.plugin_api.contracts.models.infer_contextual_v1 import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
)
from branespace.plugin_api.contracts.models.infer_v1 import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.plugin_api.contracts.tools.image_generate_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
    IMAGE_GENERATE_CONTRACT_DIGEST,
    IMAGE_GENERATE_CONTRACT_ID,
    IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.plugin_api.contracts.tools.web_search_v1 import (
    WEB_SEARCH_CAPABILITY_NAME,
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
    WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID,
)

from . import (
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_DATA_EGRESS_CLASS,
    OPENAI_EMBEDDING_PROVIDER_ID,
    OPENAI_PROVIDER_CLASS,
    OPENAI_PROVIDER_ID,
    handle_image_generate,
    handle_model_embed,
    handle_model_infer,
    handle_web_search,
    resolve_openai_account_catalog,
    resolve_openai_embedding_options,
    resolve_openai_image_generation_options,
    resolve_openai_inference_options,
    resolve_openai_web_search_options,
)
from .discovery import OPENAI_IMAGE_GENERATION_PROVIDER_ID, OPENAI_WEB_SEARCH_PROVIDER_ID


def register(context) -> None:
    from openai_function_tools import register_tool_contracts
    from openai_structured_outputs import register_structured_contract

    from .context import ACCOUNTING_METHOD, CONTEXT_FACTS, prepare_model_request

    context.provide_capability(
        provider_id=OPENAI_PROVIDER_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class="high",
        handler=handle_model_infer,
        model_request_preparer=prepare_model_request,
    )
    declare_context = getattr(context, "declare_static_model_context", None)
    if declare_context is not None:
        declare_context(
            provider_id=OPENAI_PROVIDER_ID,
            facts=CONTEXT_FACTS,
            accounting_method=ACCOUNTING_METHOD,
        )
    context.declare_provider_contract(
        provider_id=OPENAI_PROVIDER_ID,
        steward_plugin_id=MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_INFER_CONTRACT_ID,
        contract_digest=MODEL_INFER_CONTRACT_DIGEST,
    )
    context.declare_provider_contract(
        provider_id=OPENAI_PROVIDER_ID,
        steward_plugin_id=MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
        contract_digest=MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    )
    context.declare_model_inference_authority(
        provider_id=OPENAI_PROVIDER_ID,
        provider_class=OPENAI_PROVIDER_CLASS,
        data_egress_class=OPENAI_DATA_EGRESS_CLASS,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
    )
    register_tool_contracts(context, provider_id=OPENAI_PROVIDER_ID)
    register_structured_contract(context, provider_id=OPENAI_PROVIDER_ID)
    context.declare_model_provider_options(
        provider_id=OPENAI_PROVIDER_ID,
        resolver=resolve_openai_inference_options,
    )
    context.declare_model_provider_account_catalog(
        provider_id=OPENAI_PROVIDER_ID,
        resolver=resolve_openai_account_catalog,
    )
    context.provide_capability(
        provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        risk_class="high",
        handler=handle_model_embed,
    )
    context.declare_provider_contract(
        provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
        steward_plugin_id=MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_EMBED_CONTRACT_ID,
        contract_digest=MODEL_EMBED_CONTRACT_DIGEST,
    )
    context.declare_model_embedding_authority(
        provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
        provider_class=OPENAI_PROVIDER_CLASS,
        data_egress_class=OPENAI_DATA_EGRESS_CLASS,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
    )
    context.declare_model_provider_options(
        provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
        resolver=resolve_openai_embedding_options,
    )
    context.provide_capability(
        provider_id=OPENAI_IMAGE_GENERATION_PROVIDER_ID,
        capability_name=IMAGE_GENERATE_CAPABILITY_NAME,
        risk_class="high",
        handler=handle_image_generate,
    )
    context.declare_provider_contract(
        provider_id=OPENAI_IMAGE_GENERATION_PROVIDER_ID,
        steward_plugin_id=IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=IMAGE_GENERATE_CONTRACT_ID,
        contract_digest=IMAGE_GENERATE_CONTRACT_DIGEST,
    )
    context.declare_agent_tool_authority(
        provider_id=OPENAI_IMAGE_GENERATION_PROVIDER_ID,
        capability_name=IMAGE_GENERATE_CAPABILITY_NAME,
        provider_class=OPENAI_PROVIDER_CLASS,
        data_egress_class=OPENAI_DATA_EGRESS_CLASS,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
    )
    context.declare_agent_tool_provider_options(
        provider_id=OPENAI_IMAGE_GENERATION_PROVIDER_ID,
        capability_name=IMAGE_GENERATE_CAPABILITY_NAME,
        resolver=resolve_openai_image_generation_options,
        catalog_provider_id=OPENAI_PROVIDER_ID,
    )
    context.provide_capability(
        provider_id=OPENAI_WEB_SEARCH_PROVIDER_ID,
        capability_name=WEB_SEARCH_CAPABILITY_NAME,
        risk_class="high",
        handler=handle_web_search,
    )
    context.declare_provider_contract(
        provider_id=OPENAI_WEB_SEARCH_PROVIDER_ID,
        steward_plugin_id=WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=WEB_SEARCH_CONTRACT_ID,
        contract_digest=WEB_SEARCH_CONTRACT_DIGEST,
    )
    context.declare_agent_tool_authority(
        provider_id=OPENAI_WEB_SEARCH_PROVIDER_ID,
        capability_name=WEB_SEARCH_CAPABILITY_NAME,
        provider_class=OPENAI_PROVIDER_CLASS,
        data_egress_class=OPENAI_DATA_EGRESS_CLASS,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
    )
    context.declare_agent_tool_provider_options(
        provider_id=OPENAI_WEB_SEARCH_PROVIDER_ID,
        capability_name=WEB_SEARCH_CAPABILITY_NAME,
        resolver=resolve_openai_web_search_options,
        catalog_provider_id=OPENAI_PROVIDER_ID,
    )
