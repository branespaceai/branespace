"""Deterministic structured-metadata construction operator fixture."""

from __future__ import annotations

from collections.abc import Mapping

PLUGIN_ID = "com.example.metadata"
PROVIDER_ID = "com.example.metadata.shared_projection"
CONTRACT_ID = "construction.transform.asset_metadata.v1"
CONTRACT_DIGEST = "sha256:3da6210604d28750e4cf2445412c21ffe6d136853ed5e3c135a27edb1972edec"

CALL_COUNT = 0
_FIXED_ERROR = "invalid structured metadata construction payload"


class StructuredMetadataOperatorError(RuntimeError):
    """Content-free fixture failure."""


def handle(payload):
    """Return a fresh local-disclosure candidate without mutating the input."""

    global CALL_COUNT
    CALL_COUNT += 1
    try:
        if not isinstance(payload, Mapping) or frozenset(payload) != {
            "schema_version",
            "record",
        }:
            raise ValueError
        record = payload["record"]
        if (
            type(payload["schema_version"]) is not int
            or payload["schema_version"] != 1
            or not isinstance(record, Mapping)
            or frozenset(record) != {"classification", "title"}
            or record["classification"] not in {"internal", "shared"}
            or type(record["title"]) is not str
            or not record["title"]
        ):
            raise ValueError
        return {
            "schema_version": 1,
            "record": {
                "classification": "shared",
                "title": record["title"],
            },
        }
    except StructuredMetadataOperatorError:
        raise
    except Exception:
        raise StructuredMetadataOperatorError(_FIXED_ERROR) from None


def web_mount():
    """Inert marker proving one mixed plugin may also contribute a web app."""

    return {"surface_id": "com.example.metadata.app"}


def register(context) -> None:
    context.provide_construction_operator(
        provider_id=PROVIDER_ID,
        steward_plugin_id=PLUGIN_ID,
        contract_id=CONTRACT_ID,
        contract_digest=CONTRACT_DIGEST,
        handler=handle,
    )
