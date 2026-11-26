"""Private host-authored provenance for one computer provider supervisor."""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable
from types import CodeType
from typing import Any, NoReturn, final

from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_MAX_IDENTIFIER_BYTES,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    validate_runtime_artifact_paths,
)

__all__: tuple[str, ...] = ()

_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_ACCEPTED_CONTRACT_IDENTITIES = frozenset(
    (
        (
            COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
        ),
        (
            COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
        ),
    )
)
_MISSING = object()
_FORBIDDEN_CALLBACK_CODE_FLAGS = (
    inspect.CO_VARARGS
    | inspect.CO_VARKEYWORDS
    | inspect.CO_COROUTINE
    | inspect.CO_GENERATOR
    | inspect.CO_ASYNC_GENERATOR
)


@final
class ComputerSupervisorLaunchRecipe:
    """Sealed primitive identity fields; never a callback or transport frame."""

    __slots__ = (
        "_activated_manifest_digest",
        "_capability_name",
        "_contract_digest",
        "_contract_id",
        "_provider_id",
        "_provider_plugin_id",
        "_runtime_artifact_paths",
        "_runtime_artifact_revision",
        "_runtime_entrypoint",
        "_steward_plugin_id",
        "_artifact_acquisition_provider_id",
        "_confined_posix_folder_reads",
    )

    def __init__(
        self,
        *,
        provider_id: str,
        provider_plugin_id: str,
        capability_name: str,
        activated_manifest_digest: str,
        runtime_artifact_revision: str,
        runtime_artifact_paths: tuple[str, ...],
        runtime_entrypoint: str,
        steward_plugin_id: str,
        contract_id: str,
        contract_digest: str,
        artifact_acquisition_provider_id: str | None = None,
        confined_posix_folder_reads: bool = False,
    ) -> None:
        exact_provider_id = _require_identifier("provider_id", provider_id)
        exact_plugin_id = _require_identifier("provider_plugin_id", provider_plugin_id)
        acquisition_id = artifact_acquisition_provider_id
        if (
            type(confined_posix_folder_reads) is not bool
            or confined_posix_folder_reads
            and (
                acquisition_id is None
                or contract_id != COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID
            )
        ):
            raise ValueError("Folder reads require a POSIX computer and an acquisition provider.")
        if acquisition_id is not None:
            acquisition_id = _require_identifier("artifact_acquisition_provider_id", acquisition_id)
            if acquisition_id in {exact_provider_id, exact_plugin_id}:
                raise ValueError("computer acquisition provider identity is invalid.")
        exact_capability_name = _require_identifier("capability_name", capability_name)
        if exact_capability_name != COMPUTER_EXECUTE_CAPABILITY_NAME:
            raise ValueError("computer supervisor launch recipe must provide computer.execute.")
        manifest_digest = _require_digest(
            "activated_manifest_digest",
            activated_manifest_digest,
        )
        artifact_revision = _require_digest(
            "runtime_artifact_revision",
            runtime_artifact_revision,
        )
        artifact_paths = validate_runtime_artifact_paths(runtime_artifact_paths)
        if not artifact_paths:
            raise ValueError("computer supervisor launch recipe requires runtime artifacts.")
        entrypoint = _require_text("runtime_entrypoint", runtime_entrypoint)
        steward_id = _require_identifier("steward_plugin_id", steward_plugin_id)
        exact_contract_id = _require_identifier("contract_id", contract_id)
        exact_contract_digest = _require_digest("contract_digest", contract_digest)
        if (steward_id, exact_contract_id, exact_contract_digest) not in (
            _ACCEPTED_CONTRACT_IDENTITIES
        ):
            raise ValueError("computer supervisor launch recipe contract is not accepted.")

        object.__setattr__(self, "_provider_id", exact_provider_id)
        object.__setattr__(self, "_provider_plugin_id", exact_plugin_id)
        object.__setattr__(self, "_capability_name", exact_capability_name)
        object.__setattr__(self, "_activated_manifest_digest", manifest_digest)
        object.__setattr__(self, "_runtime_artifact_revision", artifact_revision)
        object.__setattr__(self, "_runtime_artifact_paths", artifact_paths)
        object.__setattr__(self, "_runtime_entrypoint", entrypoint)
        object.__setattr__(self, "_steward_plugin_id", steward_id)
        object.__setattr__(self, "_contract_id", exact_contract_id)
        object.__setattr__(self, "_contract_digest", exact_contract_digest)
        object.__setattr__(self, "_artifact_acquisition_provider_id", acquisition_id)
        object.__setattr__(self, "_confined_posix_folder_reads", confined_posix_folder_reads)

    @property
    def confined_posix_folder_reads(self) -> bool:
        return self._confined_posix_folder_reads

    @property
    def artifact_acquisition_provider_id(self) -> str | None:
        return self._artifact_acquisition_provider_id

    @property
    def provider_id(self) -> str:
        return self._provider_id

    @property
    def provider_plugin_id(self) -> str:
        return self._provider_plugin_id

    @property
    def capability_name(self) -> str:
        return self._capability_name

    @property
    def activated_manifest_digest(self) -> str:
        return self._activated_manifest_digest

    @property
    def runtime_artifact_revision(self) -> str:
        return self._runtime_artifact_revision

    @property
    def runtime_artifact_paths(self) -> tuple[str, ...]:
        return self._runtime_artifact_paths

    @property
    def runtime_entrypoint(self) -> str:
        return self._runtime_entrypoint

    @property
    def steward_plugin_id(self) -> str:
        return self._steward_plugin_id

    @property
    def contract_id(self) -> str:
        return self._contract_id

    @property
    def contract_digest(self) -> str:
        return self._contract_digest

    @property
    def contract_sidecar_identity(self) -> tuple[str, str, str]:
        return (self.steward_plugin_id, self.contract_id, self.contract_digest)

    @property
    def runtime_artifact_snapshot_identity(self) -> tuple[str, str, tuple[str, ...]]:
        """Return the exact immutable tuple a clean worker must independently match."""

        return (
            self.provider_plugin_id,
            self.runtime_artifact_revision,
            self.runtime_artifact_paths,
        )

    def __repr__(self) -> str:
        return "<Computer supervisor launch recipe>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("computer supervisor launch recipes are immutable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("computer supervisor launch recipes are process-local.")

    def __copy__(self) -> NoReturn:
        raise TypeError("computer supervisor launch recipes are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("computer supervisor launch recipes are process-local.")


def rematerialize_computer_supervisor_launch_recipe(
    recipe: ComputerSupervisorLaunchRecipe,
) -> ComputerSupervisorLaunchRecipe:
    if type(recipe) is not ComputerSupervisorLaunchRecipe:
        raise TypeError("computer supervisor launch recipe is malformed.")
    return ComputerSupervisorLaunchRecipe(
        provider_id=object.__getattribute__(recipe, "provider_id"),
        provider_plugin_id=object.__getattribute__(recipe, "provider_plugin_id"),
        capability_name=object.__getattribute__(recipe, "capability_name"),
        activated_manifest_digest=object.__getattribute__(
            recipe,
            "activated_manifest_digest",
        ),
        runtime_artifact_revision=object.__getattribute__(
            recipe,
            "runtime_artifact_revision",
        ),
        runtime_artifact_paths=object.__getattribute__(recipe, "runtime_artifact_paths"),
        runtime_entrypoint=object.__getattribute__(recipe, "runtime_entrypoint"),
        steward_plugin_id=object.__getattribute__(recipe, "steward_plugin_id"),
        contract_id=object.__getattribute__(recipe, "contract_id"),
        contract_digest=object.__getattribute__(recipe, "contract_digest"),
        artifact_acquisition_provider_id=object.__getattribute__(
            recipe, "artifact_acquisition_provider_id"
        ),
        confined_posix_folder_reads=recipe.confined_posix_folder_reads,
    )


def validate_computer_resource_resolver(resolver: Callable[[], Any]) -> None:
    _require_exact_python_callback(
        resolver,
        positional_argument_count=0,
        subject="computer resource resolver",
    )


def validate_computer_execution_handler(handler: Callable[..., Any]) -> None:
    _require_exact_python_callback(
        handler,
        positional_argument_count=2,
        subject="computer execution handler",
    )


def _require_exact_python_callback(
    value: Any,
    *,
    positional_argument_count: int,
    subject: str,
) -> CodeType:
    if inspect.isfunction(value):
        function = value
        implicit_bound_arguments = 0
    elif (
        inspect.ismethod(value)
        and value.__self__ is not None
        and inspect.isfunction(value.__func__)
    ):
        function = value.__func__
        implicit_bound_arguments = 1
    else:
        raise TypeError(f"{subject} must be an exact Python function or bound method.")
    if (
        inspect.getattr_static(value, "__signature__", _MISSING) is not _MISSING
        or inspect.getattr_static(function, "__signature__", _MISSING) is not _MISSING
        or function.__defaults__ is not None
        or function.__kwdefaults__ is not None
    ):
        raise TypeError(f"{subject} must have one exact unsynthesized calling convention.")
    code = function.__code__
    if (
        type(code) is not CodeType
        or code.co_argcount != positional_argument_count + implicit_bound_arguments
        or code.co_kwonlyargcount != 0
        or code.co_flags & _FORBIDDEN_CALLBACK_CODE_FLAGS
    ):
        raise TypeError(
            f"{subject} must accept exactly {positional_argument_count} positional arguments."
        )
    return code


def _require_identifier(field_name: str, value: Any) -> str:
    text = _require_text(field_name, value)
    if (
        len(text.encode("utf-8")) > COMPUTER_RESOURCE_MAX_IDENTIFIER_BYTES
        or _IDENTIFIER_PATTERN.fullmatch(text) is None
    ):
        raise ValueError(f"{field_name} must be a bounded lowercase dotted identifier.")
    return text


def _require_digest(field_name: str, value: Any) -> str:
    digest = _require_text(field_name, value)
    if _SHA256_DIGEST_PATTERN.fullmatch(digest) is None:
        raise ValueError(f"{field_name} must be a lowercase SHA-256 digest.")
    return digest


def _require_text(field_name: str, value: Any) -> str:
    if type(value) is not str or not value or value != value.strip() or "\x00" in value:
        raise ValueError(f"{field_name} must be a non-empty unpadded string.")
    return value
