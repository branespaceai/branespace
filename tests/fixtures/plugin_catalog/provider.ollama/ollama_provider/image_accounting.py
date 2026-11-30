"""Explicit image token estimates for endpoints without an image tokenizer.

Image encodings are transport bytes, not text tokens. The per-image reserve is
an exposed estimate; exact-model overrides are independent of context capacity.
The immutable native request and any eligible text alternative are measured independently.
"""

import json

from branespace.plugin_api.model_context import native_request_bytes

DEFAULT_IMAGE_TOKEN_ESTIMATE = 4096


def image_token_estimate(settings, model):
    default = settings.get("image_token_estimate", DEFAULT_IMAGE_TOKEN_ESTIMATE)
    value = settings.get("image_token_estimates", "{}")
    if type(value) is not str or len(value) > 65536:
        raise ValueError("invalid image accounting settings")

    def unique(pairs):
        result = {}
        for key, item in pairs:
            if key in result:
                raise ValueError("duplicate image accounting setting")
            result[key] = item
        return result

    values = json.loads(value, object_pairs_hook=unique)
    if (
        type(values) is not dict
        or len(values) > 256
        or any(
            type(key) is not str or not key or key != key.strip() or len(key) > 255
            for key in values
        )
        or any(
            type(item) is not int or not 1 <= item <= 2**53 - 1
            for item in (default, *values.values())
        )
    ):
        raise ValueError("invalid image accounting settings")
    return values.get(model, default)


def estimate_input_tokens(native, settings):
    # Copy just for measurement. The caller seals the original complete request.
    measured = json.loads(native_request_bytes(native))
    count = 0
    for message in (measured, *measured.get("messages", ())):
        images = message.get("images", ())
        if images:
            count += len(images)
            message["images"] = ["<image>"] * len(images)
    reserve = image_token_estimate(settings, native["model"]) if count else 0
    return len(native_request_bytes(measured)) + count * reserve


def without_images(native):
    messages = native.get("messages")
    if messages is None:
        if not native.get("images") or not native["prompt"].strip():
            return None
        reduced = {key: value for key, value in native.items() if key != "images"}
        reduced["prompt"] += "\n\n[Image input unavailable for this model.]"
        return reduced
    reduced = []
    changed = False
    for message in messages:
        if message.get("role") == "user" and message.get("images"):
            if not message["content"].strip():
                return None
            text_message = {key: value for key, value in message.items() if key != "images"}
            text_message["content"] += "\n\n[Image input unavailable for this model.]"
            reduced.append(text_message)
            changed = True
        else:
            reduced.append(message)
    return {**native, "messages": reduced} if changed else None
