"""Bounded inert input descriptions for native Core storage setup.

These fields describe non-secret destination values, not code, SQL or credential
authority. The admitted adapter still validates its complete destination.
"""

import re
from dataclasses import dataclass

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def _plain(value, limit, *, empty=False):
    return (
        type(value) is str
        and (empty or bool(value))
        and len(value) <= limit
        and value.strip() == value
        and not any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value)
    )


@dataclass(frozen=True, slots=True)
class StorageSetupField:
    key: str
    label: str
    kind: str
    default: str | int
    limit: int | None = None
    minimum: int | None = None
    maximum: int | None = None
    help: str = ""
    section: str = "connection"
    optional: bool = False
    choices: tuple[tuple[str, str], ...] = ()
    when: tuple[str, str] | None = None

    def __post_init__(self):
        if (
            type(self.key) is not str
            or re.fullmatch(r"[a-z][a-z0-9_]{0,63}", self.key) is None
            or self.key in {"schema", "runtime_secret_ref", "operator_secret_ref"}
            or not _plain(self.label, 160)
            or not _plain(self.help, 1024, empty=True)
            or type(self.section) is not str
            or self.section not in {"connection", "accounts", "security"}
            or type(self.optional) is not bool
            or (
                self.when is not None
                and (
                    type(self.when) is not tuple
                    or len(self.when) != 2
                    or not all(_plain(item, 64) for item in self.when)
                )
            )
        ):
            raise CoreStorageUnavailable("Storage setup field declaration is invalid.")
        if self.kind in {"text", "certificate"}:
            valid = (
                type(self.limit) is int
                and 1 <= self.limit <= (24576 if self.kind == "certificate" else 1024)
                and self.minimum is None
                and self.maximum is None
                and _plain(self.default, self.limit, empty=True)
            )
        elif self.kind == "choice":
            valid = (
                type(self.choices) is tuple
                and 1 <= len(self.choices) <= 8
                and all(
                    type(item) is tuple
                    and len(item) == 2
                    and _plain(item[0], 64)
                    and _plain(item[1], 160)
                    for item in self.choices
                )
                and len({item[0] for item in self.choices}) == len(self.choices)
                and self.default in {item[0] for item in self.choices}
                and self.limit is None
                and self.minimum is None
                and self.maximum is None
            )
        elif self.kind == "integer":
            valid = (
                self.limit is None
                and type(self.minimum) is int
                and type(self.maximum) is int
                and type(self.default) is int
                and 0 <= self.minimum <= self.default <= self.maximum <= 2**31 - 1
            )
        else:
            valid = False
        if not valid or (self.kind != "choice" and self.choices):
            raise CoreStorageUnavailable("Storage setup field declaration is invalid.")

    def to_payload(self):
        fields = {"key": self.key, "label": self.label, "kind": self.kind, "default": self.default}
        if self.help:
            fields["help"] = self.help
        if self.section != "connection":
            fields["section"] = self.section
        if self.optional:
            fields["optional"] = True
        if self.when is not None:
            fields["when"] = {"key": self.when[0], "value": self.when[1]}
        if self.kind == "choice":
            return {
                **fields,
                "choices": [{"value": value, "label": label} for value, label in self.choices],
            }
        if self.kind in {"text", "certificate"}:
            return {**fields, "limit": self.limit}
        return {**fields, "minimum": self.minimum, "maximum": self.maximum}

    @classmethod
    def from_payload(cls, value):
        try:
            args = dict(value)
            if "choices" in args:
                args["choices"] = tuple((item["value"], item["label"]) for item in args["choices"])
            if "when" in args:
                args["when"] = (args["when"]["key"], args["when"]["value"])
            result = cls(**args)
            if result.to_payload() != value:
                raise ValueError
            return result
        except TypeError, ValueError, KeyError:
            raise CoreStorageUnavailable("Storage setup field declaration is invalid.") from None

    def require_value(self, value):
        if self.kind in {"text", "certificate"}:
            valid = _plain(value, self.limit, empty=self.optional)
        elif self.kind == "choice":
            valid = value in {item[0] for item in self.choices}
        else:
            valid = type(value) is int and self.minimum <= value <= self.maximum
        if not valid:
            raise CoreStorageUnavailable("Storage setup destination field is invalid.")


def storage_setup_fields(value) -> tuple[StorageSetupField, ...]:
    if type(value) is not list or len(value) > 16:
        raise CoreStorageUnavailable("Storage setup field inventory is invalid.")
    result = tuple(StorageSetupField.from_payload(item) for item in value)
    if len({item.key for item in result}) != len(result):
        raise CoreStorageUnavailable("Storage setup field inventory is invalid.")
    return result
