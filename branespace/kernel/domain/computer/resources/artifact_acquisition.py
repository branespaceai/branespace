"""Closed snapshot contract; neither acquisition nor a path authorizes disclosure."""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any

from branespace.kernel.domain.substrate.json_values import freeze_json_like

COMPUTER_ARTIFACT_ACQUISITION_CAPABILITY_NAME = "computer.artifact.acquire"
COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID = "computer.artifact.acquire.v1"
COMPUTER_ARTIFACT_ACQUISITION_STEWARD_PLUGIN_ID = "ai.branespace.core.computer_resources"
COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST = (
    "sha256:20ae5c0036089d3d222c8380468b17f77458b2d6e8dd5014b965200ab5438a82"
)
COMPUTER_ARTIFACT_ACQUISITION_MAX_BYTES = 16 * 1024 * 1024
COMPUTER_ARTIFACT_ACQUISITION_MAX_DEADLINE_NS = 120_000_000_000
COMPUTER_ARTIFACT_ACQUISITION_REASONS = frozenset(
    {
        "file_unavailable",
        "not_regular",
        "symlink_unsupported",
        "changed",
        "too_large",
        "cancelled",
        "deadline_exceeded",
        "unsupported_media",
    }
)


class ComputerArtifactAcquisitionValidationError(ValueError):
    """A fixed, content-free contract rejection."""


def _invalid() -> None:
    raise ComputerArtifactAcquisitionValidationError("computer artifact acquisition is invalid.")


def require_acquisition_maximum_bytes(value: Any) -> int:
    if type(value) is not int or not 0 < value <= COMPUTER_ARTIFACT_ACQUISITION_MAX_BYTES:
        _invalid()
    return value


def _object(value: Any, fields: set[str]) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or set(value) != fields:
        _invalid()
    return value


def _text(value: Any, maximum: int) -> str:
    if type(value) is not str or not value or any(not char.isprintable() for char in value):
        _invalid()
    try:
        if len(value.encode("utf-8", errors="strict")) > maximum:
            _invalid()
    except UnicodeEncodeError:
        _invalid()
    return value


@dataclass(frozen=True, slots=True, repr=False)
class ComputerArtifactAcquisitionRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = _object(self.payload, {"schema_version", "path"})
        if type(value["schema_version"]) is not int or value["schema_version"] != 1:
            _invalid()
        path = _text(value["path"], 4096)
        if not (PurePosixPath(path).is_absolute() or PureWindowsPath(path).is_absolute()):
            _invalid()
        object.__setattr__(self, "payload", freeze_json_like(dict(value)))

    @classmethod
    def from_payload(cls, value: Any) -> ComputerArtifactAcquisitionRequest:
        return cls(value)

    @property
    def path(self) -> str:
        return self.payload["path"]


@dataclass(frozen=True, slots=True, repr=False)
class ComputerArtifactAcquisitionResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        if not isinstance(self.payload, Mapping):
            _invalid()
        if type(self.payload.get("outcome")) is not str:
            _invalid()
        acquired = self.payload.get("outcome") == "acquired"
        value = _object(
            self.payload,
            {"schema_version", "outcome", "artifact" if acquired else "reason"},
        )
        if type(value["schema_version"]) is not int or value["schema_version"] != 1:
            _invalid()
        if acquired:
            _validate_artifact(value["artifact"])
        elif (
            type(value["outcome"]) is not str
            or value["outcome"] != "unavailable"
            or type(value["reason"]) is not str
            or value["reason"] not in COMPUTER_ARTIFACT_ACQUISITION_REASONS
        ):
            _invalid()
        object.__setattr__(self, "payload", freeze_json_like(dict(value)))

    @classmethod
    def from_payload(cls, value: Any) -> ComputerArtifactAcquisitionResponse:
        return cls(value)

    @property
    def outcome(self) -> str:
        return self.payload["outcome"]

    def require_maximum_bytes(self, maximum_bytes: int) -> None:
        maximum = require_acquisition_maximum_bytes(maximum_bytes)
        if self.outcome == "acquired" and self.payload["artifact"]["size_bytes"] > maximum:
            _invalid()


def _validate_artifact(value: Any) -> None:
    artifact = _object(value, {"display_name", "media_type", "size_bytes", "sha256", "data_base64"})
    name = _text(artifact["display_name"], 255)
    if (
        name != name.strip()
        or name in {".", ".."}
        or "/" in name
        or "\\" in name
        or unicodedata.normalize("NFC", name) != name
    ):
        _invalid()
    media = _text(artifact["media_type"], 127)
    if (
        re.fullmatch(r"[a-z0-9][a-z0-9!#$&^_.+-]{0,62}/[a-z0-9][a-z0-9!#$&^_.+-]{0,62}", media)
        is None
    ):
        _invalid()
    size = artifact["size_bytes"]
    if type(size) is not int or not 0 <= size <= COMPUTER_ARTIFACT_ACQUISITION_MAX_BYTES:
        _invalid()
    encoded = artifact["data_base64"]
    if type(encoded) is not str or len(encoded) > 4 * ((size + 2) // 3):
        _invalid()
    try:
        content = base64.b64decode(encoded, validate=True)
    except ValueError, UnicodeEncodeError, binascii.Error:
        _invalid()
    if (
        len(content) != size
        or base64.b64encode(content).decode("ascii") != encoded
        or type(artifact["sha256"]) is not str
        or artifact["sha256"] != "sha256:" + hashlib.sha256(content).hexdigest()
    ):
        _invalid()
