"""Private controlling-terminal custody for trusted local approval.

The caller receives neither a terminal path, descriptor, nor stream.  One
process-local session owns the fixed ``/dev/tty`` descriptor, keeps approval
packet input hidden while the packet is verified elsewhere, applies the exact
bound selected by the trusted surface, restores the exact terminal attributes
before presentation, and consumes one bounded phrase line.
"""

from __future__ import annotations

import array
import errno
import hmac
import os
import select
import stat
import threading
from contextlib import suppress
from typing import Any, NoReturn, final

if os.name == "posix":
    try:
        import fcntl as _fcntl
        import termios as _termios
    except ImportError:  # pragma: no cover - defensive non-conforming POSIX
        _fcntl = None
        _termios = None
else:  # pragma: no cover - exercised through the platform fail-closed test
    _fcntl = None
    _termios = None

__all__ = (
    "ComputerExecutionControllingTerminalInputError",
    "ComputerExecutionControllingTerminalInterruptedError",
    "ComputerExecutionControllingTerminalSession",
    "ComputerExecutionControllingTerminalUnavailableError",
    "open_local_computer_execution_controlling_terminal",
)

_CONTROLLING_TERMINAL_PATH = "/dev/tty"
_MAX_APPROVAL_PACKET_CONTENT_BYTES = 131_072
_MAX_SEQUENTIAL_RUN_CHALLENGE_PACKET_CONTENT_BYTES = 2_097_152
_MAX_APPROVAL_PHRASE_CONTENT_BYTES = 80
_SEQUENTIAL_RUN_CHALLENGE_INPUT_READY = (
    b"Paste the exact sequential Run challenge packet, then press Enter:\n"
)
_MAX_EXACT_SELECTION_PHRASES = 256
_READ_CHUNK_BYTES = 4_096
_CLEANUP_ATTEMPTS = 2
_INTERRUPTION_POLL_SECONDS = 0.05

_CURRENT_PROCESS_ID = os.getpid
_CURRENT_THREAD = threading.current_thread
_OPEN_DESCRIPTOR = os.open
_CLOSE_DESCRIPTOR = os.close
_READ_DESCRIPTOR = os.read
_WAIT_FOR_READABLE = select.select
_WRITE_DESCRIPTOR = os.write
_FSTAT_DESCRIPTOR = os.fstat
_IS_A_TERMINAL = os.isatty
_GET_PROCESS_GROUP = getattr(os, "getpgrp", None)
_GET_FOREGROUND_PROCESS_GROUP = getattr(os, "tcgetpgrp", None)

if _fcntl is not None and _termios is not None:
    _GET_DESCRIPTOR_FLAGS = _fcntl.fcntl
    _IO_CONTROL = _fcntl.ioctl
    _TERMINAL_GET_ATTRIBUTES = _termios.tcgetattr
    _TERMINAL_SET_ATTRIBUTES = _termios.tcsetattr
    _TERMINAL_DRAIN = _termios.tcdrain
    _TERMINAL_FLUSH = _termios.tcflush
    _OPEN_FLAGS = os.O_RDWR | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOCTTY", 0)
    _DESCRIPTOR_FLAGS_COMMAND = _fcntl.F_GETFD
    _CLOSE_ON_EXEC_FLAG = _fcntl.FD_CLOEXEC
    _INPUT_QUEUE_BYTES_COMMAND = getattr(_termios, "FIONREAD", None)
    _APPLY_ATTRIBUTES_NOW = _termios.TCSANOW
    _APPLY_ATTRIBUTES_AND_FLUSH = _termios.TCSAFLUSH
    _FLUSH_INPUT = _termios.TCIFLUSH
    _LOCAL_MODE_INDEX = 3
    _CONTROL_CHARACTERS_INDEX = 6
    _MINIMUM_INPUT_INDEX = _termios.VMIN
    _INPUT_TIMEOUT_INDEX = _termios.VTIME
    _ECHO_FLAG = _termios.ECHO
    _CANONICAL_INPUT_FLAG = _termios.ICANON
    _OPTIONAL_ECHO_FLAGS = tuple(
        getattr(_termios, name)
        for name in (
            "ECHONL",
            "ECHOE",
            "ECHOK",
            "ECHOKE",
            "ECHOCTL",
            "ECHOPRT",
        )
        if hasattr(_termios, name)
    )
