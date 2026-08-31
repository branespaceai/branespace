from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from threading import Lock
from typing import Any, NoReturn, final

from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.domain.substrate.secrets import (
    SecretValueValidationError,
    is_secret_key,
    validate_no_raw_secret_values,
    validate_requirement_name,
)

from .external_authority import (
    DomainRecordExternalAuthorityContractValidationError,
    validate_domain_record_external_authority_scope_payload,
)

DOMAIN_RECORD_EXTERNAL_AUTHORITY_PROVIDER_CONTEXT_SCHEMA_ID = (
    "domain.records.external_authority.provider_context.v1"
)

_AUTHORITY_COORDINATE_FIELDS = frozenset(
    {
        "declaring_plugin_id",
        "plugin_version",
        "manifest_digest",
        "runtime_artifact_revision",
        "settings_revision",
        "mode_id",
        "provider_id",
        "provider_plugin_id",
        "data_egress_class",
        "connection_type_id",
        "connection_type_digest",
        "connection_binding_digest",
        "authority_declaration_digest",
        "record_declaration_set_digest",
    }
)
_RECORD_DECLARATION_FIELDS = frozenset({"record_type_id", "declaration_digest"})
_IDENTIFIER_PATTERN = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*")


class DomainRecordExternalAuthorityProviderContextValidationError(ValueError):
    """Raised when host evidence cannot seal the narrow provider context."""


class DomainRecordExternalAuthorityProviderContextUnavailableError(RuntimeError):
    """Raised when a provider reads a context outside its callback lifetime."""


