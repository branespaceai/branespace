"""Provider discovery: recommendations, account visibility, and unknown native compatibility."""

from __future__ import annotations

import copy
import hashlib
import time
from collections import OrderedDict
from collections.abc import Mapping
from concurrent.futures import Future
from threading import Lock

from branespace.plugin_api.contracts.models.embed_v1 import MODEL_EMBED_CAPABILITY_NAME
from branespace.plugin_api.contracts.models.infer_v1 import MODEL_INFER_CAPABILITY_NAME
from branespace.plugin_api.contracts.tools.image_generate_v2 import IMAGE_GENERATE_CAPABILITY_NAME
from branespace.plugin_api.contracts.tools.web_search_v1 import WEB_SEARCH_CAPABILITY_NAME

OPENAI_IMAGE_GENERATION_PROVIDER_ID = "ai.branespace.provider.openai.image_generation"
OPENAI_WEB_SEARCH_PROVIDER_ID = "ai.branespace.provider.openai.web_search"

OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
OPENAI_PROVIDER_ID = "ai.branespace.provider.openai.default"
OPENAI_EMBEDDING_PROVIDER_ID = "ai.branespace.provider.openai.embedding"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
OPENAI_PROVIDER_CLASS = "cloud_api"
OPENAI_DATA_EGRESS_CLASS = "external_provider"
OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
OPENAI_EMBEDDINGS_URL = "https://api.openai.com/v1/embeddings"
OPENAI_MODELS_URL = "https://api.openai.com/v1/models"
OPENAI_INFERENCE_TIMEOUT_SECONDS = 300
OPENAI_EMBEDDING_TIMEOUT_SECONDS = 30
OPENAI_NATIVE_TOOL_TIMEOUT_SECONDS = 300
OPENAI_CATALOG_TIMEOUT_SECONDS = 10
OPENAI_CATALOG_MAX_RESPONSE_BYTES = 4 * 1024 * 1024
OPENAI_EMBEDDING_PREPROCESSING_ID = "openai.embedding.raw_text.v1"
OPENAI_EMBEDDING_MODELS = (
    ("text-embedding-3-small", 1_536),
    ("text-embedding-3-large", 3_072),
)
MODEL_PROVIDER_OPTIONS_SCHEMA_ID = "model.provider_options.v1"
MODEL_PROVIDER_ACCOUNT_CATALOG_QUERY_SCHEMA_ID = "model.provider_account_catalog.query.v1"
MODEL_PROVIDER_ACCOUNT_CATALOG_SCHEMA_ID = "model.provider_account_catalog.v1"
AGENT_TOOL_PROVIDER_OPTIONS_QUERY_SCHEMA_ID = "agent.tool.provider_options.query.v2"
AGENT_TOOL_PROVIDER_OPTIONS_SCHEMA_ID = "agent.tool.provider_options.v2"
_OPENAI_EMBEDDING_DIMENSIONS = dict(OPENAI_EMBEDDING_MODELS)
_MODEL_PROVIDER_OPTIONS_MAX_OPTIONS = 256


class OpenAIProviderRuntimeError(RuntimeError):
    """Raised for sanitized OpenAI provider runtime failures."""


def resolve_openai_inference_options(query, context):
    from .model_evidence import text_responses_model_ids

    del context
    return _openai_model_options_envelope(
        query=query,
        provider_id=OPENAI_PROVIDER_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        supported_models=text_responses_model_ids(),
        embedding_dimensions=None,
        explicit_model_predicate=_openai_responses_model_id_supported,
    )


def resolve_openai_embedding_options(query, context):
    del context
    return _openai_model_options_envelope(
        query=query,
        provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        supported_models=tuple(model_id for model_id, _dimensions in OPENAI_EMBEDDING_MODELS),
        embedding_dimensions=_OPENAI_EMBEDDING_DIMENSIONS,
        explicit_model_predicate=None,
    )


def resolve_openai_image_generation_options(query, context):
    del context
    return _openai_agent_tool_options_envelope(
        query=query,
        provider_id=OPENAI_IMAGE_GENERATION_PROVIDER_ID,
        capability_name=IMAGE_GENERATE_CAPABILITY_NAME,
    )