else:
    _GET_DESCRIPTOR_FLAGS = None
    _IO_CONTROL = None
    _TERMINAL_GET_ATTRIBUTES = None
    _TERMINAL_SET_ATTRIBUTES = None
    _TERMINAL_DRAIN = None
    _TERMINAL_FLUSH = None
    _OPEN_FLAGS = 0
    _DESCRIPTOR_FLAGS_COMMAND = 0
    _CLOSE_ON_EXEC_FLAG = 0
    _INPUT_QUEUE_BYTES_COMMAND = None
    _APPLY_ATTRIBUTES_NOW = 0
    _APPLY_ATTRIBUTES_AND_FLUSH = 0
    _FLUSH_INPUT = 0
    _LOCAL_MODE_INDEX = 3
    _CONTROL_CHARACTERS_INDEX = 6
    _MINIMUM_INPUT_INDEX = 0
    _INPUT_TIMEOUT_INDEX = 0
    _ECHO_FLAG = 0
    _CANONICAL_INPUT_FLAG = 0
    _OPTIONAL_ECHO_FLAGS = ()

_POSIX_TERMINAL_AVAILABLE = (
    os.name == "posix"
    and _fcntl is not None
    and _termios is not None
    and getattr(os, "O_CLOEXEC", None) is not None
    and getattr(os, "O_NOCTTY", None) is not None
    and _GET_PROCESS_GROUP is not None
    and _GET_FOREGROUND_PROCESS_GROUP is not None
    and _GET_DESCRIPTOR_FLAGS is not None
    and _IO_CONTROL is not None
    and _TERMINAL_GET_ATTRIBUTES is not None
    and _TERMINAL_SET_ATTRIBUTES is not None
    and _TERMINAL_DRAIN is not None
    and _TERMINAL_FLUSH is not None
    and _INPUT_QUEUE_BYTES_COMMAND is not None
)

_SESSION_REGISTRY_LOCK = threading.Lock()
_OPEN_SESSIONS: dict[int, Any] = {}
_FORK_SESSION_SNAPSHOT: tuple[Any, ...] = ()
_OPENING_DESCRIPTOR: int | None = None
_FORK_OPENING_DESCRIPTOR_SNAPSHOT: int | None = None


class ComputerExecutionControllingTerminalUnavailableError(RuntimeError):
    """The fixed local controlling-terminal boundary could not be maintained."""

    def __init__(self) -> None:
        super().__init__("computer execution controlling terminal is unavailable.")


class ComputerExecutionControllingTerminalInputError(RuntimeError):
    """Controlling-terminal input was not one exact bounded line."""

    def __init__(self) -> None:
        super().__init__("computer execution controlling terminal input is invalid.")


class ComputerExecutionControllingTerminalInterruptedError(RuntimeError):
    """Operator interruption ended one bounded terminal confirmation."""

    def __init__(self) -> None:
        super().__init__("computer execution controlling terminal was interrupted.")


class _TerminalInputRejected(Exception):
    pass


class _TerminalInputInterrupted(BaseException):
    pass


def _before_process_fork() -> None:
    global _FORK_OPENING_DESCRIPTOR_SNAPSHOT, _FORK_SESSION_SNAPSHOT
    _SESSION_REGISTRY_LOCK.acquire()
    _FORK_SESSION_SNAPSHOT = tuple(_OPEN_SESSIONS.values())
    _FORK_OPENING_DESCRIPTOR_SNAPSHOT = _OPENING_DESCRIPTOR


def _after_process_fork_in_parent() -> None:
    global _FORK_OPENING_DESCRIPTOR_SNAPSHOT, _FORK_SESSION_SNAPSHOT
    _FORK_SESSION_SNAPSHOT = ()
    _FORK_OPENING_DESCRIPTOR_SNAPSHOT = None
    _SESSION_REGISTRY_LOCK.release()


def _after_process_fork_in_child() -> None:
    global \
        _FORK_OPENING_DESCRIPTOR_SNAPSHOT, \
        _FORK_SESSION_SNAPSHOT, \
        _OPENING_DESCRIPTOR, \
        _OPEN_SESSIONS, \
        _SESSION_REGISTRY_LOCK
    try:
        for session in _FORK_SESSION_SNAPSHOT:
            with suppress(BaseException):
                session._invalidate_after_fork_without_locks()
        descriptor = _FORK_OPENING_DESCRIPTOR_SNAPSHOT
        if type(descriptor) is int and descriptor >= 0:
            with suppress(BaseException):
                _CLOSE_DESCRIPTOR(descriptor)
    finally:
        _FORK_SESSION_SNAPSHOT = ()
        _FORK_OPENING_DESCRIPTOR_SNAPSHOT = None
        _OPENING_DESCRIPTOR = None
        _OPEN_SESSIONS = {}
        _SESSION_REGISTRY_LOCK = threading.Lock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(
        before=_before_process_fork,
        after_in_parent=_after_process_fork_in_parent,
        after_in_child=_after_process_fork_in_child,
    )


