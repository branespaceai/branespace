"""Use the host-measured native input without rebuilding it during dispatch."""


def model_native_payload(context, core_payload, native_payload, *, model_revision=None):
    """Return the exact prepared payload when the host enabled context budgeting.

    Direct provider callers which have no preparation retain ordinary serialization.
    The host checks consumption before accepting a prepared invocation's response.
    """
    if getattr(context, "model_request_prepared", False) is True:
        return context.consume_prepared_model_request(core_payload, model_revision=model_revision)
    return native_payload


def requested_reasoning_effort(context, settings):
    """A profile override takes precedence over the current connection default."""
    from branespace.kernel.domain.models.reasoning import REASONING_EFFORTS

    preference = getattr(context, "model_reasoning_effort", None)
    if preference is None:
        preference = settings.get("reasoning_effort")
    if type(preference) is str and preference in REASONING_EFFORTS and preference != "default":
        return preference
    return None


def send_with_image_fallback(
    context,
    core_payload,
    native,
    *,
    alternative,
    image_supported,
    rejection,
    send,
    measure,
    revalidate,
    timeout,
    model_revision=None,
):
    """Allow one image-free alternative after a definitive model modality refusal.

    Revalidation may return the current model revision to bind the alternative's release.
    """
    from time import monotonic

    if alternative is None:
        return send(native, timeout)
    deadline = monotonic() + timeout
    if image_supported is not False:
        try:
            return send(native, timeout)
        except rejection:
            pass

    def remaining():
        seconds = deadline - monotonic()
        if seconds <= 0:
            raise TimeoutError("image input fallback deadline expired")
        return seconds

    if image_supported is not False:
        current_revision = revalidate(remaining())
        if isinstance(current_revision, str):
            if model_revision is not None and current_revision != model_revision:
                raise ValueError("model revision changed before image fallback")
            model_revision = current_revision
    if getattr(context, "model_request_prepared", False) is True:
        count = measure(alternative, remaining())
        alternative = context.consume_prepared_image_fallback(
            core_payload, alternative, count, model_revision=model_revision
        )
    return send(alternative, remaining())
