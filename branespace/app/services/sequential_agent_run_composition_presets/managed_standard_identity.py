from __future__ import annotations

from uuid import NAMESPACE_URL, uuid5

from branespace.kernel.domain.agents.presets.composition_presets import validate_preset_id

_STANDARD_SEQUENTIAL_PRESET_ID_NAME = (
    "https://branespace.ai/ids/onboarding/standard-sequential-preset/v1/"
)


def standard_sequential_preset_id(inference_preset_id: str) -> str:
    """Return the host-owned sequential preset identity for one inference default."""

    exact_inference_preset_id = validate_preset_id(inference_preset_id)
    return (
        "preset_"
        + uuid5(
            NAMESPACE_URL,
            _STANDARD_SEQUENTIAL_PRESET_ID_NAME + exact_inference_preset_id,
        ).hex
    )
