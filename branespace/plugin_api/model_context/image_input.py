"""Shared image-input negotiation for provider-owned message formats and counters."""

from time import monotonic

from .dispatch import send_with_image_fallback


def image_free_messages(
    native, *, is_image, messages="messages", parts="content", text_type="text"
):
    """Copy user messages with real text, preserving all other native request fields."""
    reduced = []
    changed = False
    for message in native.get(messages, ()):
        content = message.get(parts)
        if message.get("role") != "user" or not isinstance(content, list):
            reduced.append(message)
            continue
        retained = [part for part in content if not is_image(part)]
        if len(retained) == len(content):
            reduced.append(message)
            continue
        if not any(
            isinstance(part.get("text"), str)
            and part["text"].strip()
            and (text_type is None or part.get("type") == text_type)
            for part in retained
        ):
            return None
        notice = {"text": "[Image input unavailable for this model.]"}
        if text_type is not None:
            notice["type"] = text_type
        reduced.append({**message, parts: [*retained, notice]})
        changed = True
    return {**native, messages: reduced} if changed else None


def measure_image_input(native, alternative, *, measure, rejection, timeout, image_supported=None):
    """Select and measure the primary body, retaining at most one committed alternative."""
    if alternative is None:
        return native, None, measure(native, timeout)
    if image_supported is False:
        return alternative, None, measure(alternative, timeout)
    deadline = monotonic() + timeout
    try:
        measurement = measure(native, timeout)
    except rejection:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("image input measurement deadline expired") from None
        return alternative, None, measure(alternative, remaining)
    return native, alternative, measurement


def send_on_model_connection(
    context,
    core_payload,
    native,
    *,
    alternative,
    connection_type,
    connection,
    rejection,
    send,
    measure,
    timeout,
    image_supported=None,
    model_revision=None,
    verify_target=None,
):
    """Use a fresh grant on the same connection and deployment before a second send."""
    current = connection

    def revalidate(remaining):
        nonlocal current
        candidate = context.require_default_connection(connection_type)
        if candidate is not connection and (
            not getattr(connection, "connection_id", None)
            or getattr(candidate, "connection_id", None) != connection.connection_id
            or candidate.settings != connection.settings
        ):
            raise PermissionError("model connection changed")
        current = candidate
        if verify_target is not None:
            return verify_target(candidate, remaining)
        return None

    return send_with_image_fallback(
        context,
        core_payload,
        native,
        alternative=alternative,
        image_supported=image_supported,
        rejection=rejection,
        send=lambda body, left: send(current, body, left),
        measure=lambda body, left: measure(current, body, min(30, left)),
        revalidate=revalidate,
        timeout=timeout,
        model_revision=model_revision,
    )