@final
class DomainRecordExternalAuthorityProviderContext:
    """Operation-scoped connection context exposed to one selected provider."""

    __slots__ = (
        "__authority_coordinate",
        "__connection_settings",
        "__record_declarations",
        "__secret_resolver",
        "__state",
    )

    def __init__(self) -> None:
        raise TypeError("DomainRecordExternalAuthorityProviderContext values must be host-sealed.")

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        del cls, kwargs
        raise TypeError("DomainRecordExternalAuthorityProviderContext cannot be subclassed.")

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("DomainRecordExternalAuthorityProviderContext is immutable.")

    @property
    def schema_id(self) -> str:
        return self.__state.read(DOMAIN_RECORD_EXTERNAL_AUTHORITY_PROVIDER_CONTEXT_SCHEMA_ID)

    @property
    def authority_coordinate(self) -> Mapping[str, Any]:
        return self.__state.read(self.__authority_coordinate)

    @property
    def record_declarations(self) -> tuple[Mapping[str, Any], ...]:
        return self.__state.read(self.__record_declarations)

    @property
    def connection_settings(self) -> Mapping[str, Any]:
        return self.__state.read(self.__connection_settings)

    def require_secret(self, requirement_name: str) -> str:
        try:
            requirement_name = validate_requirement_name(requirement_name)
        except ValueError as exc:
            raise DomainRecordExternalAuthorityProviderContextValidationError(str(exc)) from exc
        resolver = self.__state.read(self.__secret_resolver)
        try:
            value = resolver(requirement_name)
        except Exception:
            raise DomainRecordExternalAuthorityProviderContextUnavailableError(
                "required external domain-record connection secret is unavailable."
            ) from None
        if type(value) is not str or not value:
            raise DomainRecordExternalAuthorityProviderContextUnavailableError(
                "required external domain-record connection secret is unavailable."
            )
        return value

    def __repr__(self) -> str:
        return "<External domain-record authority provider context redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError("DomainRecordExternalAuthorityProviderContext cannot be copied.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("DomainRecordExternalAuthorityProviderContext cannot be copied.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("DomainRecordExternalAuthorityProviderContext cannot be pickled.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("DomainRecordExternalAuthorityProviderContext cannot be pickled.")

    def __getstate__(self) -> NoReturn:
        raise TypeError("DomainRecordExternalAuthorityProviderContext cannot be serialized.")


@final
class _DomainRecordExternalAuthorityProviderContextHostControl:
    __slots__ = ("__context", "__control_key", "__state")

    def __init__(self) -> None:
        raise TypeError("provider context host controls must be host-sealed.")

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        del cls, kwargs
        raise TypeError("provider context host controls cannot be subclassed.")

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("provider context host controls are immutable.")

    def __enter__(self) -> DomainRecordExternalAuthorityProviderContext:
        self.__state.enter(self.__control_key)
        return self.__context

    def __exit__(self, exception_type: object, exception: object, traceback: object) -> bool:
        del exception_type, exception, traceback
        self.__state.revoke(self.__control_key)
        return False

    def revoke(self) -> None:
        self.__state.revoke(self.__control_key)


class _ContextState:
    __slots__ = ("__active", "__control_key", "__entered", "__lock")

    def __init__(self, control_key: object) -> None:
        self.__active = True
        self.__entered = False
        self.__control_key = control_key
        self.__lock = Lock()

    def enter(self, control_key: object) -> None:
        with self.__lock:
            self._require_control(control_key)
            self._require_active()
            if self.__entered:
                raise DomainRecordExternalAuthorityProviderContextUnavailableError(
                    "external domain-record provider context callback is unavailable."
                )
            self.__entered = True

    def read(self, value: Any) -> Any:
        with self.__lock:
            self._require_active()
            if not self.__entered:
                raise DomainRecordExternalAuthorityProviderContextUnavailableError(
                    "external domain-record provider context callback is unavailable."
                )
            return value

    def revoke(self, control_key: object) -> None:
        with self.__lock:
            self._require_control(control_key)
            self.__active = False

    def _require_control(self, control_key: object) -> None:
        if control_key is not self.__control_key:
            raise DomainRecordExternalAuthorityProviderContextUnavailableError(
                "external domain-record provider context host control is unavailable."
            )

    def _require_active(self) -> None:
        if not self.__active:
            raise DomainRecordExternalAuthorityProviderContextUnavailableError(
                "external domain-record provider context is unavailable."
            )


def seal_domain_record_external_authority_provider_context(
    *,
    authority_coordinate: Mapping[str, Any],
    record_declarations: Sequence[Mapping[str, Any]],
    connection_settings: Mapping[str, Any],
    secret_resolver: Callable[[str], str],
) -> _DomainRecordExternalAuthorityProviderContextHostControl:
    coordinate = _authority_coordinate(authority_coordinate)
    declarations = _record_declarations(record_declarations)
    settings = _connection_settings(connection_settings)
    if not callable(secret_resolver):
        raise DomainRecordExternalAuthorityProviderContextValidationError(
            "secret_resolver must be callable."
        )
    control_key = object()
    state = _ContextState(control_key)
    context = object.__new__(DomainRecordExternalAuthorityProviderContext)
    for name, value in (
        ("authority_coordinate", coordinate),
        ("record_declarations", declarations),
        ("connection_settings", settings),
        ("secret_resolver", secret_resolver),
        ("state", state),
    ):
        object.__setattr__(
            context,
            f"_DomainRecordExternalAuthorityProviderContext__{name}",
            value,
        )
    control = object.__new__(_DomainRecordExternalAuthorityProviderContextHostControl)
    for name, value in (("context", context), ("control_key", control_key), ("state", state)):
        object.__setattr__(
            control,
            f"_DomainRecordExternalAuthorityProviderContextHostControl__{name}",
            value,
        )
    return control


def _authority_coordinate(value: Mapping[str, Any]) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or frozenset(value) != _AUTHORITY_COORDINATE_FIELDS:
        raise DomainRecordExternalAuthorityProviderContextValidationError(
            "authority_coordinate fields are invalid."
        )
    scope = {
        "schema_version": 1,
        "operations": sorted(
            {
                "query",
                "read",
                "semantic_snapshot",
                "create",
                "replace",
                "tombstone",
                "inspect_action",
            }
        ),
        **value,
    }
    try:
        validated = validate_domain_record_external_authority_scope_payload(scope)
    except DomainRecordExternalAuthorityContractValidationError as exc:
        raise DomainRecordExternalAuthorityProviderContextValidationError(str(exc)) from exc
    return freeze_json_like({key: validated[key] for key in _AUTHORITY_COORDINATE_FIELDS})


def _record_declarations(
    value: Sequence[Mapping[str, Any]],
) -> tuple[Mapping[str, Any], ...]:
    if isinstance(value, str | bytes | bytearray) or not isinstance(value, Sequence):
        raise DomainRecordExternalAuthorityProviderContextValidationError(
            "record_declarations must be a bounded sequence."
        )
    if not 1 <= len(value) <= 64:
        raise DomainRecordExternalAuthorityProviderContextValidationError(
            "record_declarations must contain one through 64 declarations."
        )
    items: list[Mapping[str, Any]] = []
    for item in value:
        if not isinstance(item, Mapping) or frozenset(item) != _RECORD_DECLARATION_FIELDS:
            raise DomainRecordExternalAuthorityProviderContextValidationError(
                "record_declaration fields are invalid."
            )
        _identifier("record_type_id", item["record_type_id"])
        _sha256("declaration_digest", item["declaration_digest"])
        items.append(freeze_json_like(dict(item)))
    identities = tuple(item["record_type_id"] for item in items)
    if tuple(sorted(identities)) != identities or len(set(identities)) != len(identities):
        raise DomainRecordExternalAuthorityProviderContextValidationError(
            "record_declarations must be unique and ordered by record_type_id."
        )
    return tuple(items)


def _connection_settings(value: Mapping[str, Any]) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise DomainRecordExternalAuthorityProviderContextValidationError(
            "connection_settings must be an object."
        )
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise DomainRecordExternalAuthorityProviderContextValidationError(
            "connection_settings must be JSON-compatible."
        ) from exc
    try:
        validate_no_raw_secret_values(compatible)
    except SecretValueValidationError as exc:
        raise DomainRecordExternalAuthorityProviderContextValidationError(
            "connection_settings contain forbidden secret-like values."
        ) from exc
    if not isinstance(compatible, dict) or _contains_secret_field(compatible):
        raise DomainRecordExternalAuthorityProviderContextValidationError(
            "connection_settings contain forbidden secret-like fields."
        )
    return freeze_json_like(compatible)


def _contains_secret_field(value: Any) -> bool:
    if isinstance(value, Mapping):
        return any(
            key in {"secret_ref", "secret_refs"}
            or is_secret_key(key)
            or _contains_secret_field(nested)
            for key, nested in value.items()
        )
    if isinstance(value, list):
        return any(_contains_secret_field(item) for item in value)
    return False


def _identifier(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or _IDENTIFIER_PATTERN.fullmatch(value) is None
        or len(value.encode("utf-8")) > 255
    ):
        raise DomainRecordExternalAuthorityProviderContextValidationError(
            f"{field_name} is invalid."
        )
    return value


def _sha256(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or len(value) != 71
        or not value.startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in value[7:])
    ):
        raise DomainRecordExternalAuthorityProviderContextValidationError(
            f"{field_name} is invalid."
        )
    return value


__all__ = (
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_PROVIDER_CONTEXT_SCHEMA_ID",
    "DomainRecordExternalAuthorityProviderContext",
    "DomainRecordExternalAuthorityProviderContextUnavailableError",
    "DomainRecordExternalAuthorityProviderContextValidationError",
    "seal_domain_record_external_authority_provider_context",
)