def resolve_openai_web_search_options(query, context):
    del context
    return _openai_agent_tool_options_envelope(
        query=query,
        provider_id=OPENAI_WEB_SEARCH_PROVIDER_ID,
        capability_name=WEB_SEARCH_CAPABILITY_NAME,
    )


def resolve_openai_account_catalog(query, context):
    # Require current scoped connection/secret access on every request, even a hit.
    from . import _get_openai_json, _openai_organization_id

    max_models = _openai_account_catalog_query(query)
    connection = context.require_bound_connection()
    connection_id = connection.connection_id
    if type(connection_id) is not str or not connection_id:
        raise OpenAIProviderRuntimeError("provider model catalog connection was invalid")
    organization_id = _openai_organization_id(connection.settings)
    api_key = connection.require_secret("api_key").reveal()
    key = (
        OPENAI_MODELS_URL,
        connection_id,
        organization_id,
        hashlib.sha256(api_key.encode()).digest(),
    )

    def load():
        response = _get_openai_json(
            url=OPENAI_MODELS_URL,
            api_key=api_key,
            organization_id=organization_id,
            timeout=OPENAI_CATALOG_TIMEOUT_SECONDS,
            max_response_bytes=OPENAI_CATALOG_MAX_RESPONSE_BYTES,
        )
        return _openai_account_catalog_envelope(
            response, max_models=_MODEL_PROVIDER_OPTIONS_MAX_OPTIONS
        )

    envelope = _cached_account_catalog(key, load)
    envelope["models"] = envelope["models"][:max_models]
    return envelope


def resolve_openai_embedding_target(model_id: str) -> dict[str, object]:
    try:
        dimensions = _OPENAI_EMBEDDING_DIMENSIONS[model_id]
    except KeyError, TypeError:
        raise OpenAIProviderRuntimeError("OpenAI embedding model is unsupported") from None
    return {
        "revision_kind": "provider_managed",
        "revision_id": model_id,
        "dimensions": dimensions,
        "query_preprocessing_id": OPENAI_EMBEDDING_PREPROCESSING_ID,
        "document_preprocessing_id": OPENAI_EMBEDDING_PREPROCESSING_ID,
        "normalization": "unit_l2",
    }


def _openai_model_options_envelope(
    *,
    query,
    provider_id: str,
    capability_name: str,
    supported_models: tuple[str, ...],
    embedding_dimensions: Mapping[str, int] | None,
    explicit_model_predicate,
) -> dict[str, object]:
    from .model_evidence import supports_image_input

    requested_model_id, max_options = _openai_model_options_query(query)
    selected_models = (
        supported_models[:max_options] if requested_model_id is None else (requested_model_id,)
    )

    options: list[dict[str, object]] = []
    for model_id in selected_models:
        # Inference is a pass-through to the Responses API. An exact requested id
        # is adapter-supported, not a claim about the configured account's entitlement.
        available = model_id in supported_models or (
            requested_model_id is not None
            and explicit_model_predicate is not None
            and explicit_model_predicate(model_id)
        )
        resolved_target = None
        if available and embedding_dimensions is not None:
            resolved_target = resolve_openai_embedding_target(model_id)
        option = {
            "model_id": model_id,
            "availability": "available" if available else "unavailable",
            "resolved_target": resolved_target,
        }
        if (
            available
            and capability_name == MODEL_INFER_CAPABILITY_NAME
            and getattr(query, "include_input_support", False) is True
            and (supported := supports_image_input(model_id)) is not None
        ):
            option["supports_image_input"] = supported
        options.append(option)
    return {
        "schema_id": MODEL_PROVIDER_OPTIONS_SCHEMA_ID,
        "provider_id": provider_id,
        "capability_name": capability_name,
        "options": tuple(options),
    }


def _openai_model_options_query(query) -> tuple[str | None, int]:
    try:
        requested_model_id = query.requested_model_id
        max_options = query.max_options
    except AttributeError:
        raise OpenAIProviderRuntimeError("invalid model provider options query") from None
    if type(max_options) is not int or not 1 <= max_options <= _MODEL_PROVIDER_OPTIONS_MAX_OPTIONS:
        raise OpenAIProviderRuntimeError("invalid model provider options query")
    if requested_model_id is not None and (
        type(requested_model_id) is not str
        or not requested_model_id
        or requested_model_id != requested_model_id.strip()
        or len(requested_model_id) > 255
        or any(0xD800 <= ord(character) <= 0xDFFF for character in requested_model_id)
    ):
        raise OpenAIProviderRuntimeError("invalid model provider options query")
    return requested_model_id, max_options


