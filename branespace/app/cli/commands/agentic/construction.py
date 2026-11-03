"""Dedicated trusted-local CLI projection for ADR-141 construction."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Callable, Iterable, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any, TextIO

from branespace.app.cli.commands.common.administration import (
    plugin_source_roots_from_args,
    reject_json_constant,
)
from branespace.app.cli.storage.lifetime import runtime_storage_arguments
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.construction_flows.exact_subject_operation import (
    EXACT_CONSTRUCTION_SUBJECT_CLI_ACTOR_ID,
    ExactConstructionSubjectCommandError,
    construct_exact_subject,
    require_exact_construction_subject_command_allowed,
)
from branespace.app.services.construction_flows.exact_subjects import (
    CONSTRUCTION_EXACT_SUBJECT_REQUEST_SCHEMA_ID,
    CONSTRUCTION_EXACT_SUBJECT_SCHEMA_VERSION,
    CONSTRUCTION_SUBJECT_ENVELOPE_SCHEMA_ID,
    MAX_CONSTRUCTION_EXACT_SUBJECT_COMMAND_BYTES,
    ExactConstructionSubjectCandidate,
    ExactConstructionSubjectDisposition,
    ExactConstructionSubjectRequest,
    ExactConstructionSubjectResult,
)
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionContractIdentity,
    Sha256Digest,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
)

CommandHandler = Callable[[argparse.Namespace], int]
ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]

_CONSTRUCTION_COMMAND = "construction"
_CONSTRUCTION_APPLY_COMMAND = "apply"
_CONSTRUCTION_INPUT_ERROR = "Construction request is unavailable."
_CONSTRUCTION_COMMAND_ERROR = "Construction command failed."
_CONSTRUCTION_OUTPUT_ERROR = "Construction result projection failed."
_CONSTRUCTION_SHUTDOWN_ERROR = "Construction runtime shutdown failed."


def register_construction_parsers(
    subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
) -> None:
    construction_parser = subcommands.add_parser(
        _CONSTRUCTION_COMMAND,
        help="Apply one explicit exact-subject construction history from standard input.",
    )
    construction_subcommands = construction_parser.add_subparsers(
        dest="construction_command",
        required=True,
    )
    apply_parser = construction_subcommands.add_parser(
        _CONSTRUCTION_APPLY_COMMAND,
        help="Apply one bounded canonical-envelope request and project its closed result.",
    )
    add_home_argument(apply_parser)
    add_plugin_source_roots_argument(apply_parser)
    apply_parser.set_defaults(func=run_construction_apply)


def is_construction_command_argv(argv: Sequence[str]) -> bool:
    return bool(argv) and argv[0] == _CONSTRUCTION_COMMAND


def has_malformed_construction_leaf(argv: Sequence[str]) -> bool:
    if not is_construction_command_argv(argv) or len(argv) < 2:
        return False
    return argv[1] not in {_CONSTRUCTION_APPLY_COMMAND, "-h", "--help"}


def run_construction_apply(args: argparse.Namespace, *, selected_storage=None) -> int:
    try:
        request = _exact_construction_request_from_stdin(sys.stdin)
    except BaseException:
        _print_content_free_error(_CONSTRUCTION_INPUT_ERROR)
        return 2

    try:
        # Admission deliberately precedes every command-caused source, runtime,
        # lifecycle, and provider boundary. The operation repeats this check.
        command_origin = require_exact_construction_subject_command_allowed(
            LOCAL_CLI_COMMAND_ORIGIN
        )
        quarantine = _CommandOutputQuarantine()
        with quarantine:
            result, shutdown_clean = _execute_admitted_construction(
                request=request,
                home=args.home,
                plugin_source_roots=plugin_source_roots_from_args(
                    args,
                    storage_provider=(
                        None
                        if selected_storage is None
                        else selected_storage.plugin_configuration_storage()
                    ),
                ),
                command_origin=command_origin,
                selected_storage=selected_storage,
            )
    except ExactConstructionSubjectCommandError:
        _print_content_free_error(_CONSTRUCTION_COMMAND_ERROR)
        return 1
    except BaseException:
        _print_content_free_error(_CONSTRUCTION_COMMAND_ERROR)
        return 1

    if not quarantine.clean:
        _print_content_free_error(_CONSTRUCTION_OUTPUT_ERROR)
        return 1
    if not shutdown_clean:
        _print_content_free_error(_CONSTRUCTION_SHUTDOWN_ERROR)
        return 1
    if not _project_exact_construction_result(result):
        _print_content_free_error(_CONSTRUCTION_OUTPUT_ERROR)
        return 1
    if result.disposition is ExactConstructionSubjectDisposition.RELEASED:
        return 0
    return 1


def _execute_admitted_construction(
    *,
    request: ExactConstructionSubjectRequest,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    command_origin: str,
    selected_storage=None,
) -> tuple[ExactConstructionSubjectResult, bool]:
    mounted_runtime = None
    result = ExactConstructionSubjectResult.inapplicable()
    shutdown_clean = True
    try:
        app_home = resolve_home(home)
        source_roots = _snapshot_source_roots(plugin_source_roots)
        source_records = discover_source_plugins(source_roots).records
        mounted_runtime = load_and_mount_plugin_runtime(
            home=app_home,
            plugin_source_roots=source_roots,
            **runtime_storage_arguments(selected_storage),
        )
        asyncio.run(mounted_runtime.start())
        result = construct_exact_subject(
            request=request,
            source_records=source_records,
            mounted_runtime=mounted_runtime,
            runtime_snapshot=mounted_runtime.loading_result,
            app_home=app_home,
            source_roots=source_roots,
            command_origin=command_origin,
            initiator_id=EXACT_CONSTRUCTION_SUBJECT_CLI_ACTOR_ID,
        )
    except ExactConstructionSubjectCommandError:
        raise
    except BaseException:
        result = ExactConstructionSubjectResult.inapplicable()
    finally:
        if mounted_runtime is not None:
            try:
                asyncio.run(mounted_runtime.stop())
            except BaseException:
                shutdown_clean = False
    return result, shutdown_clean


class _CommandOutputQuarantine:
    """Discard all ordinary and native plugin output until runtime shutdown."""

    __slots__ = (
        "_entered",
        "_original_inheritable",
        "_original_streams",
        "_quarantine_streams",
        "_saved_descriptors",
        "clean",
    )

    def __init__(self) -> None:
        self._entered = False
        self._original_streams = (sys.stdout, sys.stderr, sys.__stdout__, sys.__stderr__)
        self._quarantine_streams: tuple[TextIO, TextIO] | None = None
        self._saved_descriptors: tuple[int, int] | None = None
        self._original_inheritable: tuple[bool, bool] | None = None
        self.clean = False

    def __enter__(self) -> _CommandOutputQuarantine:
        if self._entered:
            raise ExactConstructionSubjectCommandError("exact construction command is unavailable.")
        self._entered = True
        _flush_streams(self._original_streams, require_success=True)
        quarantine_stdout = None
        quarantine_stderr = None
        saved_stdout = -1
        saved_stderr = -1
        null_descriptor = -1
        original_inheritable = (False, False)
        stdout_replaced = False
        stderr_replaced = False
        try:
            quarantine_stdout = open(
                os.devnull,
                "w",
                encoding="utf-8",
                errors="strict",
                buffering=1,
            )
            quarantine_stderr = open(
                os.devnull,
                "w",
                encoding="utf-8",
                errors="strict",
                buffering=1,
            )
            original_inheritable = (os.get_inheritable(1), os.get_inheritable(2))
            saved_stdout = os.dup(1)
            saved_stderr = os.dup(2)
            null_descriptor = os.open(os.devnull, os.O_WRONLY)
            os.dup2(null_descriptor, 1, inheritable=False)
            stdout_replaced = True
            os.dup2(null_descriptor, 2, inheritable=False)
            stderr_replaced = True
        except BaseException:
            if stderr_replaced and saved_stderr >= 0:
                _best_effort_restore_descriptor(
                    saved_stderr,
                    2,
                    inheritable=original_inheritable[1],
                )
            if stdout_replaced and saved_stdout >= 0:
                _best_effort_restore_descriptor(
                    saved_stdout,
                    1,
                    inheritable=original_inheritable[0],
                )
            _best_effort_close_descriptor(null_descriptor)
            _best_effort_close_descriptor(saved_stderr)
            _best_effort_close_descriptor(saved_stdout)
            _best_effort_close_stream(quarantine_stderr)
            _best_effort_close_stream(quarantine_stdout)
            raise ExactConstructionSubjectCommandError(
                "exact construction command is unavailable."
            ) from None

        _best_effort_close_descriptor(null_descriptor)
        self._quarantine_streams = (quarantine_stdout, quarantine_stderr)
        self._saved_descriptors = (saved_stdout, saved_stderr)
        self._original_inheritable = original_inheritable
        sys.stdout = quarantine_stdout
        sys.stderr = quarantine_stderr
        sys.__stdout__ = quarantine_stdout
        sys.__stderr__ = quarantine_stderr
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        del exc_type, exc, traceback
        saved = self._saved_descriptors
        inheritable = self._original_inheritable
        quarantine = self._quarantine_streams
        current_streams = (
            getattr(sys, "stdout", None),
            getattr(sys, "stderr", None),
            getattr(sys, "__stdout__", None),
            getattr(sys, "__stderr__", None),
        )
        flush_clean = _flush_streams(
            (*current_streams, *self._original_streams, *(quarantine or ())),
            require_success=False,
        )
        if quarantine is not None:
            _best_effort_close_stream(quarantine[1])
            _best_effort_close_stream(quarantine[0])

        restore_clean = True
        if saved is None or inheritable is None:
            restore_clean = False
        else:
            try:
                os.dup2(saved[1], 2, inheritable=inheritable[1])
            except BaseException:
                restore_clean = False
            try:
                os.dup2(saved[0], 1, inheritable=inheritable[0])
            except BaseException:
                restore_clean = False
            _best_effort_close_descriptor(saved[1])
            _best_effort_close_descriptor(saved[0])

        sys.stdout, sys.stderr, sys.__stdout__, sys.__stderr__ = self._original_streams
        self.clean = flush_clean and restore_clean
        return False


def _exact_construction_request_from_stdin(stream: object) -> ExactConstructionSubjectRequest:
    raw = _read_bounded_exact_construction_input(stream)
    try:
        parsed = json.loads(
            raw.decode("utf-8", errors="strict"),
            object_pairs_hook=json_object_without_duplicate_keys,
            parse_constant=reject_json_constant,
        )
    except UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError:
        raise ValueError(_CONSTRUCTION_INPUT_ERROR) from None

    root = _require_closed_json_object(
        parsed,
        fields=("schema_id", "schema_version", "subject", "operator_provider_ids"),
    )
    if (
        root["schema_id"] != CONSTRUCTION_EXACT_SUBJECT_REQUEST_SCHEMA_ID
        or type(root["schema_version"]) is not int
        or root["schema_version"] != CONSTRUCTION_EXACT_SUBJECT_SCHEMA_VERSION
    ):
        raise ValueError(_CONSTRUCTION_INPUT_ERROR)

    subject = _require_closed_json_object(
        root["subject"],
        fields=(
            "schema_id",
            "schema_version",
            "subject_contract",
            "contract_schema_id",
            "payload",
        ),
    )
    if (
        subject["schema_id"] != CONSTRUCTION_SUBJECT_ENVELOPE_SCHEMA_ID
        or type(subject["schema_version"]) is not int
        or subject["schema_version"] != CONSTRUCTION_EXACT_SUBJECT_SCHEMA_VERSION
    ):
        raise ValueError(_CONSTRUCTION_INPUT_ERROR)
    contract = _require_closed_json_object(
        subject["subject_contract"],
        fields=("steward_plugin_id", "contract_id", "contract_digest"),
    )
    if type(subject["payload"]) is not dict:
        raise ValueError(_CONSTRUCTION_INPUT_ERROR)
    provider_ids = root["operator_provider_ids"]
    if type(provider_ids) is not list or any(type(item) is not str for item in provider_ids):
        raise ValueError(_CONSTRUCTION_INPUT_ERROR)

    try:
        return ExactConstructionSubjectRequest(
            subject=ExactConstructionSubjectCandidate(
                subject_contract=ConstructionContractIdentity(
                    steward_id=contract["steward_plugin_id"],
                    contract_id=contract["contract_id"],
                    contract_digest=Sha256Digest(contract["contract_digest"]),
                ),
                contract_schema_id=subject["contract_schema_id"],
                payload=subject["payload"],
            ),
            operator_provider_ids=tuple(provider_ids),
        )
    except TypeError, ValueError:
        raise ValueError(_CONSTRUCTION_INPUT_ERROR) from None


def _read_bounded_exact_construction_input(stream: object) -> bytes:
    binary_stream = getattr(stream, "buffer", stream)
    reader = getattr(binary_stream, "read", None)
    if not callable(reader):
        raise ValueError(_CONSTRUCTION_INPUT_ERROR)
    value = reader(MAX_CONSTRUCTION_EXACT_SUBJECT_COMMAND_BYTES + 1)
    if type(value) is str:
        try:
            raw = value.encode("utf-8", errors="strict")
        except UnicodeEncodeError:
            raise ValueError(_CONSTRUCTION_INPUT_ERROR) from None
    elif type(value) is bytes:
        raw = value
    else:
        raise ValueError(_CONSTRUCTION_INPUT_ERROR)
    if not raw or len(raw) > MAX_CONSTRUCTION_EXACT_SUBJECT_COMMAND_BYTES:
        raise ValueError(_CONSTRUCTION_INPUT_ERROR)
    return raw


def _require_closed_json_object(
    value: object,
    *,
    fields: tuple[str, ...],
) -> dict[str, object]:
    if type(value) is not dict or set(value) != set(fields):
        raise ValueError(_CONSTRUCTION_INPUT_ERROR)
    return value


def _snapshot_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise ValueError(_CONSTRUCTION_INPUT_ERROR)
    try:
        return tuple(Path(root).expanduser() for root in source_roots)
    except BaseException:
        raise ValueError(_CONSTRUCTION_INPUT_ERROR) from None


def _project_exact_construction_result(result: ExactConstructionSubjectResult) -> bool:
    try:
        if type(result) is not ExactConstructionSubjectResult:
            return False
        payload = result.canonical_bytes + b"\n"
        written = os.write(1, payload)
    except BaseException:
        return False
    return written == len(payload)


def _print_content_free_error(message: str) -> None:
    with suppress(BaseException):
        os.write(2, (message + "\n").encode("utf-8", errors="strict"))


def _flush_streams(streams: Iterable[object], *, require_success: bool) -> bool:
    clean = True
    retained: list[object] = []
    for stream in streams:
        if stream is None or any(stream is existing for existing in retained):
            continue
        retained.append(stream)
        try:
            if getattr(stream, "closed", False) is True:
                continue
            flusher = getattr(stream, "flush", None)
            if not callable(flusher):
                continue
            flusher()
        except BaseException:
            clean = False
    if require_success and not clean:
        raise ExactConstructionSubjectCommandError("exact construction command is unavailable.")
    return clean


def _best_effort_restore_descriptor(
    saved_descriptor: int,
    target_descriptor: int,
    *,
    inheritable: bool,
) -> None:
    with suppress(BaseException):
        os.dup2(saved_descriptor, target_descriptor, inheritable=inheritable)


def _best_effort_close_descriptor(descriptor: int) -> None:
    if descriptor < 0:
        return
    with suppress(BaseException):
        os.close(descriptor)


def _best_effort_close_stream(stream: object) -> None:
    with suppress(BaseException):
        closer = getattr(stream, "close", None)
        if callable(closer):
            closer()


__all__ = (
    "has_malformed_construction_leaf",
    "is_construction_command_argv",
    "register_construction_parsers",
    "run_construction_apply",
)
