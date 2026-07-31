from __future__ import annotations


class _Terminal:
    def __init__(self, calls: list[str], *, selected_index: int) -> None:
        self.calls = calls
        self.selected_index = selected_index
        self.display_bytes: bytes | None = None
        self.accepted_phrases: tuple[bytes, ...] | None = None

    def __enter__(self) -> _Terminal:
        self.calls.append("terminal.open")
        return self

    def __exit__(self, *_args: object) -> None:
        self.calls.append("terminal.close")

    def present_and_select_exact(
        self,
        *,
        display_bytes: bytes,
        accepted_phrases: tuple[bytes, ...],
    ) -> int:
        self.calls.append("terminal.select")
        self.display_bytes = display_bytes
        self.accepted_phrases = accepted_phrases
        return self.selected_index


class _FakeTerminal:
    def __init__(
        self,
        *,
        packet_bytes: bytes,
        presenter_approved: bool = True,
        events: list[str] | None = None,
        read_error: BaseException | None = None,
        present_error: BaseException | None = None,
        close_error: BaseException | None = None,
    ) -> None:
        self.packet_bytes = packet_bytes
        self.presenter_approved = presenter_approved
        self.events = [] if events is None else events
        self.read_error = read_error
        self.present_error = present_error
        self.close_error = close_error
        self.closed = False
        self.display_bytes: bytes | None = None
        self.expected_phrase: bytes | None = None

    def __enter__(self) -> _FakeTerminal:
        self.events.append("terminal_enter")
        return self

    def __exit__(self, *args: object) -> bool:
        del args
        self.events.append("terminal_exit")
        self.closed = True
        if self.close_error is not None:
            raise self.close_error
        return False

    def read_hidden_approval_packet(self) -> bytes:
        self.events.append("terminal_read")
        if self.read_error is not None:
            raise self.read_error
        return self.packet_bytes

    def present_and_confirm(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> bool:
        self.events.append("terminal_present")
        self.display_bytes = display_bytes
        self.expected_phrase = expected_phrase
        if self.present_error is not None:
            raise self.present_error
        return self.presenter_approved

    def present_and_confirm_prepared(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> bool:
        self.events.append("terminal_present_prepared")
        self.display_bytes = display_bytes
        self.expected_phrase = expected_phrase
        if self.present_error is not None:
            raise self.present_error
        return self.presenter_approved


def _open_fake_terminal(terminal: _FakeTerminal):
    def open_terminal() -> _FakeTerminal:
        terminal.events.append("terminal_open")
        return terminal

    return open_terminal