def _openai_agent_tool_options_envelope(
    *,
    query,
    provider_id: str,
    capability_name: str,
) -> dict[str, object]:
    from .model_evidence import native_model_availability, native_model_suggestions

    requested_model_id, limit = _openai_agent_tool_options_query(query)
    tool = "image_generation" if capability_name == IMAGE_GENERATE_CAPABILITY_NAME else "web_search"
    selected_models = (
        native_model_suggestions(tool)[:limit]
        if requested_model_id is None
        else (requested_model_id,)
    )
    return {
        "schema_id": AGENT_TOOL_PROVIDER_OPTIONS_SCHEMA_ID,
        "schema_version": 2,
        "provider_id": provider_id,
        "provider_plugin_id": OPENAI_PLUGIN_ID,
        "capability_name": capability_name,
        "options": [
            {
                "model_id": model_id,
                "availability": native_model_availability(model_id),
            }
            for model_id in selected_models
        ],
    }


def _openai_agent_tool_options_query(query) -> tuple[str | None, int]:
    if not isinstance(query, Mapping):
        raise OpenAIProviderRuntimeError("invalid Agent tool provider options query") from None
    value = dict(query)
    if set(value) != {
        "schema_id",
        "schema_version",
        "requested_model_id",
        "max_options",
    }:
        raise OpenAIProviderRuntimeError("invalid Agent tool provider options query")
    schema_id = value["schema_id"]
    schema_version = value["schema_version"]
    requested_model_id = value["requested_model_id"]
    max_options = value["max_options"]
    if (
        schema_id != AGENT_TOOL_PROVIDER_OPTIONS_QUERY_SCHEMA_ID
        or type(schema_version) is not int
        or schema_version != 2
        or type(max_options) is not int
        or not 1 <= max_options <= _MODEL_PROVIDER_OPTIONS_MAX_OPTIONS
    ):
        raise OpenAIProviderRuntimeError("invalid Agent tool provider options query")
    if requested_model_id is not None and (
        type(requested_model_id) is not str
        or not requested_model_id
        or requested_model_id != requested_model_id.strip()
        or len(requested_model_id) > 255
        or any(0xD800 <= ord(character) <= 0xDFFF for character in requested_model_id)
    ):
        raise OpenAIProviderRuntimeError("invalid Agent tool provider options query")
    return requested_model_id, max_options


def _openai_account_catalog_query(query) -> int:
    try:
        schema_id = query.schema_id
        max_models = query.max_models
    except AttributeError:
        raise OpenAIProviderRuntimeError("invalid model provider account catalog query") from None
    if (
        schema_id != MODEL_PROVIDER_ACCOUNT_CATALOG_QUERY_SCHEMA_ID
        or type(schema_id) is not str
        or type(max_models) is not int
        or not 1 <= max_models <= _MODEL_PROVIDER_OPTIONS_MAX_OPTIONS
    ):
        raise OpenAIProviderRuntimeError("invalid model provider account catalog query")
    return max_models


