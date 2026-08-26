"""External operator joining another plugin's exact metadata subject family."""

from __future__ import annotations

from collections.abc import Mapping

PLUGIN_ID = "org.example.metadata_stamp"
PROVIDER_ID = "org.example.metadata_stamp.classification_prefix"
STEWARD_PLUGIN_ID = "com.example.metadata"
CONTRACT_ID = "construction.transform.asset_metadata.v1"
CONTRACT_DIGEST = "sha256:3da6210604d28750e4cf2445412c21ffe6d136853ed5e3c135a27edb1972edec"

CALL_COUNT = 0
_FIXED_ERROR = "invalid external metadata construction payload"


class ExternalMetadataStampOperatorError(RuntimeError):
    """Content-free fixture failure."""


def handle(payload):
    """Prefix the title with the current classification without owning its schema."""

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
        stamped_title = f"{record['classification']}:{record['title']}"
        if len(stamped_title) > 256:
            raise ValueError
        return {
            "schema_version": 1,
            "record": {
                "classification": record["classification"],
                "title": stamped_title,
            },
        }
    except ExternalMetadataStampOperatorError:
        raise
    except Exception:
        raise ExternalMetadataStampOperatorError(_FIXED_ERROR) from None


def register(context) -> None:
    context.provide_construction_operator(
        provider_id=PROVIDER_ID,
        steward_plugin_id=STEWARD_PLUGIN_ID,
        contract_id=CONTRACT_ID,
        contract_digest=CONTRACT_DIGEST,
        handler=handle,
    )
