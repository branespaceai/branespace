"""Exact-phrase local approval on the foreground Windows classic console.

This is the existing local terminal presenter, not another approval authority.
Pipes, redirected standard streams and pseudoconsoles fail closed. Like the
POSIX presenter, this is a cooperative local-user boundary, not containment
against other programs running as that user.
"""

from __future__ import annotations

import hmac
import os
import threading

from branespace.app.runtime.computer import execution_terminal as shared

from .console_api import WindowsConsoleApi

_REGISTRY_LOCK = threading.Lock()
_ACTIVE = None
_FACTORY = object()


class _Rejected(Exception):
    pass


class _Interrupted(Exception):
    pass


def _characters(record):
    if record.kind == 1 and record.event.key.down and record.event.key.character:
        return record.event.key.character, record.event.key.repeat
    return None


class _WindowsConsoleSession:
    def __init__(self, factory):
        if factory is not _FACTORY:
            raise TypeError("approval console sessions must be host-created")
        self.api = WindowsConsoleApi()
        self.creator = os.getpid(), threading.current_thread()
        self.identity = self.api.identity()
        self.input = self.output = None
        self.original = self.expected = None
        self.output_mode = None
        self.state = "opening"

    def open(self):
        self.input = self.api.open("CONIN$")
        self.output = self.api.open("CONOUT$")
        self.original = self.expected = self.api.mode(self.input)
        self.output_mode = self.api.mode(self.output)
        self.state = "opened"
        self._verify()
        self._empty()

    def _verify(self, state=None):
        if (
            self.creator != (os.getpid(), threading.current_thread())
            or self.state == "closed"
            or (state is not None and self.state != state)
            or self.api.identity() != self.identity
            or self.api.mode(self.input) != self.expected
            or self.api.mode(self.output) != self.output_mode
        ):
            raise OSError("Windows approval console custody changed.")

    def _empty(self):
        count = self.api.queued_count(self.input)
        if count > 4096:
            raise _Rejected
        if count:
            records = self.api.records(self.input, count, peek=True)
            if any(_characters(record) is not None for record in records):
                raise _Rejected
            # Ignore key-up/window/mouse records, never pre-accept typed content.
            self.api.records(self.input, len(records))

    def _raw(self):
        # Disable processed, line, echo, quick-edit and VT input. Extended flags
        # make the quick-edit change effective; preserve unrelated original bits.
        mode = (self.original | 0x80) & ~(0x01 | 0x02 | 0x04 | 0x40 | 0x200)
        self.expected = mode  # restoration remains required if SetConsoleMode raises
        self.api.set_mode(self.input, mode)

    def _restore(self):
        if self.input is not None and self.original is not None:
            self.api.set_mode(self.input, self.original)
            self.expected = self.original

    def _line(self, bound, *, echo=False, interruption_event=None):
        units = bytearray()
        try:
            while True:
                self._verify()
                if interruption_event is not None and interruption_event.is_set():
                    raise _Interrupted
                if not self.api.wait(self.input):
                    continue
                # One record at a time preserves the boundary after Enter.
                for record in self.api.records(self.input, 1):
                    value = _characters(record)
                    if value is None:
                        continue
                    character, repeat = value
                    if not 1 <= repeat <= 128:
                        raise _Rejected
                    for _ in range(repeat):
                        if character == 3:
                            raise _Interrupted
                        if character == 13:
                            if repeat != 1:
                                raise _Rejected
                            self._empty()
                            text = units.decode("utf-16-le")
                            result = bytearray(text.encode("utf-8"))
                            if len(result) > bound:
                                shared._wipe_bytearray(result)
                                raise _Rejected
                            if echo:
                                self.api.write(self.output, "\n")
                            return result
                        if character == 8:
                            if units:
                                del units[-2:]
                                if echo:
                                    # Phrase input is ASCII, so one cell per byte.
                                    self.api.write(self.output, "\b \b")
                            continue
                        if character < 32 or (echo and character > 126):
                            raise _Rejected
                        units.extend(character.to_bytes(2, "little"))
                        if len(units) > bound * 2:
                            raise _Rejected
                        if echo:
                            self.api.write(self.output, chr(character))
        finally:
            shared._wipe_bytearray(units)

    def _hidden(self, bound, readiness=None):
        value = None
        try:
            self._verify("opened")
            self._empty()
            self._raw()
            if readiness is not None:
                self.api.write(self.output, readiness)
            value = self._line(bound)
            self.state = "packet_read"
            return bytes(value)
        except BaseException as error:
            self._failed(error)
        finally:
            shared._wipe_bytearray(value)

    def read_hidden_approval_packet(self):
        return self._hidden(131072)

    def read_hidden_sequential_run_challenge_packet(self):
        return self._hidden(
            2097152, "Paste the exact sequential Run challenge packet, then press Enter:\n"
        )

    def present_and_confirm(self, *, display_bytes, expected_phrase):
        return self._present(display_bytes, (expected_phrase,), "packet_read") == 0

    def present_and_confirm_prepared(
        self, *, display_bytes, expected_phrase, interruption_event=None
    ):
        return self._present(display_bytes, (expected_phrase,), "opened", interruption_event) == 0

    def present_and_select_exact(self, *, display_bytes, accepted_phrases, interruption_event=None):
        result = self._present(display_bytes, accepted_phrases, "opened", interruption_event)
        if result is None:
            raise shared.ComputerExecutionControllingTerminalInputError from None
        return result

    def _present(self, display, phrases, state, interruption_event=None):
        phrase = None
        try:
            display = shared._require_safe_display_bytes(display)
            phrases = shared._require_unique_expected_phrases(phrases)
            if interruption_event is not None and type(interruption_event) is not threading.Event:
                raise _Rejected
            self._verify(state)
            self._empty()
            self._restore()
            self.api.write(self.output, display.decode("ascii"))
            self._verify()
            self._empty()
            self._raw()
            self.state = "presenting"
            phrase = self._line(80, echo=True, interruption_event=interruption_event)
            self._verify()
            self._empty()
            if interruption_event is not None and interruption_event.is_set():
                raise _Interrupted
            matches = [i for i, value in enumerate(phrases) if hmac.compare_digest(phrase, value)]
            self.close()
            return matches[0] if len(matches) == 1 else None
        except BaseException as error:
            self._failed(error)
        finally:
            shared._wipe_bytearray(phrase)

    def _failed(self, error):
        try:
            self.close()
        except BaseException:
            raise shared.ComputerExecutionControllingTerminalUnavailableError from None
        if isinstance(error, _Interrupted):
            raise shared.ComputerExecutionControllingTerminalInterruptedError from None
        if isinstance(error, (_Rejected, UnicodeError, shared._TerminalInputRejected)):
            raise shared.ComputerExecutionControllingTerminalInputError from None
        raise shared.ComputerExecutionControllingTerminalUnavailableError from None

    def close(self):
        global _ACTIVE
        if self.creator != (os.getpid(), threading.current_thread()):
            raise shared.ComputerExecutionControllingTerminalUnavailableError from None
        if self.state == "closed":
            return
        # If restoration/close cannot be confirmed, keep this session registered
        # so that a new approval cannot reuse uncertain console state.
        try:
            if self.input is not None:
                self.api.flush(self.input)
                self._restore()
            if self.output is not None:
                self.api.close(self.output)
                self.output = None
            if self.input is not None:
                self.api.close(self.input)
                self.input = None
            self.state = "closed"
            with _REGISTRY_LOCK:
                if _ACTIVE is self:
                    _ACTIVE = None
        except BaseException:
            raise shared.ComputerExecutionControllingTerminalUnavailableError from None

    def __enter__(self):
        self._verify("opened")
        return self

    def __exit__(self, *_):
        self.close()

    def __repr__(self):
        return "<WindowsApprovalConsole redacted>"

    def __reduce__(self):
        raise TypeError("approval console sessions cannot be serialized")


def open_windows_controlling_console():
    global _ACTIVE
    session = None
    try:
        with _REGISTRY_LOCK:
            if _ACTIVE is not None:
                raise OSError("An approval console is already held.")
            session = _WindowsConsoleSession(_FACTORY)
            _ACTIVE = session
        session.open()
        return session
    except BaseException as error:
        if session is not None:
            session._failed(error)
        raise shared.ComputerExecutionControllingTerminalUnavailableError from None