def _openai_account_catalog_envelope(
    response: Mapping[str, object],
    *,
    max_models: int,
) -> dict[str, object]:
    from .model_evidence import text_responses_model_ids

    if type(response) is not dict or response.get("object") != "list":
        raise OpenAIProviderRuntimeError("provider model catalog was invalid")
    data = response.get("data")
    if type(data) is not list:
        raise OpenAIProviderRuntimeError("provider model catalog was invalid")
    models: list[dict[str, object]] = []
    recommended = set(text_responses_model_ids())
    seen_model_ids: set[str] = set()
    for raw_model in data:
        if type(raw_model) is not dict or raw_model.get("object") != "model":
            raise OpenAIProviderRuntimeError("provider model catalog was invalid")
        model_id = raw_model.get("id")
        if (
            type(model_id) is not str
            or not model_id
            or model_id != model_id.strip()
            or len(model_id) > 255
            or any(0xD800 <= ord(character) <= 0xDFFF for character in model_id)
            or model_id in seen_model_ids
        ):
            raise OpenAIProviderRuntimeError("provider model catalog was invalid")
        seen_model_ids.add(model_id)
        owned_by = raw_model.get("owned_by")
        if owned_by is not None and (
            type(owned_by) is not str
            or not owned_by
            or owned_by != owned_by.strip()
            or len(owned_by) > 255
            or any(0xD800 <= ord(character) <= 0xDFFF for character in owned_by)
        ):
            raise OpenAIProviderRuntimeError("provider model catalog was invalid")
        created_at = raw_model.get("created")
        if created_at is not None and (
            type(created_at) is not int or created_at < 0 or created_at > 9_999_999_999
        ):
            raise OpenAIProviderRuntimeError("provider model catalog was invalid")
        if model_id in recommended:
            classification = "recommended"
        elif _openai_responses_model_id_supported(model_id):
            classification = "adapter_supported"
        else:
            classification = "account_available"
        models.append(
            {
                "model_id": model_id,
                "classification": classification,
                "owned_by": owned_by,
                "created_at": created_at,
            }
        )
    classification_order = {
        "recommended": 0,
        "adapter_supported": 1,
        "account_available": 2,
    }
    models.sort(
        key=lambda model: (
            classification_order[model["classification"]],
            model["model_id"],
        )
    )
    return {
        "schema_id": MODEL_PROVIDER_ACCOUNT_CATALOG_SCHEMA_ID,
        "provider_id": OPENAI_PROVIDER_ID,
        "capability_name": MODEL_INFER_CAPABILITY_NAME,
        "models": tuple(models[:max_models]),
    }


def _openai_responses_model_id_supported(model_id: object) -> bool:
    from .model_evidence import text_responses_support

    if type(model_id) is not str:
        return False
    published = text_responses_support(model_id)
    if published is not None:
        return published
    if model_id.startswith(
        (
            "gpt-image-",
            "gpt-audio-",
            "gpt-realtime-",
            "gpt-4o-audio-",
            "gpt-4o-realtime-",
            "gpt-4o-transcribe",
            "gpt-4o-mini-transcribe",
            "gpt-4o-mini-tts",
        )
    ):
        return False
    return model_id.startswith(("gpt-", "o1", "o3", "o4"))


_CATALOG_TTL_SECONDS = 60.0
_CATALOG_CACHE_LIMIT = 8
_CATALOG_LOCK = Lock()
_CATALOG_CACHE = OrderedDict()
_CATALOG_IN_FLIGHT = {}


def _cached_account_catalog(key, load):
    with _CATALOG_LOCK:
        cached = _CATALOG_CACHE.get(key)
        if cached is not None and time.monotonic() < cached[0]:
            _CATALOG_CACHE.move_to_end(key)
            return copy.deepcopy(cached[1])
        _CATALOG_CACHE.pop(key, None)
        flight = _CATALOG_IN_FLIGHT.get(key)
        owner = flight is None
        if owner:
            if len(_CATALOG_IN_FLIGHT) >= _CATALOG_CACHE_LIMIT:
                raise OpenAIProviderRuntimeError("provider model catalog is busy")
            flight = Future()
            _CATALOG_IN_FLIGHT[key] = flight
    if not owner:
        try:
            return copy.deepcopy(flight.result(timeout=OPENAI_CATALOG_TIMEOUT_SECONDS + 1))
        except TimeoutError:
            raise OpenAIProviderRuntimeError("provider model catalog wait expired") from None
    try:
        result = load()
    except BaseException as error:
        with _CATALOG_LOCK:
            _CATALOG_IN_FLIGHT.pop(key, None)
            flight.set_exception(error)
        raise
    with _CATALOG_LOCK:
        _CATALOG_CACHE[key] = (time.monotonic() + _CATALOG_TTL_SECONDS, result)
        _CATALOG_CACHE.move_to_end(key)
        while len(_CATALOG_CACHE) > _CATALOG_CACHE_LIMIT:
            _CATALOG_CACHE.popitem(last=False)
        _CATALOG_IN_FLIGHT.pop(key, None)
        flight.set_result(result)
    return copy.deepcopy(result)
