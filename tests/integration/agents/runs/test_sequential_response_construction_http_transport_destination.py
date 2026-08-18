from __future__ import annotations

import os
import unittest
from threading import Thread
from unittest.mock import patch

from branespace.app.services.agent_runs.sequential.http_response_construction_handoff import (
    SequentialHttpResponseConstructionHandoffUnavailable,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_transport_destination import (
    _acknowledge_sequential_http_response_construction_handoff,
    _claim_sequential_http_response_construction_handoff,
    _claim_sequential_http_response_construction_lane_producer,
    _open_sequential_http_response_construction_response_destination,
    _publish_sequential_http_response_construction_metadata_result,
)
from branespace.kernel.domain.agents.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from tests.integration.agents.runs.test_sequential_response_construction_http_challenge_release_custody import (
    _construction_input,
    _v2_packet,
)
from tests.integration.agents.runs.test_sequential_response_construction_http_handoff import (
    _duplicate_in_progress,
)

_CANARY = "PRIVATE_AUTHORITY_PATH_CANARY"


class SequentialResponseConstructionHttpTransportDestinationTests(unittest.TestCase):
    def test_lane_publication_is_claimed_and_taken_once_on_request_thread(self) -> None:
        command_input = _construction_input(_v2_packet(challenge_ordinal=201))
        destination = _open_sequential_http_response_construction_response_destination(
            command_input=command_input
        )
        producer = _claim_sequential_http_response_construction_lane_producer(destination)
        errors: list[BaseException] = []

        def publish() -> None:
            try:
                _publish_sequential_http_response_construction_metadata_result(
                    producer=producer,
                    command_input=command_input,
                    result=_duplicate_in_progress(command_input),
                )
            except BaseException as error:
                errors.append(error)

        lane = Thread(target=publish)
        lane.start()
        lane.join()
        self.assertEqual(errors, [])
        handoff = _claim_sequential_http_response_construction_handoff(destination)
        self.assertIs(
            _claim_sequential_http_response_construction_handoff(destination),
            handoff,
        )
        with self.assertRaises(SequentialHttpResponseConstructionHandoffUnavailable):
            handoff.take()
        _acknowledge_sequential_http_response_construction_handoff(
            destination,
            handoff=handoff,
        )
        _acknowledge_sequential_http_response_construction_handoff(
            destination,
            handoff=handoff,
        )
        transport = handoff.take()
        self.assertEqual(transport.status_code, 202)
        self.assertEqual(transport.cache_control, "no-store")
        with self.assertRaises(SequentialHttpResponseConstructionHandoffUnavailable):
            handoff.take()

    def test_foreign_destination_and_wrong_input_cannot_claim_publication(self) -> None:
        command_input = _construction_input(_v2_packet(challenge_ordinal=211))
        wrong_input = _construction_input(_v2_packet(challenge_ordinal=212))
        left = _open_sequential_http_response_construction_response_destination(
            command_input=command_input
        )
        right = _open_sequential_http_response_construction_response_destination(
            command_input=command_input
        )
        left_producer = _claim_sequential_http_response_construction_lane_producer(left)
        right_producer = _claim_sequential_http_response_construction_lane_producer(right)
        self.assertTrue(left_producer._admits_command_input(command_input))
        self.assertFalse(left_producer._admits_command_input(wrong_input))

        for _destination, producer in ((left, left_producer), (right, right_producer)):
            _publish_sequential_http_response_construction_metadata_result(
                producer=producer,
                command_input=command_input,
                result=_duplicate_in_progress(command_input),
            )
        left_handoff = _claim_sequential_http_response_construction_handoff(left)
        right_handoff = _claim_sequential_http_response_construction_handoff(right)
        with self.assertRaises(RuntimeError):
            _acknowledge_sequential_http_response_construction_handoff(
                right,
                handoff=left_handoff,
            )
        _acknowledge_sequential_http_response_construction_handoff(
            right,
            handoff=right_handoff,
        )
        _acknowledge_sequential_http_response_construction_handoff(
            left,
            handoff=left_handoff,
        )
        self.assertEqual(right_handoff.take().status_code, 202)
        self.assertEqual(left_handoff.take().status_code, 202)

    def test_acknowledgement_recovers_after_authorization_return_loss(self) -> None:
        command_input = _construction_input(_v2_packet(challenge_ordinal=221))
        destination = _open_sequential_http_response_construction_response_destination(
            command_input=command_input
        )
        producer = _claim_sequential_http_response_construction_lane_producer(destination)
        _publish_sequential_http_response_construction_metadata_result(
            producer=producer,
            command_input=command_input,
            result=_duplicate_in_progress(command_input),
        )
        handoff = _claim_sequential_http_response_construction_handoff(destination)
        original = type(handoff)._authorize_destination_take
        interrupted = False

        def authorize_then_interrupt(value, *, publication_seal):
            nonlocal interrupted
            original(value, publication_seal=publication_seal)
            if not interrupted:
                interrupted = True
                raise RuntimeError("simulated return loss")

        with patch.object(
            type(handoff),
            "_authorize_destination_take",
            authorize_then_interrupt,
        ):
            with self.assertRaises(RuntimeError):
                _acknowledge_sequential_http_response_construction_handoff(
                    destination,
                    handoff=handoff,
                )
            _acknowledge_sequential_http_response_construction_handoff(
                destination,
                handoff=handoff,
            )
        self.assertEqual(handoff.take().status_code, 202)

    @unittest.skipUnless(hasattr(os, "fork"), "requires POSIX fork")
    def test_fork_child_cannot_take_parent_handoff(self) -> None:
        command_input = _construction_input(_v2_packet(challenge_ordinal=231))
        destination = _open_sequential_http_response_construction_response_destination(
            command_input=command_input
        )
        producer = _claim_sequential_http_response_construction_lane_producer(destination)
        _publish_sequential_http_response_construction_metadata_result(
            producer=producer,
            command_input=command_input,
            result=_duplicate_in_progress(command_input),
        )
        handoff = _claim_sequential_http_response_construction_handoff(destination)
        _acknowledge_sequential_http_response_construction_handoff(
            destination,
            handoff=handoff,
        )
        child = os.fork()
        if child == 0:
            try:
                handoff.take()
            except SequentialHttpResponseConstructionHandoffUnavailable:
                os._exit(0)
            except BaseException:
                os._exit(2)
            os._exit(1)
        _, status = os.waitpid(child, 0)
        self.assertTrue(os.WIFEXITED(status))
        self.assertEqual(os.WEXITSTATUS(status), 0)
        self.assertEqual(handoff.take().status_code, 202)

    def test_publication_error_drops_authority_graph_from_traceback(self) -> None:
        raw = _construction_input(_v2_packet(challenge_ordinal=241)).to_payload()
        raw["authority_scope"] = f"app_home:/tmp/{_CANARY}"
        command_input = SequentialHttpConstructionStartIdempotencyInput(raw)
        destination = _open_sequential_http_response_construction_response_destination(
            command_input=command_input
        )
        producer = _claim_sequential_http_response_construction_lane_producer(destination)
        wrong = _construction_input(_v2_packet(challenge_ordinal=242))
        try:
            _publish_sequential_http_response_construction_metadata_result(
                producer=producer,
                command_input=command_input,
                result=_duplicate_in_progress(wrong),
            )
        except RuntimeError as error:
            self.assertIsNone(error.__cause__)
            self.assertIsNone(error.__context__)
            traceback = error.__traceback__
            while traceback is not None:
                if traceback.tb_frame.f_globals.get("__name__", "").endswith(
                    "http_response_construction_transport_destination"
                ):
                    self.assertNotIn(_CANARY, repr(traceback.tb_frame.f_locals))
                traceback = traceback.tb_next
        else:
            self.fail("mismatched metadata unexpectedly published")


if __name__ == "__main__":
    unittest.main()
