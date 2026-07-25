from __future__ import annotations

import inspect
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.runtime.computer_execution_terminal import (
    ComputerExecutionControllingTerminalInputError,
    ComputerExecutionControllingTerminalUnavailableError,
)
from branespace.app.services.computer_executions import presenter
from branespace.app.services.computer_executions.challenge_packets import (
    parse_unique_computer_execution_challenge_packet,
    verify_computer_execution_challenge_packet,
)
from branespace.app.services.computer_executions.persistence import (
    ComputerChallengePresenterDecisionReceipt,
    ComputerChallengePresenterDecisionResult,
    ComputerChallengePresenterDecisionState,
    ComputerExecutionPersistenceOutcomeUnknownError,
    ComputerExecutionPersistenceUnavailableError,
    prepare_durable_challenge,
    read_durable_challenge,
)
from branespace.app.services.computer_executions.presenter import (
    LocalComputerExecutionPresenterState,
    approve_prepared_supervised_computer_execution_from_local_controlling_terminal,
    approve_supervised_computer_execution_from_local_controlling_terminal,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.kernel.domain.capability_contracts import canonical_json_bytes
from branespace.kernel.domain.computer_execution_supervision import (
    COMPUTER_EXECUTION_ACTOR_ID,
    COMPUTER_EXECUTION_APPROVAL_METHOD,
    COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
    COMPUTER_EXECUTION_PRESENTER_ID,
    COMPUTER_EXECUTION_WARNING_ID,
    ComputerExecutionChallengePacket,
    ComputerExecutionChallengeToken,
    ComputerExecutionPlan,
    ComputerSupervisedChallenge,
    ComputerSupervisedChallengeInvalidationCode,
    approve_computer_supervised_challenge,
    create_prepared_computer_supervised_challenge,
    expire_computer_supervised_challenge,
    invalidate_computer_supervised_challenge,
)
from branespace.kernel.domain.computer_resources import (
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionRequest,
)

APP_HOME = Path("/tmp/brane-presenter-app-home")
CHALLENGE_ID = "00000000-0000-4000-8000-000000000301"
HOST_GENERATION_ID = "00000000-0000-4000-8000-000000000302"
RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000303"
PHYSICAL_RESOURCE_LOCK_ID = "sha256:" + ("1" * 64)
BINDING_DIGEST = "sha256:" + ("2" * 64)
POLICY_DIGEST = "sha256:" + ("3" * 64)
LIMITS_DIGEST = "sha256:" + ("4" * 64)
ISSUED_AT = "2026-07-22T12:00:00Z"
ACCESS_AT = "2026-07-22T12:00:01Z"
DECIDED_AT = "2026-07-22T12:00:02Z"
EXPIRES_AT = "2026-07-22T12:05:00Z"
AUTHORITY_SCOPE = "bearer:computer-execution-presenter"
TOKEN_BYTES = bytes(range(32))


def _fixture(
    *,
    command_origin: str = "local.http",
    request_payload: dict[str, object] | None = None,
    challenge_id: str = CHALLENGE_ID,
) -> tuple[
    bytes,
    ComputerExecutionChallengePacket,
    ComputerExecutionPlan,
    ComputerSupervisedChallenge,
]:
    request = ComputerExecutionRequest.from_payload(
        (
            {
                "schema_version": 1,
                "executable": "/bin/printf",
                "arguments": ["hello", "world"],
                "cwd": "/tmp",
            }
            if request_payload is None
            else request_payload
        ),
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )
    token = ComputerExecutionChallengeToken(TOKEN_BYTES)
    plan = ComputerExecutionPlan(
        schema_id=COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
        profile_id=COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
        challenge_id=challenge_id,
        host_generation_id=HOST_GENERATION_ID,
        command_name=COMPUTER_EXECUTION_COMMAND_NAME,
        command_origin=command_origin,
        actor_id=COMPUTER_EXECUTION_ACTOR_ID,
        authority_scope=AUTHORITY_SCOPE,
        presenter_id=COMPUTER_EXECUTION_PRESENTER_ID,
        approval_method=COMPUTER_EXECUTION_APPROVAL_METHOD,
        resource_reference=RESOURCE_REFERENCE,
        binding_digest=BINDING_DIGEST,
        policy_digest=POLICY_DIGEST,
        limits_digest=LIMITS_DIGEST,
        issued_at=ISSUED_AT,
        expires_at=EXPIRES_AT,
        warning_id=COMPUTER_EXECUTION_WARNING_ID,
        request_schema_id=COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
        request=request,
    )
    packet = ComputerExecutionChallengePacket(
        schema_id=COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
        challenge_id=challenge_id,
        challenge_token=token,
        resource_reference=RESOURCE_REFERENCE,
        request=request,
    )
    prepared = create_prepared_computer_supervised_challenge(
        plan=plan,
        physical_resource_lock_id=PHYSICAL_RESOURCE_LOCK_ID,
        token=token,
    )
    return (
        canonical_json_bytes(packet.to_transport_payload()),
        packet,
        plan,
        prepared,
    )


def _verified(
    *,
    request_payload: dict[str, object] | None = None,
    command_origin: str = "local.http",
) -> presenter.VerifiedComputerExecutionChallengePacket:
    packet_bytes, _, _, challenge = _fixture(
        request_payload=request_payload,
        command_origin=command_origin,
    )
    payload = presenter._decode_exact_canonical_packet(packet_bytes)
    assert payload is not None
    parsed = parse_unique_computer_execution_challenge_packet(payload)
    assert parsed is not None
    verified = verify_computer_execution_challenge_packet(
        parsed=parsed,
        challenge=challenge,
    )
    assert verified is not None
    return verified


def _decision_result(
    *,
    state: ComputerChallengePresenterDecisionState,
    expected: ComputerSupervisedChallenge,
    presenter_approved: bool,
    transitioned_at: str,
) -> ComputerChallengePresenterDecisionResult:
    receipt: ComputerChallengePresenterDecisionReceipt | None = None
    if state is ComputerChallengePresenterDecisionState.APPROVED:
        if presenter_approved is not True:
            raise ValueError("approved fixture requires approval.")
        challenge = approve_computer_supervised_challenge(
            expected,
            transitioned_at=transitioned_at,
        )
        receipt = ComputerChallengePresenterDecisionReceipt(challenge=challenge)
    elif state is ComputerChallengePresenterDecisionState.PRESENTER_DENIED:
        if presenter_approved is not False:
            raise ValueError("denied fixture requires rejection.")
        challenge = invalidate_computer_supervised_challenge(
            expected,
            transitioned_at=transitioned_at,
            invalidation_code=(ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED),
        )
        receipt = ComputerChallengePresenterDecisionReceipt(challenge=challenge)
    elif state is ComputerChallengePresenterDecisionState.EXPIRED:
        challenge = expire_computer_supervised_challenge(
            expected,
            transitioned_at=transitioned_at,
        )
        receipt = ComputerChallengePresenterDecisionReceipt(challenge=challenge)
    return ComputerChallengePresenterDecisionResult(
        state=state,
        receipt=receipt,
    )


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


class ComputerExecutionPresenterCanonicalPacketTests(unittest.TestCase):
    def test_decoder_accepts_only_exact_canonical_bounded_object(self) -> None:
        packet_bytes, packet, _, _ = _fixture()

        self.assertEqual(
            presenter._decode_exact_canonical_packet(packet_bytes),
            packet.to_transport_payload(),
        )

        decoded = packet_bytes.decode("utf-8")
        malformed = (
            b"",
            b" " + packet_bytes,
            packet_bytes + b"\n",
            decoded.replace(":", ": ", 1).encode("utf-8"),
            b"\xef\xbb\xbf" + packet_bytes,
            b"\xff",
            b"[]",
            b'{"value":1.0}',
            b'{"value":NaN}',
            b'{"value":Infinity}',
            b'{"value":9223372036854775808}',
            b'{"value":-9223372036854775809}',
            b'{"value":1,"value":1}',
            b"{" + (b'"x":"' + b"a" * 131_073 + b'"}'),
        )
        for value in malformed:
            with self.subTest(value=value[:40]):
                self.assertIsNone(presenter._decode_exact_canonical_packet(value))

    def test_decoder_uses_signed_64_bit_integer_language(self) -> None:
        for value in (-(1 << 63), (1 << 63) - 1):
            with self.subTest(value=value):
                encoded = canonical_json_bytes({"value": value})
                self.assertEqual(
                    presenter._decode_exact_canonical_packet(encoded),
                    {"value": value},
                )

    def test_noncanonical_or_structurally_invalid_packet_never_reads_durability(
        self,
    ) -> None:
        packet_bytes, _, _, _ = _fixture()
        cases = (
            b" " + packet_bytes,
            canonical_json_bytes({"not": "a challenge packet"}),
        )
        for value in cases:
            terminal = _FakeTerminal(packet_bytes=value)
            with (
                self.subTest(value=value[:40]),
                patch.object(
                    presenter,
                    "open_local_computer_execution_controlling_terminal",
                    side_effect=_open_fake_terminal(terminal),
                ),
                patch.object(presenter, "read_durable_challenge") as durable_read,
            ):
                state = approve_supervised_computer_execution_from_local_controlling_terminal(
                    app_home=APP_HOME
                )

            self.assertIs(
                state,
                LocalComputerExecutionPresenterState.APPROVAL_DENIED,
            )
            durable_read.assert_not_called()
            self.assertTrue(terminal.closed)


class ComputerExecutionPresenterRendererTests(unittest.TestCase):
    def test_warning_fields_instruction_and_phrase_are_exact_bytes(self) -> None:
        verified = _verified()

        display, phrase = presenter._render_presenter_display(verified)

        fingerprint = verified.fingerprint.encode("ascii")
        expected = (
            b"WARNING: This command will run with your current user account on this "
            b"trusted host. It can read, change, or delete files and use the network. "
            b"Branespace does not isolate it or guarantee that child processes or side "
            b"effects stop. Review every field before approving.\n"
            b'executable = "/bin/printf"\n'
            b'cwd = "/tmp"\n'
            b'argument[0] = "hello"\n'
            b'argument[1] = "world"\n'
            b'approval_phrase = "execute ' + fingerprint + b'"\n'
        )
        self.assertEqual(display, expected)
        self.assertEqual(phrase, b"execute " + fingerprint)
        self.assertTrue(display.isascii())

    def test_ascii_renderer_uses_no_normalization_or_short_escapes(self) -> None:
        cases = {
            "printable ~": b'"printable ~"',
            '"\\': b'"\\"\\\\"',
            "\n\t": b'"\\u000A\\u0009"',
            "\u00e9": b'"\\u00E9"',
            "\U0001f600": b'"\\uD83D\\uDE00"',
            "e\u0301": b'"e\\u0301"',
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(presenter._quote_display_value(value), expected)

        self.assertNotEqual(
            presenter._quote_display_value("\u00e9"),
            presenter._quote_display_value("e\u0301"),
        )
        for value in ("\ud800", "\udfff"):
            with self.subTest(value=repr(value)), self.assertRaises(ValueError):
                presenter._quote_display_value(value)

    def test_plan_fields_are_separate_and_never_rendered_as_one_shell_command(
        self,
    ) -> None:
        verified = _verified(
            request_payload={
                "schema_version": 1,
                "executable": '/tmp/tool"\\\u00e9',
                "arguments": ["first value", "\U0001f600", "e\u0301"],
                "cwd": "/tmp",
            }
        )

        display, _ = presenter._render_presenter_display(verified)

        self.assertIn(b'executable = "/tmp/tool\\"\\\\\\u00E9"\n', display)
        self.assertIn(b'argument[0] = "first value"\n', display)
        self.assertIn(b'argument[1] = "\\uD83D\\uDE00"\n', display)
        self.assertIn(b'argument[2] = "e\\u0301"\n', display)
        self.assertNotIn(b"/tmp/tool first value", display)
        self.assertTrue(display.isascii())


class ComputerExecutionPresenterOrchestrationTests(unittest.TestCase):
    def test_public_boundary_takes_only_one_keyword_only_app_home(self) -> None:
        signature = inspect.signature(
            approve_supervised_computer_execution_from_local_controlling_terminal
        )

        self.assertEqual(tuple(signature.parameters), ("app_home",))
        self.assertIs(
            signature.parameters["app_home"].kind,
            inspect.Parameter.KEYWORD_ONLY,
        )
        self.assertEqual(
            tuple(state.value for state in LocalComputerExecutionPresenterState),
            (
                "approved",
                "presenter_denied",
                "challenge_expired",
                "approval_denied",
                "unavailable",
                "outcome_unknown",
            ),
        )
        for forbidden in (
            "packet",
            "token",
            "phrase",
            "stream",
            "descriptor",
            "origin",
            "clock",
            "approved",
        ):
            self.assertNotIn(forbidden, str(signature).lower())

    def test_prepared_boundary_accepts_only_app_home_and_in_memory_packet(self) -> None:
        signature = inspect.signature(
            approve_prepared_supervised_computer_execution_from_local_controlling_terminal
        )

        self.assertEqual(tuple(signature.parameters), ("app_home", "packet_payload"))
        self.assertTrue(
            all(
                parameter.kind is inspect.Parameter.KEYWORD_ONLY
                for parameter in signature.parameters.values()
            )
        )

    def test_prepared_packet_uses_same_persistence_flow_without_hidden_read(self) -> None:
        _, packet, _, prepared = _fixture(command_origin="local.cli")
        events: list[str] = []
        terminal = _FakeTerminal(packet_bytes=b"must-not-be-read", events=events)
        applied: dict[str, object] = {}

        def read_challenge(**kwargs: object) -> ComputerSupervisedChallenge:
            del kwargs
            events.append("immutable_read")
            return prepared

        def access_challenge(**kwargs: object) -> ComputerSupervisedChallenge:
            del kwargs
            events.append("access")
            return prepared

        def apply_decision(**kwargs: object) -> ComputerChallengePresenterDecisionResult:
            events.append("apply")
            applied["terminal_closed"] = terminal.closed
            return _decision_result(
                state=ComputerChallengePresenterDecisionState.APPROVED,
                expected=kwargs["expected"],
                presenter_approved=kwargs["presenter_approved"],
                transitioned_at=kwargs["transitioned_at"],
            )

        with (
            patch.object(
                presenter,
                "open_local_computer_execution_controlling_terminal",
                side_effect=_open_fake_terminal(terminal),
            ),
            patch.object(
                presenter,
                "read_durable_challenge",
                side_effect=read_challenge,
            ),
            patch.object(
                presenter,
                "access_durable_challenge",
                side_effect=access_challenge,
            ),
            patch.object(
                presenter,
                "apply_presenter_decision",
                side_effect=apply_decision,
            ),
            patch.object(
                presenter,
                "_current_utc_timestamp",
                side_effect=(ACCESS_AT, DECIDED_AT),
            ),
        ):
            state = approve_prepared_supervised_computer_execution_from_local_controlling_terminal(
                app_home=APP_HOME,
                packet_payload=packet.to_transport_payload(),
            )

        self.assertIs(state, LocalComputerExecutionPresenterState.APPROVED)
        self.assertNotIn("terminal_read", events)
        self.assertEqual(
            events,
            [
                "terminal_open",
                "terminal_enter",
                "immutable_read",
                "access",
                "terminal_present_prepared",
                "terminal_exit",
                "apply",
            ],
        )
        self.assertEqual(applied, {"terminal_closed": True})

    def test_approval_command_policy_denial_precedes_terminal_and_durability(self) -> None:
        _, packet, _, _ = _fixture()
        denied_admission = Mock(return_value=False)
        with (
            patch.object(
                presenter,
                "admit_local_cli_supervised_computer_execution_approval",
                denied_admission,
            ),
            patch.object(
                presenter,
                "open_local_computer_execution_controlling_terminal",
            ) as open_terminal,
            patch.object(presenter, "read_durable_challenge") as durable_read,
        ):
            pasted = approve_supervised_computer_execution_from_local_controlling_terminal(
                app_home=APP_HOME
            )
            prepared = (
                approve_prepared_supervised_computer_execution_from_local_controlling_terminal(
                    app_home=APP_HOME,
                    packet_payload=packet.to_transport_payload(),
                )
            )

        self.assertIs(pasted, LocalComputerExecutionPresenterState.APPROVAL_DENIED)
        self.assertIs(prepared, LocalComputerExecutionPresenterState.APPROVAL_DENIED)
        self.assertEqual(denied_admission.call_count, 2)
        open_terminal.assert_not_called()
        durable_read.assert_not_called()

    def test_exact_order_keeps_packet_hidden_until_access_reverification_and_closes_before_write(
        self,
    ) -> None:
        packet_bytes, _, _, prepared = _fixture()
        events: list[str] = []
        terminal = _FakeTerminal(packet_bytes=packet_bytes, events=events)
        real_parser = presenter.parse_unique_computer_execution_challenge_packet
        real_verifier = presenter.verify_computer_execution_challenge_packet
        applied: dict[str, object] = {}

        def parse_packet(payload: object):
            events.append("parse")
            return real_parser(payload)

        def read_challenge(*, app_home: Path, challenge_id: str):
            del app_home, challenge_id
            events.append("immutable_read")
            return prepared

        def verify_packet(*, parsed: object, challenge: ComputerSupervisedChallenge):
            events.append("verify")
            return real_verifier(parsed=parsed, challenge=challenge)

        def timestamp() -> str:
            events.append("clock")
            return ACCESS_AT if events.count("clock") == 1 else DECIDED_AT

        def access_challenge(*, app_home: Path, challenge_id: str, now: str):
            del app_home, challenge_id
            self.assertEqual(now, ACCESS_AT)
            events.append("access")
            return prepared

        def apply_decision(
            *,
            app_home: Path,
            expected: ComputerSupervisedChallenge,
            presenter_approved: bool,
            transitioned_at: str,
        ):
            del app_home
            events.append("apply")
            applied.update(
                terminal_closed=terminal.closed,
                expected=expected,
                presenter_approved=presenter_approved,
                transitioned_at=transitioned_at,
            )
            return _decision_result(
                state=ComputerChallengePresenterDecisionState.APPROVED,
                expected=expected,
                presenter_approved=presenter_approved,
                transitioned_at=transitioned_at,
            )

        with (
            patch.object(
                presenter,
                "open_local_computer_execution_controlling_terminal",
                side_effect=_open_fake_terminal(terminal),
            ),
            patch.object(
                presenter,
                "parse_unique_computer_execution_challenge_packet",
                side_effect=parse_packet,
            ),
            patch.object(
                presenter,
                "read_durable_challenge",
                side_effect=read_challenge,
            ),
            patch.object(
                presenter,
                "verify_computer_execution_challenge_packet",
                side_effect=verify_packet,
            ),
            patch.object(
                presenter,
                "access_durable_challenge",
                side_effect=access_challenge,
            ),
            patch.object(
                presenter,
                "_current_utc_timestamp",
                side_effect=timestamp,
            ),
            patch.object(
                presenter,
                "apply_presenter_decision",
                side_effect=apply_decision,
            ),
        ):
            state = approve_supervised_computer_execution_from_local_controlling_terminal(
                app_home=APP_HOME
            )

        self.assertIs(state, LocalComputerExecutionPresenterState.APPROVED)
        self.assertEqual(
            applied,
            {
                "terminal_closed": True,
                "expected": prepared,
                "presenter_approved": True,
                "transitioned_at": DECIDED_AT,
            },
        )
        self.assertEqual(
            events,
            [
                "terminal_open",
                "terminal_enter",
                "terminal_read",
                "parse",
                "immutable_read",
                "verify",
                "clock",
                "access",
                "verify",
                "terminal_present",
                "terminal_exit",
                "clock",
                "apply",
            ],
        )

    def test_presenter_is_origin_policy_free(self) -> None:
        for origin in ("local.cli", "local.http"):
            with self.subTest(origin=origin):
                packet_bytes, _, _, prepared = _fixture(command_origin=origin)
                terminal = _FakeTerminal(packet_bytes=packet_bytes)
                with (
                    patch.object(
                        presenter,
                        "open_local_computer_execution_controlling_terminal",
                        side_effect=_open_fake_terminal(terminal),
                    ),
                    patch.object(
                        presenter,
                        "read_durable_challenge",
                        return_value=prepared,
                    ),
                    patch.object(
                        presenter,
                        "access_durable_challenge",
                        return_value=prepared,
                    ),
                    patch.object(
                        presenter,
                        "_current_utc_timestamp",
                        side_effect=(ACCESS_AT, DECIDED_AT),
                    ),
                    patch.object(
                        presenter,
                        "apply_presenter_decision",
                        return_value=_decision_result(
                            state=ComputerChallengePresenterDecisionState.APPROVED,
                            expected=prepared,
                            presenter_approved=True,
                            transitioned_at=DECIDED_AT,
                        ),
                    ),
                ):
                    state = approve_supervised_computer_execution_from_local_controlling_terminal(
                        app_home=APP_HOME
                    )

                self.assertIs(
                    state,
                    LocalComputerExecutionPresenterState.APPROVED,
                )

    def test_packet_mac_or_access_snapshot_drift_denies_before_display_or_decision(
        self,
    ) -> None:
        packet_bytes, packet, _, prepared = _fixture()
        changed_packet = packet.to_transport_payload()
        changed_packet["challenge_token"] = ComputerExecutionChallengeToken(
            bytes(reversed(range(32)))
        ).to_transport_value()
        cases = (
            (canonical_json_bytes(changed_packet), prepared, prepared),
            (
                packet_bytes,
                prepared,
                replace(
                    prepared,
                    binding_digest="sha256:" + ("5" * 64),
                ),
            ),
        )

        for presented_packet, immutable, accessed in cases:
            terminal = _FakeTerminal(packet_bytes=presented_packet)
            with (
                self.subTest(packet=presented_packet[:40]),
                patch.object(
                    presenter,
                    "open_local_computer_execution_controlling_terminal",
                    side_effect=_open_fake_terminal(terminal),
                ),
                patch.object(
                    presenter,
                    "read_durable_challenge",
                    return_value=immutable,
                ),
                patch.object(
                    presenter,
                    "access_durable_challenge",
                    return_value=accessed,
                ) as access,
                patch.object(presenter, "apply_presenter_decision") as apply,
                patch.object(
                    presenter,
                    "_current_utc_timestamp",
                    return_value=ACCESS_AT,
                ),
            ):
                state = approve_supervised_computer_execution_from_local_controlling_terminal(
                    app_home=APP_HOME
                )

            self.assertIs(
                state,
                LocalComputerExecutionPresenterState.APPROVAL_DENIED,
            )
            self.assertIsNone(terminal.display_bytes)
            apply.assert_not_called()
            if presented_packet != packet_bytes:
                access.assert_not_called()

    def test_access_expiry_and_nonprepared_state_never_display(self) -> None:
        packet_bytes, _, _, prepared = _fixture()
        expired = expire_computer_supervised_challenge(
            prepared,
            transitioned_at=EXPIRES_AT,
        )
        approved = approve_computer_supervised_challenge(
            prepared,
            transitioned_at=ACCESS_AT,
        )
        cases = (
            (expired, LocalComputerExecutionPresenterState.CHALLENGE_EXPIRED),
            (approved, LocalComputerExecutionPresenterState.APPROVAL_DENIED),
        )
        for accessed, expected_state in cases:
            terminal = _FakeTerminal(packet_bytes=packet_bytes)
            with (
                self.subTest(state=accessed.state),
                patch.object(
                    presenter,
                    "open_local_computer_execution_controlling_terminal",
                    side_effect=_open_fake_terminal(terminal),
                ),
                patch.object(
                    presenter,
                    "read_durable_challenge",
                    return_value=prepared,
                ),
                patch.object(
                    presenter,
                    "access_durable_challenge",
                    return_value=accessed,
                ),
                patch.object(
                    presenter,
                    "_current_utc_timestamp",
                    return_value=ACCESS_AT,
                ),
                patch.object(presenter, "apply_presenter_decision") as apply,
            ):
                state = approve_supervised_computer_execution_from_local_controlling_terminal(
                    app_home=APP_HOME
                )

            self.assertIs(state, expected_state)
            self.assertIsNone(terminal.display_bytes)
            apply.assert_not_called()

    def test_terminal_failures_never_apply_a_presenter_decision(self) -> None:
        packet_bytes, _, _, prepared = _fixture()
        cases = (
            (
                ComputerExecutionControllingTerminalInputError(),
                None,
                LocalComputerExecutionPresenterState.APPROVAL_DENIED,
            ),
            (
                None,
                ComputerExecutionControllingTerminalInputError(),
                LocalComputerExecutionPresenterState.APPROVAL_DENIED,
            ),
            (
                ComputerExecutionControllingTerminalUnavailableError(),
                None,
                LocalComputerExecutionPresenterState.UNAVAILABLE,
            ),
            (
                None,
                ComputerExecutionControllingTerminalUnavailableError(),
                LocalComputerExecutionPresenterState.UNAVAILABLE,
            ),
        )
        for read_error, present_error, expected_state in cases:
            terminal = _FakeTerminal(
                packet_bytes=packet_bytes,
                read_error=read_error,
                present_error=present_error,
            )
            with (
                self.subTest(
                    read_error=type(read_error).__name__,
                    present_error=type(present_error).__name__,
                ),
                patch.object(
                    presenter,
                    "open_local_computer_execution_controlling_terminal",
                    side_effect=_open_fake_terminal(terminal),
                ),
                patch.object(
                    presenter,
                    "read_durable_challenge",
                    return_value=prepared,
                ),
                patch.object(
                    presenter,
                    "access_durable_challenge",
                    return_value=prepared,
                ),
                patch.object(
                    presenter,
                    "_current_utc_timestamp",
                    return_value=ACCESS_AT,
                ),
                patch.object(presenter, "apply_presenter_decision") as apply,
            ):
                state = approve_supervised_computer_execution_from_local_controlling_terminal(
                    app_home=APP_HOME
                )

            self.assertIs(state, expected_state)
            apply.assert_not_called()

    def test_terminal_open_failure_and_invalid_home_stop_before_packet_or_durability(
        self,
    ) -> None:
        with (
            patch.object(
                presenter,
                "open_local_computer_execution_controlling_terminal",
                side_effect=ComputerExecutionControllingTerminalUnavailableError(),
            ) as open_terminal,
            patch.object(presenter, "read_durable_challenge") as durable_read,
        ):
            state = approve_supervised_computer_execution_from_local_controlling_terminal(
                app_home=APP_HOME
            )
        self.assertIs(state, LocalComputerExecutionPresenterState.UNAVAILABLE)
        open_terminal.assert_called_once_with()
        durable_read.assert_not_called()

        with (
            patch.object(
                presenter,
                "open_local_computer_execution_controlling_terminal",
            ) as open_terminal,
            patch.object(presenter, "read_durable_challenge") as durable_read,
        ):
            state = approve_supervised_computer_execution_from_local_controlling_terminal(
                app_home="not-a-path"  # type: ignore[arg-type]
            )
        self.assertIs(state, LocalComputerExecutionPresenterState.UNAVAILABLE)
        open_terminal.assert_not_called()
        durable_read.assert_not_called()

    def test_terminal_cleanup_failure_overrides_an_early_unchanged_denial(self) -> None:
        terminal = _FakeTerminal(
            packet_bytes=b"not-json",
            close_error=ComputerExecutionControllingTerminalUnavailableError(),
        )
        with (
            patch.object(
                presenter,
                "open_local_computer_execution_controlling_terminal",
                side_effect=_open_fake_terminal(terminal),
            ),
            patch.object(presenter, "read_durable_challenge") as read,
        ):
            state = approve_supervised_computer_execution_from_local_controlling_terminal(
                app_home=APP_HOME
            )

        self.assertIs(state, LocalComputerExecutionPresenterState.UNAVAILABLE)
        read.assert_not_called()

    def test_terminal_cleanup_failure_cannot_downgrade_persistence_uncertainty(
        self,
    ) -> None:
        packet_bytes, _, _, prepared = _fixture()
        terminal = _FakeTerminal(
            packet_bytes=packet_bytes,
            close_error=ComputerExecutionControllingTerminalUnavailableError(),
        )
        with (
            patch.object(
                presenter,
                "open_local_computer_execution_controlling_terminal",
                side_effect=_open_fake_terminal(terminal),
            ),
            patch.object(
                presenter,
                "read_durable_challenge",
                return_value=prepared,
            ),
            patch.object(
                presenter,
                "access_durable_challenge",
                side_effect=ComputerExecutionPersistenceOutcomeUnknownError(quarantine_hint=None),
            ),
            patch.object(
                presenter,
                "_current_utc_timestamp",
                return_value=ACCESS_AT,
            ),
            patch.object(presenter, "apply_presenter_decision") as apply,
        ):
            state = approve_supervised_computer_execution_from_local_controlling_terminal(
                app_home=APP_HOME
            )

        self.assertIs(
            state,
            LocalComputerExecutionPresenterState.OUTCOME_UNKNOWN,
        )
        self.assertTrue(terminal.closed)
        apply.assert_not_called()

    def test_persistence_results_have_one_finite_non_sensitive_mapping(self) -> None:
        _, _, _, prepared = _fixture()
        cases = (
            (
                ComputerChallengePresenterDecisionState.APPROVED,
                True,
                DECIDED_AT,
                LocalComputerExecutionPresenterState.APPROVED,
            ),
            (
                ComputerChallengePresenterDecisionState.PRESENTER_DENIED,
                False,
                DECIDED_AT,
                LocalComputerExecutionPresenterState.PRESENTER_DENIED,
            ),
            (
                ComputerChallengePresenterDecisionState.EXPIRED,
                True,
                EXPIRES_AT,
                LocalComputerExecutionPresenterState.CHALLENGE_EXPIRED,
            ),
            (
                ComputerChallengePresenterDecisionState.MISSING,
                True,
                DECIDED_AT,
                LocalComputerExecutionPresenterState.APPROVAL_DENIED,
            ),
            (
                ComputerChallengePresenterDecisionState.NOT_PREPARED,
                True,
                DECIDED_AT,
                LocalComputerExecutionPresenterState.APPROVAL_DENIED,
            ),
            (
                ComputerChallengePresenterDecisionState.CAS_LOST,
                True,
                DECIDED_AT,
                LocalComputerExecutionPresenterState.APPROVAL_DENIED,
            ),
        )
        for persisted, approved, transitioned_at, presented in cases:
            decision = _decision_result(
                state=persisted,
                expected=prepared,
                presenter_approved=approved,
                transitioned_at=transitioned_at,
            )
            with self.subTest(persisted=persisted):
                self.assertIs(
                    presenter._validated_presenter_state_from_persistence(
                        decision=decision,
                        expected=prepared,
                        presenter_approved=approved,
                        transitioned_at=transitioned_at,
                    ),
                    presented,
                )

        self.assertIs(
            presenter._validated_presenter_state_from_persistence(
                decision="approved",
                expected=prepared,
                presenter_approved=True,
                transitioned_at=DECIDED_AT,
            ),
            LocalComputerExecutionPresenterState.UNAVAILABLE,
        )
        rendered = repr(LocalComputerExecutionPresenterState.APPROVED)
        self.assertNotIn(
            ComputerExecutionChallengeToken(TOKEN_BYTES).to_transport_value(), rendered
        )
        self.assertNotIn("/bin/printf", rendered)

    def test_malformed_or_incoherent_persistence_capsules_never_report_a_transition(
        self,
    ) -> None:
        _, _, _, prepared = _fixture()
        valid = _decision_result(
            state=ComputerChallengePresenterDecisionState.APPROVED,
            expected=prepared,
            presenter_approved=True,
            transitioned_at=DECIDED_AT,
        )

        class ResultSubclass(ComputerChallengePresenterDecisionResult):
            pass

        subclass = ResultSubclass(
            state=valid.state,
            receipt=valid.receipt,
        )
        missing_receipt = _decision_result(
            state=ComputerChallengePresenterDecisionState.APPROVED,
            expected=prepared,
            presenter_approved=True,
            transitioned_at=DECIDED_AT,
        )
        object.__setattr__(missing_receipt, "receipt", None)
        corrupted_receipt = _decision_result(
            state=ComputerChallengePresenterDecisionState.APPROVED,
            expected=prepared,
            presenter_approved=True,
            transitioned_at=DECIDED_AT,
        )
        assert corrupted_receipt.receipt is not None
        object.__setattr__(
            corrupted_receipt.receipt.challenge,
            "fingerprint",
            "0" * 16,
        )

        other_prepared = replace(
            prepared,
            authority_scope=f"{prepared.authority_scope}:other",
        )
        other_approved = approve_computer_supervised_challenge(
            other_prepared,
            transitioned_at=DECIDED_AT,
        )
        wrong_expected_receipt = ComputerChallengePresenterDecisionResult(
            state=ComputerChallengePresenterDecisionState.APPROVED,
            receipt=ComputerChallengePresenterDecisionReceipt(
                challenge=other_approved,
            ),
        )
        cases = (
            (object(), True),
            (subclass, True),
            (missing_receipt, True),
            (corrupted_receipt, True),
            (wrong_expected_receipt, True),
            (valid, False),
        )
        for decision, approved in cases:
            with self.subTest(decision_type=type(decision).__name__, approved=approved):
                self.assertIs(
                    presenter._validated_presenter_state_from_persistence(
                        decision=decision,
                        expected=prepared,
                        presenter_approved=approved,
                        transitioned_at=DECIDED_AT,
                    ),
                    LocalComputerExecutionPresenterState.UNAVAILABLE,
                )

    def test_persistence_failure_and_uncertainty_are_not_misreported(self) -> None:
        packet_bytes, _, _, prepared = _fixture()
        cases = (
            (
                "access_durable_challenge",
                ComputerExecutionPersistenceUnavailableError(),
                LocalComputerExecutionPresenterState.UNAVAILABLE,
            ),
            (
                "access_durable_challenge",
                ComputerExecutionPersistenceOutcomeUnknownError(quarantine_hint=None),
                LocalComputerExecutionPresenterState.OUTCOME_UNKNOWN,
            ),
            (
                "apply_presenter_decision",
                ComputerExecutionPersistenceUnavailableError(),
                LocalComputerExecutionPresenterState.UNAVAILABLE,
            ),
            (
                "apply_presenter_decision",
                ComputerExecutionPersistenceOutcomeUnknownError(quarantine_hint=None),
                LocalComputerExecutionPresenterState.OUTCOME_UNKNOWN,
            ),
        )
        for target, error, expected_state in cases:
            terminal = _FakeTerminal(packet_bytes=packet_bytes)
            patches = {
                "open_local_computer_execution_controlling_terminal": (
                    _open_fake_terminal(terminal)
                ),
                "read_durable_challenge": lambda **kwargs: prepared,
                "access_durable_challenge": lambda **kwargs: prepared,
                "apply_presenter_decision": lambda **kwargs: _decision_result(
                    state=ComputerChallengePresenterDecisionState.APPROVED,
                    expected=kwargs["expected"],
                    presenter_approved=kwargs["presenter_approved"],
                    transitioned_at=kwargs["transitioned_at"],
                ),
                "_current_utc_timestamp": lambda: ACCESS_AT,
            }
            patches[target] = Mock(side_effect=error)
            with self.subTest(target=target):
                with (
                    patch.object(
                        presenter,
                        "open_local_computer_execution_controlling_terminal",
                        side_effect=patches["open_local_computer_execution_controlling_terminal"],
                    ),
                    patch.object(
                        presenter,
                        "read_durable_challenge",
                        side_effect=patches["read_durable_challenge"],
                    ),
                    patch.object(
                        presenter,
                        "access_durable_challenge",
                        side_effect=patches["access_durable_challenge"],
                    ),
                    patch.object(
                        presenter,
                        "apply_presenter_decision",
                        side_effect=patches["apply_presenter_decision"],
                    ),
                    patch.object(
                        presenter,
                        "_current_utc_timestamp",
                        side_effect=patches["_current_utc_timestamp"],
                    ),
                ):
                    state = approve_supervised_computer_execution_from_local_controlling_terminal(
                        app_home=APP_HOME
                    )
                self.assertIs(state, expected_state)


class ComputerExecutionPresenterPersistenceIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.app_home = ensure_home(Path(self._tmpdir.name) / ".branespace")
        initialize_database(self.app_home)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _assert_durable_transition(
        self,
        *,
        approved: bool,
        expected_result: LocalComputerExecutionPresenterState,
        expected_challenge_state: str,
        expected_invalidation: ComputerSupervisedChallengeInvalidationCode | None,
        prepared_in_memory: bool = False,
    ) -> None:
        packet_bytes, packet, _, prepared = _fixture()
        persisted = prepare_durable_challenge(
            app_home=self.app_home,
            challenge=prepared,
            now=ISSUED_AT,
        )
        self.assertIsNotNone(persisted.receipt)
        terminal = _FakeTerminal(
            packet_bytes=packet_bytes,
            presenter_approved=approved,
        )
        with (
            patch.object(
                presenter,
                "open_local_computer_execution_controlling_terminal",
                side_effect=_open_fake_terminal(terminal),
            ),
            patch.object(
                presenter,
                "_current_utc_timestamp",
                side_effect=(ACCESS_AT, DECIDED_AT),
            ),
        ):
            if prepared_in_memory:
                result = (
                    approve_prepared_supervised_computer_execution_from_local_controlling_terminal(
                        app_home=self.app_home,
                        packet_payload=packet.to_transport_payload(),
                    )
                )
            else:
                result = approve_supervised_computer_execution_from_local_controlling_terminal(
                    app_home=self.app_home
                )

        self.assertIs(result, expected_result)
        durable = read_durable_challenge(
            app_home=self.app_home,
            challenge_id=CHALLENGE_ID,
        )
        self.assertIsNotNone(durable)
        assert durable is not None
        self.assertEqual(durable.state.value, expected_challenge_state)
        self.assertIs(durable.invalidation_code, expected_invalidation)
        self.assertTrue(terminal.closed)

    def test_correct_complete_phrase_durably_approves(self) -> None:
        self._assert_durable_transition(
            approved=True,
            expected_result=LocalComputerExecutionPresenterState.APPROVED,
            expected_challenge_state="approved",
            expected_invalidation=None,
        )

    def test_wrong_complete_phrase_durably_denies(self) -> None:
        self._assert_durable_transition(
            approved=False,
            expected_result=LocalComputerExecutionPresenterState.PRESENTER_DENIED,
            expected_challenge_state="invalidated",
            expected_invalidation=(ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED),
        )

    def test_in_memory_prepared_packet_uses_identical_durable_decision(self) -> None:
        self._assert_durable_transition(
            approved=False,
            expected_result=LocalComputerExecutionPresenterState.PRESENTER_DENIED,
            expected_challenge_state="invalidated",
            expected_invalidation=(ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED),
            prepared_in_memory=True,
        )

    def test_challenge_expiring_during_human_review_cannot_be_approved(self) -> None:
        packet_bytes, _, _, prepared = _fixture()
        prepare_durable_challenge(
            app_home=self.app_home,
            challenge=prepared,
            now=ISSUED_AT,
        )
        terminal = _FakeTerminal(
            packet_bytes=packet_bytes,
            presenter_approved=True,
        )
        with (
            patch.object(
                presenter,
                "open_local_computer_execution_controlling_terminal",
                side_effect=_open_fake_terminal(terminal),
            ),
            patch.object(
                presenter,
                "_current_utc_timestamp",
                side_effect=(ACCESS_AT, EXPIRES_AT),
            ),
        ):
            result = approve_supervised_computer_execution_from_local_controlling_terminal(
                app_home=self.app_home
            )

        self.assertIs(
            result,
            LocalComputerExecutionPresenterState.CHALLENGE_EXPIRED,
        )
        durable = read_durable_challenge(
            app_home=self.app_home,
            challenge_id=CHALLENGE_ID,
        )
        self.assertIsNotNone(durable)
        assert durable is not None
        self.assertEqual(durable.state.value, "expired")
        self.assertIs(
            durable.invalidation_code,
            ComputerSupervisedChallengeInvalidationCode.EXPIRED,
        )

    def test_mac_bad_packet_leaves_real_prepared_row_unchanged(self) -> None:
        packet_bytes, packet, _, prepared = _fixture()
        prepare_durable_challenge(
            app_home=self.app_home,
            challenge=prepared,
            now=ISSUED_AT,
        )
        payload = packet.to_transport_payload()
        payload["challenge_token"] = ComputerExecutionChallengeToken(
            bytes(reversed(range(32)))
        ).to_transport_value()
        terminal = _FakeTerminal(packet_bytes=canonical_json_bytes(payload))

        with patch.object(
            presenter,
            "open_local_computer_execution_controlling_terminal",
            side_effect=_open_fake_terminal(terminal),
        ):
            result = approve_supervised_computer_execution_from_local_controlling_terminal(
                app_home=self.app_home
            )

        self.assertIs(
            result,
            LocalComputerExecutionPresenterState.APPROVAL_DENIED,
        )
        self.assertEqual(
            read_durable_challenge(
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            prepared,
        )
        self.assertIsNone(terminal.display_bytes)


if __name__ == "__main__":
    unittest.main()
