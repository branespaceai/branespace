"""One connection-scoped Web invocation with a captured provider action budget."""

from openai_responses_tools import (
    OpenAINativeToolTranslationError,
    parse_web_search_request,
    report_web_search_budget_overrun,
    report_web_search_discarded_actions,
    web_search_request_payload,
    web_search_response_payload,
)

from .discovery import (
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_NATIVE_TOOL_TIMEOUT_SECONDS,
    OPENAI_RESPONSES_URL,
)


def execute_web_search(request, context, *, post_response, organization_id_from_settings):
    search_request = parse_web_search_request(request.payload)
    connection = context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
    budget = connection.settings.get("web_search_action_budget", 8)
    if type(budget) is not int or not 1 <= budget <= 32:
        raise OpenAINativeToolTranslationError("invalid web search action budget")
    organization_id = organization_id_from_settings(connection.settings)
    api_key = connection.require_secret("api_key").reveal()
    provider_payload = web_search_request_payload(search_request, max_tool_calls=budget)
    provider_payload["stream"] = True
    provider_response = post_response(
        url=OPENAI_RESPONSES_URL,
        payload=provider_payload,
        api_key=api_key,
        organization_id=organization_id,
        timeout=OPENAI_NATIVE_TOOL_TIMEOUT_SECONDS,
        context=context,
        emit_text_deltas=False,
    )
    report_web_search_budget_overrun(request, provider_response, requested_max_tool_calls=budget)
    result = web_search_response_payload(provider_response, request=search_request)
    report_web_search_discarded_actions(request, provider_response)
    return result
