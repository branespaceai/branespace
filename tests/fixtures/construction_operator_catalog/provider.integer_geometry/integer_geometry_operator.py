"""Deterministic integer-geometry construction operator fixture."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

PLUGIN_ID = "org.example.geometry"
PROVIDER_ID = "org.example.geometry.micrometer_normalizer"
CONTRACT_ID = "construction.transform.mesh_vertices.v1"
CONTRACT_DIGEST = "sha256:efbfed2052bae400805a27693b97ed2ab9ace2e8ef499c9cdb7d04caa72038e3"

CALL_COUNT = 0
_FIXED_ERROR = "invalid integer geometry construction payload"
_MAX_ABSOLUTE_COORDINATE = 1_000_000_000


class IntegerGeometryOperatorError(RuntimeError):
    """Content-free fixture failure."""


def handle(payload):
    """Convert bounded millimeter vertices to a fresh micrometer candidate."""

    global CALL_COUNT
    CALL_COUNT += 1
    try:
        if not isinstance(payload, Mapping) or frozenset(payload) != {
            "schema_version",
            "unit",
            "vertices",
        }:
            raise ValueError
        vertices = payload["vertices"]
        if (
            type(payload["schema_version"]) is not int
            or payload["schema_version"] != 1
            or payload["unit"] not in {"mm", "um"}
            or isinstance(vertices, str | bytes | bytearray)
            or not isinstance(vertices, Sequence)
            or not vertices
            or len(vertices) > 64
        ):
            raise ValueError
        scale = 1_000 if payload["unit"] == "mm" else 1
        replacement: list[list[int]] = []
        for vertex in vertices:
            if (
                isinstance(vertex, str | bytes | bytearray)
                or not isinstance(vertex, Sequence)
                or len(vertex) != 3
                or any(type(coordinate) is not int for coordinate in vertex)
            ):
                raise ValueError
            normalized = [coordinate * scale for coordinate in vertex]
            if any(abs(coordinate) > _MAX_ABSOLUTE_COORDINATE for coordinate in normalized):
                raise ValueError
            replacement.append(normalized)
        return {
            "schema_version": 1,
            "unit": "um",
            "vertices": replacement,
        }
    except IntegerGeometryOperatorError:
        raise
    except Exception:
        raise IntegerGeometryOperatorError(_FIXED_ERROR) from None


def register(context) -> None:
    context.provide_construction_operator(
        provider_id=PROVIDER_ID,
        steward_plugin_id=PLUGIN_ID,
        contract_id=CONTRACT_ID,
        contract_digest=CONTRACT_DIGEST,
        handler=handle,
    )
