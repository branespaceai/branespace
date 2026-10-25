"""Use the host-measured native input without rebuilding it during dispatch."""


def model_native_payload(context, core_payload, native_payload, *, model_revision=None):
    """Return the exact prepared payload when the host enabled context budgeting.

    Direct provider callers which have no preparation retain ordinary serialization.
    The host checks consumption before accepting a prepared invocation's response.
    """
    if getattr(context, "model_request_prepared", False) is True:
        return context.consume_prepared_model_request(core_payload, model_revision=model_revision)
    return native_payload
