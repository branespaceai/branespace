"""Structured content selectors and aligned results for selected storage."""

from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError


def selector_values(requests):
    return tuple(
        value
        for request in requests
        for value in (request.brane_id, request.schema_id, request.object_id.value)
    )


def require_aligned_rows(requests, records, ordinal):
    if len(records) != len(requests) or any(
        row[ordinal] != index for index, row in enumerate(records)
    ):
        raise ObjectStoreIntegrityError("Structured content batch differs from its selectors.")