@final
class ComputerExecutionControllingTerminalSession:
    """One-use process-local custody over the verified controlling terminal."""

    __slots__ = (
        "_creator_pid",
        "_creator_thread",
        "_controlling_device_identity",
        "_descriptor",
        "_input_purge_required",
        "_lock",
        "_original_attributes",
        "_restore_required",
        "_standard_device_identity",
        "_state",
    )

    def __init__(self) -> None:
        raise TypeError("computer execution controlling-terminal sessions must be host-created.")

    def read_hidden_approval_packet(self) -> bytes:
        """Read one direct-supervised packet under its unchanged exact bound."""

        return self._read_hidden_packet(
            maximum_content_bytes=_MAX_APPROVAL_PACKET_CONTENT_BYTES,
            readiness_display=None,
        )

    def read_hidden_sequential_run_challenge_packet(self) -> bytes:
        """Read one ADR-123 challenge packet under its exact larger bound."""

        return self._read_hidden_packet(
            maximum_content_bytes=_MAX_SEQUENTIAL_RUN_CHALLENGE_PACKET_CONTENT_BYTES,
            readiness_display=_SEQUENTIAL_RUN_CHALLENGE_INPUT_READY,
        )

    def _read_hidden_packet(
        self,
        *,
        maximum_content_bytes: int,
        readiness_display: bytes | None,
    ) -> bytes:
        packet: bytes | None = None
        packet_buffer: bytearray | None = None
        failure: str | None = None
        try:
            if type(maximum_content_bytes) is not int or maximum_content_bytes not in (
                _MAX_APPROVAL_PACKET_CONTENT_BYTES,
                _MAX_SEQUENTIAL_RUN_CHALLENGE_PACKET_CONTENT_BYTES,
            ):
                raise RuntimeError("controlling-terminal packet bound is unavailable.")
            if (
                maximum_content_bytes == _MAX_APPROVAL_PACKET_CONTENT_BYTES
                and readiness_display is not None
            ) or (
                maximum_content_bytes == _MAX_SEQUENTIAL_RUN_CHALLENGE_PACKET_CONTENT_BYTES
                and readiness_display != _SEQUENTIAL_RUN_CHALLENGE_INPUT_READY
            ):
                raise RuntimeError("controlling-terminal packet protocol is invalid.")
            self._require_operation_custody(expected_state="opened")
            with self._lock:
                self._require_operation_custody_locked(expected_state="opened")
                self._enter_hidden_input_locked()
                if readiness_display is not None:
                    descriptor = self._descriptor_or_raise_locked()
                    _write_all(descriptor, readiness_display)
                    _drain_terminal(descriptor)
                packet_buffer = _read_bounded_line(
                    self._descriptor_or_raise_locked(),
                    maximum_content_bytes=maximum_content_bytes,
                )
                packet = bytes(packet_buffer)
                if _queued_input_bytes(self._descriptor_or_raise_locked()) != 0:
                    raise _TerminalInputRejected
                object.__setattr__(self, "_state", "packet_read")
        except _TerminalInputRejected:
            failure = "input"
        except BaseException:
            failure = "unavailable"
        finally:
            _wipe_bytearray(packet_buffer)
        if failure is not None:
            self._cleanup_after_failure()
            if failure == "input":
                raise ComputerExecutionControllingTerminalInputError from None
            raise ComputerExecutionControllingTerminalUnavailableError from None
        if packet is None:  # defensive fail-closed guard
            self._cleanup_after_failure()
            raise ComputerExecutionControllingTerminalUnavailableError from None
        return packet

    def present_and_confirm(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> bool:
        """Render safe ASCII bytes and consume one exact bounded phrase line.

        The raw phrase is wiped locally and never returned. A complete bounded
        line returns only its constant-time exact-match result. EOF, a missing
        LF, an overlong line, or trailing queued input is invalid input rather
        than a wrong approval phrase.
        """

        selected = self._present_and_match_exact(
            display_bytes=display_bytes,
            expected_phrases=(expected_phrase,),
            expected_state="packet_read",
            reject_unmatched=False,
        )
        return selected == 0

    def present_and_confirm_prepared(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
        interruption_event: threading.Event | None = None,
    ) -> bool:
        """Confirm one in-memory prepared packet without a hidden packet read."""

        selected = self._present_and_match_exact(
            display_bytes=display_bytes,
            expected_phrases=(expected_phrase,),
            expected_state="opened",
            reject_unmatched=False,
            interruption_event=interruption_event,
        )
        return selected == 0

    def present_and_select_exact(
        self,
        *,
        display_bytes: bytes,
        accepted_phrases: tuple[bytes, ...],
        interruption_event: threading.Event | None = None,
    ) -> int:
        """Return only the index of one exact visible resource selection.

        The complete input line is compared against every unique accepted
        phrase before it is wiped. A wrong phrase is refused rather than
        returned to the caller.
        """

        selected = self._present_and_match_exact(
            display_bytes=display_bytes,
            expected_phrases=accepted_phrases,
            expected_state="opened",
            reject_unmatched=True,
            interruption_event=interruption_event,
        )
        if selected is None:  # defensive: reject_unmatched prevents this
            raise ComputerExecutionControllingTerminalInputError from None
        return selected

    def _present_and_match_exact(
        self,
        *,
        display_bytes: bytes,
        expected_phrases: tuple[bytes, ...],
        expected_state: str,
        reject_unmatched: bool,
        interruption_event: threading.Event | None = None,
    ) -> int | None:
        selected: int | None = None
        phrase: bytearray | None = None
        failure: str | None = None
        try:
            safe_display = _require_safe_display_bytes(display_bytes)
            safe_expected_phrases = _require_unique_expected_phrases(expected_phrases)
            exact_interruption_event = _require_interruption_event(interruption_event)
            _reject_if_interrupted(exact_interruption_event)
            self._require_operation_custody(expected_state=expected_state)
            with self._lock:
                self._require_operation_custody_locked(expected_state=expected_state)
                descriptor = self._descriptor_or_raise_locked()
                self._reverify_terminal_locked(require_empty_input_queue=True)
                self._restore_original_attributes_locked()
                self._reverify_terminal_locked(require_empty_input_queue=True)
                object.__setattr__(self, "_state", "presenting")
                object.__setattr__(self, "_input_purge_required", True)
                _write_all(descriptor, safe_display)
                _drain_terminal(descriptor)
                self._reverify_terminal_locked(require_empty_input_queue=False)
                queued_input_bytes = _queued_input_bytes(descriptor)
                self._purge_input_and_reconcile_original_attributes_locked()
                if queued_input_bytes != 0:
                    raise _TerminalInputRejected
                object.__setattr__(self, "_input_purge_required", True)
                phrase = _read_bounded_line(
                    descriptor,
                    maximum_content_bytes=_MAX_APPROVAL_PHRASE_CONTENT_BYTES,
                    interruption_event=exact_interruption_event,
                )
                try:
                    _reject_if_interrupted(exact_interruption_event)
                    queued_input_bytes = _queued_input_bytes(descriptor)
                    self._purge_input_and_reconcile_original_attributes_locked()
                    if queued_input_bytes != 0:
                        raise _TerminalInputRejected
                    _reject_if_interrupted(exact_interruption_event)
                    matched_indexes = tuple(
                        index
                        for index, expected_phrase in enumerate(safe_expected_phrases)
                        if hmac.compare_digest(phrase, expected_phrase)
                    )
                    _reject_if_interrupted(exact_interruption_event)
                    if len(matched_indexes) == 1:
                        selected = matched_indexes[0]
                    elif reject_unmatched:
                        raise _TerminalInputRejected
                finally:
                    _wipe_bytearray(phrase)
                    phrase = None
                object.__setattr__(self, "_state", "phrase_read")
            self.close()
        except _TerminalInputInterrupted:
            failure = "interrupted"
        except _TerminalInputRejected:
            failure = "input"
        except BaseException:
            failure = "unavailable"
        finally:
            _wipe_bytearray(phrase)
        if failure is not None:
            self._cleanup_after_failure()
            if failure == "interrupted":
                raise ComputerExecutionControllingTerminalInterruptedError from None
            if failure == "input":
                raise ComputerExecutionControllingTerminalInputError from None
            raise ComputerExecutionControllingTerminalUnavailableError from None
        if reject_unmatched and selected is None:
            self._cleanup_after_failure()
            raise ComputerExecutionControllingTerminalInputError from None
        return selected

    def close(self) -> None:
        """Restore exact attributes before relinquishing descriptor custody."""

        if self._creator_pid != _CURRENT_PROCESS_ID():
            self._invalidate_after_fork_without_locks()
            return

        close_failed = False
        with self._lock:
            if self._state == "closed":
                return
            try:
                self._restore_original_attributes_locked()
                self._purge_input_and_reconcile_original_attributes_locked()
            except BaseException:
                close_failed = True
            if not close_failed:
                with _SESSION_REGISTRY_LOCK:
                    descriptor = self._descriptor
                    if type(descriptor) is int and descriptor >= 0:
                        try:
                            _CLOSE_DESCRIPTOR(descriptor)
                        except BaseException:
                            close_failed = True
                    if not close_failed:
                        object.__setattr__(self, "_descriptor", None)
                        object.__setattr__(self, "_state", "closed")
                        _unregister_open_session_locked(self)
        if close_failed:
            raise ComputerExecutionControllingTerminalUnavailableError from None

    def _cleanup_after_failure(self) -> None:
        for _ in range(_CLEANUP_ATTEMPTS):
            try:
                self.close()
            except BaseException:
                continue
            return

    def _enter_hidden_input_locked(self) -> None:
        descriptor = self._descriptor_or_raise_locked()
        self._reverify_terminal_locked(require_empty_input_queue=False)
        object.__setattr__(self, "_input_purge_required", True)
        if _queued_input_bytes(descriptor) != 0:
            raise _TerminalInputRejected
        hidden_attributes = _hidden_terminal_attributes(self._original_attributes)
        object.__setattr__(self, "_restore_required", True)
        _set_terminal_attributes(
            descriptor,
            hidden_attributes,
            when=_APPLY_ATTRIBUTES_AND_FLUSH,
        )
        observed = _get_terminal_attributes(descriptor)
        if observed != hidden_attributes:
            raise RuntimeError("hidden terminal attributes were not applied.")
        object.__setattr__(self, "_state", "hidden")

    def _restore_original_attributes_locked(self) -> None:
        if not self._restore_required:
            return
        descriptor = self._descriptor_or_raise_locked()
        _set_terminal_attributes(descriptor, self._original_attributes)
        _flush_terminal_input(descriptor)
        observed = _get_terminal_attributes(descriptor)
        if observed != self._original_attributes:
            # Some POSIX terminals clear a pre-existing PENDIN on flush. A
            # second exact apply restores that original bit after the input
            # queue has been emptied. Conversely, when PENDIN was absent, the
            # flush clears the transient bit some kernels add while returning
            # from noncanonical to canonical mode.
            _set_terminal_attributes(descriptor, self._original_attributes)
            observed = _get_terminal_attributes(descriptor)
        if observed != self._original_attributes:
            raise RuntimeError("terminal attributes were not restored.")
        object.__setattr__(self, "_restore_required", False)
        object.__setattr__(self, "_input_purge_required", False)

    def _purge_input_and_reconcile_original_attributes_locked(self) -> None:
        if not self._input_purge_required:
            return
        descriptor = self._descriptor_or_raise_locked()
        _flush_terminal_input(descriptor)
        observed = _get_terminal_attributes(descriptor)
        if observed != self._original_attributes:
            _set_terminal_attributes(descriptor, self._original_attributes)
            observed = _get_terminal_attributes(descriptor)
        if observed != self._original_attributes:
            raise RuntimeError("terminal attributes were not restored.")
        object.__setattr__(self, "_input_purge_required", False)

    def _reverify_terminal_locked(self, *, require_empty_input_queue: bool) -> None:
        descriptor = self._descriptor_or_raise_locked()
        _require_verified_terminal_identity(
            descriptor=descriptor,
            expected_standard_device_identity=self._standard_device_identity,
            expected_controlling_device_identity=self._controlling_device_identity,
        )
        if require_empty_input_queue and _queued_input_bytes(descriptor) != 0:
            raise _TerminalInputRejected

    def _require_operation_custody(self, *, expected_state: str) -> None:
        if (
            self._creator_pid != _CURRENT_PROCESS_ID()
            or self._creator_thread is not _CURRENT_THREAD()
            or self._state != expected_state
        ):
            if self._creator_pid != _CURRENT_PROCESS_ID():
                self._invalidate_after_fork_without_locks()
            raise RuntimeError("controlling-terminal session custody is unavailable.")

    def _require_operation_custody_locked(self, *, expected_state: str) -> None:
        if (
            self._creator_pid != _CURRENT_PROCESS_ID()
            or self._creator_thread is not _CURRENT_THREAD()
            or self._state != expected_state
        ):
            raise RuntimeError("controlling-terminal session custody is unavailable.")

    def _descriptor_or_raise_locked(self) -> int:
        descriptor = self._descriptor
        if type(descriptor) is not int or descriptor < 0:
            raise RuntimeError("controlling-terminal descriptor is unavailable.")
        return descriptor

    def _invalidate_after_fork_without_locks(self) -> None:
        descriptor = self._descriptor
        object.__setattr__(self, "_descriptor", None)
        object.__setattr__(self, "_input_purge_required", False)
        object.__setattr__(self, "_restore_required", False)
        object.__setattr__(self, "_state", "fork_invalid")
        if type(descriptor) is int and descriptor >= 0:
            with suppress(BaseException):
                _CLOSE_DESCRIPTOR(descriptor)

    def __enter__(self) -> ComputerExecutionControllingTerminalSession:
        self._require_operation_custody(expected_state="opened")
        return self

    def __exit__(
        self,
        exception_type: object,
        exception: object,
        traceback: object,
    ) -> bool:
        del exception_type, exception, traceback
        self.close()
        return False

    def __del__(self) -> None:
        with suppress(BaseException):
            self.close()

    def __repr__(self) -> str:
        return "<Computer execution controlling-terminal session redacted>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("computer execution controlling-terminal sessions are immutable.")

    def __copy__(self) -> NoReturn:
        raise TypeError("computer execution controlling-terminal sessions are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("computer execution controlling-terminal sessions are process-local.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("computer execution controlling-terminal sessions are process-local.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("computer execution controlling-terminal sessions are process-local.")

    def __getstate__(self) -> NoReturn:
        raise TypeError("computer execution controlling-terminal sessions are process-local.")


def open_local_computer_execution_controlling_terminal() -> (
    ComputerExecutionControllingTerminalSession
):
    """Open one verified foreground native controlling-terminal session."""

    if os.name == "nt":
        from branespace.app.runtime.computer_windows.console import open_windows_controlling_console

        return open_windows_controlling_console()

    if not _POSIX_TERMINAL_AVAILABLE:
        raise ComputerExecutionControllingTerminalUnavailableError from None

    global _OPENING_DESCRIPTOR
    descriptor: int | None = None
    session: ComputerExecutionControllingTerminalSession | None = None
    published = False
    opening_failed = False
    with _SESSION_REGISTRY_LOCK:
        try:
            if _OPEN_SESSIONS or _OPENING_DESCRIPTOR is not None:
                raise RuntimeError("a controlling-terminal session is already open.")
            standard_device_identity = _require_standard_terminal_descriptors()
            descriptor = _OPEN_DESCRIPTOR(_CONTROLLING_TERMINAL_PATH, _OPEN_FLAGS)
            if type(descriptor) is not int or descriptor < 0:
                raise RuntimeError("controlling-terminal descriptor is invalid.")
            _OPENING_DESCRIPTOR = descriptor
            _require_close_on_exec(descriptor)
            (
                reverified_standard_device_identity,
                controlling_device_identity,
            ) = _require_verified_terminal_identity(
                descriptor=descriptor,
                expected_standard_device_identity=standard_device_identity,
            )
            if reverified_standard_device_identity != standard_device_identity:
                raise RuntimeError("standard terminal identity changed.")
            original_attributes = _get_terminal_attributes(descriptor)
            session = object.__new__(ComputerExecutionControllingTerminalSession)
            object.__setattr__(session, "_creator_pid", _CURRENT_PROCESS_ID())
            object.__setattr__(session, "_creator_thread", _CURRENT_THREAD())
            object.__setattr__(
                session,
                "_controlling_device_identity",
                controlling_device_identity,
            )
            object.__setattr__(session, "_descriptor", descriptor)
            object.__setattr__(session, "_input_purge_required", False)
            object.__setattr__(session, "_lock", threading.RLock())
            object.__setattr__(session, "_original_attributes", original_attributes)
            object.__setattr__(session, "_restore_required", False)
            object.__setattr__(
                session,
                "_standard_device_identity",
                standard_device_identity,
            )
            object.__setattr__(session, "_state", "opened")
            _OPEN_SESSIONS[id(session)] = session
            published = True
            _OPENING_DESCRIPTOR = None
        except BaseException:
            opening_failed = True
            if session is not None and _OPEN_SESSIONS.get(id(session)) is session:
                _OPEN_SESSIONS.pop(id(session), None)
            cleanup_complete = type(descriptor) is not int or descriptor < 0
            if type(descriptor) is int and descriptor >= 0:
                for _ in range(_CLEANUP_ATTEMPTS):
                    try:
                        _CLOSE_DESCRIPTOR(descriptor)
                    except BaseException:
                        continue
                    cleanup_complete = True
                    break
            if cleanup_complete:
                if session is not None:
                    object.__setattr__(session, "_descriptor", None)
                    object.__setattr__(session, "_state", "closed")
                _OPENING_DESCRIPTOR = None

    if opening_failed or session is None or not published:
        raise ComputerExecutionControllingTerminalUnavailableError from None
    return session


def _require_standard_terminal_descriptors() -> int:
    stdin_identity = _terminal_device_identity(0)
    stdout_identity = _terminal_device_identity(1)
    if stdin_identity != stdout_identity:
        raise RuntimeError("standard streams do not share one terminal.")
    _require_foreground_process_group((0, 1))
    return stdin_identity


def _require_verified_terminal_identity(
    *,
    descriptor: int,
    expected_standard_device_identity: int | None = None,
    expected_controlling_device_identity: int | None = None,
) -> tuple[int, int]:
    controlling_identity = _terminal_device_identity(descriptor)
    stdin_identity = _terminal_device_identity(0)
    stdout_identity = _terminal_device_identity(1)
    # The fixed /dev/tty device can retain its POSIX alias rdev (for example
    # Linux 5:0) instead of the underlying PTY rdev reported by fd 0 and fd 1.
    # Opening only that fixed path means it already denotes this process's
    # controlling terminal. Prove the standard pair agree, the alias descriptor
    # stays stable, and all three report this process group as foreground.
    if (
        stdin_identity != stdout_identity
        or (
            expected_standard_device_identity is not None
            and stdin_identity != expected_standard_device_identity
        )
        or (
            expected_controlling_device_identity is not None
            and controlling_identity != expected_controlling_device_identity
        )
    ):
        raise RuntimeError("controlling-terminal identity changed.")
    _require_foreground_process_group((0, 1, descriptor))
    return stdin_identity, controlling_identity


def _terminal_device_identity(descriptor: int) -> int:
    if not _IS_A_TERMINAL(descriptor):
        raise RuntimeError("descriptor is not a terminal.")
    descriptor_stat = _FSTAT_DESCRIPTOR(descriptor)
    mode = descriptor_stat.st_mode
    device_identity = descriptor_stat.st_rdev
    if (
        type(mode) is not int
        or not stat.S_ISCHR(mode)
        or type(device_identity) is not int
        or device_identity < 0
    ):
        raise RuntimeError("terminal device identity is invalid.")
    return device_identity


def _require_foreground_process_group(descriptors: tuple[int, ...]) -> None:
    if _GET_PROCESS_GROUP is None or _GET_FOREGROUND_PROCESS_GROUP is None:
        raise RuntimeError("terminal process-group inspection is unavailable.")
    process_group = _GET_PROCESS_GROUP()
    if type(process_group) is not int or process_group <= 0:
        raise RuntimeError("process group is invalid.")
    for descriptor in descriptors:
        foreground_group = _GET_FOREGROUND_PROCESS_GROUP(descriptor)
        if (
            type(foreground_group) is not int
            or foreground_group <= 0
            or foreground_group != process_group
        ):
            raise RuntimeError("process is not in the terminal foreground.")


def _require_close_on_exec(descriptor: int) -> None:
    if _GET_DESCRIPTOR_FLAGS is None:
        raise RuntimeError("descriptor flag inspection is unavailable.")
    descriptor_flags = _GET_DESCRIPTOR_FLAGS(descriptor, _DESCRIPTOR_FLAGS_COMMAND)
    if type(descriptor_flags) is not int or descriptor_flags & _CLOSE_ON_EXEC_FLAG == 0:
        raise RuntimeError("controlling-terminal descriptor is not close-on-exec.")


def _get_terminal_attributes(descriptor: int) -> list[Any]:
    if _TERMINAL_GET_ATTRIBUTES is None:
        raise RuntimeError("terminal attribute inspection is unavailable.")
    return _copy_terminal_attributes(_TERMINAL_GET_ATTRIBUTES(descriptor))


def _set_terminal_attributes(
    descriptor: int,
    attributes: list[Any],
    *,
    when: int = _APPLY_ATTRIBUTES_NOW,
) -> None:
    if _TERMINAL_SET_ATTRIBUTES is None:
        raise RuntimeError("terminal attribute mutation is unavailable.")
    _TERMINAL_SET_ATTRIBUTES(
        descriptor,
        when,
        _copy_terminal_attributes(attributes),
    )


def _copy_terminal_attributes(attributes: object) -> list[Any]:
    if type(attributes) is not list or len(attributes) != 7:
        raise RuntimeError("terminal attributes are invalid.")
    copied = list(attributes)
    control_characters = copied[_CONTROL_CHARACTERS_INDEX]
    if type(control_characters) is not list:
        raise RuntimeError("terminal control characters are invalid.")
    copied[_CONTROL_CHARACTERS_INDEX] = list(control_characters)
    local_mode = copied[_LOCAL_MODE_INDEX]
    if type(local_mode) is not int:
        raise RuntimeError("terminal local mode is invalid.")
    maximum_index = max(_MINIMUM_INPUT_INDEX, _INPUT_TIMEOUT_INDEX)
    if len(control_characters) <= maximum_index:
        raise RuntimeError("terminal control characters are incomplete.")
    return copied


def _hidden_terminal_attributes(original_attributes: list[Any]) -> list[Any]:
    hidden = _copy_terminal_attributes(original_attributes)
    disabled_flags = _ECHO_FLAG | _CANONICAL_INPUT_FLAG
    for optional_flag in _OPTIONAL_ECHO_FLAGS:
        disabled_flags |= optional_flag
    hidden[_LOCAL_MODE_INDEX] &= ~disabled_flags
    control_characters = hidden[_CONTROL_CHARACTERS_INDEX]
    # Python's termios wrapper represents these two positions as integers
    # while canonical mode is disabled, even when the same positions were
    # returned as one-byte values under the original canonical attributes.
    control_characters[_MINIMUM_INPUT_INDEX] = 1
    control_characters[_INPUT_TIMEOUT_INDEX] = 0
    return hidden


def _read_bounded_line(
    descriptor: int,
    *,
    maximum_content_bytes: int,
    interruption_event: threading.Event | None = None,
) -> bytearray:
    collected = bytearray()
    try:
        while True:
            remaining_with_lf = maximum_content_bytes + 1 - len(collected)
            if remaining_with_lf <= 0:
                raise _TerminalInputRejected
            if interruption_event is not None:
                _reject_if_interrupted(interruption_event)
                try:
                    readable, writable, exceptional = _WAIT_FOR_READABLE(
                        (descriptor,),
                        (),
                        (),
                        _INTERRUPTION_POLL_SECONDS,
                    )
                except OSError as error:
                    if error.errno != errno.EINTR:
                        raise
                    _reject_if_interrupted(interruption_event)
                    continue
                _reject_if_interrupted(interruption_event)
                if writable or exceptional:
                    raise RuntimeError("terminal input readiness is invalid.")
                if not readable:
                    continue
                if tuple(readable) != (descriptor,):
                    raise RuntimeError("terminal input readiness is invalid.")
            try:
                chunk = _READ_DESCRIPTOR(
                    descriptor,
                    min(_READ_CHUNK_BYTES, remaining_with_lf + 1),
                )
            except OSError as error:
                if error.errno != errno.EINTR:
                    raise
                _reject_if_interrupted(interruption_event)
                continue
            _reject_if_interrupted(interruption_event)
            if type(chunk) is not bytes or not chunk:
                raise _TerminalInputRejected
            newline_offset = chunk.find(b"\n")
            if newline_offset >= 0:
                collected.extend(chunk[:newline_offset])
                if newline_offset != len(chunk) - 1 or len(collected) > maximum_content_bytes:
                    raise _TerminalInputRejected
                return collected
            collected.extend(chunk)
            if len(collected) > maximum_content_bytes:
                raise _TerminalInputRejected
    except BaseException:
        _wipe_bytearray(collected)
        raise


def _require_interruption_event(
    value: object,
) -> threading.Event | None:
    if value is not None and type(value) is not threading.Event:
        raise _TerminalInputRejected
    return value


def _reject_if_interrupted(value: threading.Event | None) -> None:
    if value is not None and value.is_set():
        raise _TerminalInputInterrupted


def _queued_input_bytes(descriptor: int) -> int:
    if _IO_CONTROL is None or _INPUT_QUEUE_BYTES_COMMAND is None:
        raise RuntimeError("terminal input-queue inspection is unavailable.")
    queued = array.array("i", (0,))
    result = _IO_CONTROL(
        descriptor,
        _INPUT_QUEUE_BYTES_COMMAND,
        queued,
        True,
    )
    count = queued[0]
    if type(result) is not int or type(count) is not int or count < 0:
        raise RuntimeError("terminal input-queue inspection failed.")
    return count


def _write_all(descriptor: int, content: bytes) -> None:
    offset = 0
    while offset < len(content):
        written = _WRITE_DESCRIPTOR(descriptor, content[offset:])
        if type(written) is not int or written <= 0 or written > len(content) - offset:
            raise RuntimeError("terminal display write failed.")
        offset += written


def _drain_terminal(descriptor: int) -> None:
    if _TERMINAL_DRAIN is None:
        raise RuntimeError("terminal output drain is unavailable.")
    _TERMINAL_DRAIN(descriptor)


def _flush_terminal_input(descriptor: int) -> None:
    if _TERMINAL_FLUSH is None:
        raise RuntimeError("terminal input flush is unavailable.")
    _TERMINAL_FLUSH(descriptor, _FLUSH_INPUT)


def _require_safe_display_bytes(value: object) -> bytes:
    if type(value) is not bytes or not value:
        raise _TerminalInputRejected
    if any(byte != 0x0A and not 0x20 <= byte <= 0x7E for byte in value):
        raise _TerminalInputRejected
    return value


def _require_expected_phrase(value: object) -> bytes:
    if (
        type(value) is not bytes
        or not value
        or len(value) > _MAX_APPROVAL_PHRASE_CONTENT_BYTES
        or any(byte < 0x20 or byte > 0x7E for byte in value)
    ):
        raise _TerminalInputRejected
    return value


def _require_unique_expected_phrases(value: object) -> tuple[bytes, ...]:
    if type(value) is not tuple or not value or len(value) > _MAX_EXACT_SELECTION_PHRASES:
        raise _TerminalInputRejected
    phrases = tuple(_require_expected_phrase(phrase) for phrase in value)
    if len(set(phrases)) != len(phrases):
        raise _TerminalInputRejected
    return phrases


def _wipe_bytearray(value: object) -> None:
    if type(value) is bytearray:
        for index in range(len(value)):
            value[index] = 0


def _unregister_open_session_locked(
    session: ComputerExecutionControllingTerminalSession,
) -> None:
    if _OPEN_SESSIONS.get(id(session)) is session:
        _OPEN_SESSIONS.pop(id(session), None)
