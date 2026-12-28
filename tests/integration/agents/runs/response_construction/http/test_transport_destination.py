from __future__ import annotations

import unittest
from threading import Thread
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.http.construction.handoff import (
    SequentialHttpResponseConstructionHandoffUnavailable,
)
from branespace.app.services.agents.runs.sequential.http.construction.transport_destination import (
    _acknowledge_sequential_http_response_construction_handoff,
    _claim_sequential_http_response_construction_handoff,
    _claim_sequential_http_response_construction_lane_producer,
    _open_sequential_http_response_construction_response_destination,
    _publish_sequential_http_response_construction_metadata_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from tests.integration.agents.runs.response_construction.http.test_handoff import (
    _duplicate_in_progress,
)
from tests.integration.agents.runs.response_construction.http.test_release_custody import (
    _construction_input,
    _v2_packet,
)
from tests.integration.agents.runs.response_construction.http.traceback_checks import (
    assert_clean_failure,
)

_CANARY = "PRIVATE_AUTHORITY_PATH_CANARY"


def _publish_duplicate(producer, command_input):
    _publish_sequential_http_response_construction_metadata_result(
        producer=producer,
        command_input=command_input,
        result=_duplicate_in_progress(command_input),
    )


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
                _publish_duplicate(producer, command_input)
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
        _acknowledge_sequential_http_response_construction_handoff(destination, handoff=handoff)
        _acknowledge_sequential_http_response_construction_handoff(destination, handoff=handoff)
        transport = handoff.take()
        self.assertEqual(transport.status_code, 202)
        self.assertEqual(transport.cache_control, "no-store")
        with self.assertRaises(SequentialHttpResponseConstructionHandoffUnavailable):
            handoff.take()

    def test_acknowledgement_recovers_after_authorization_return_loss(self) -> None:
        command_input = _construction_input(_v2_packet(challenge_ordinal=221))
        destination = _open_sequential_http_response_construction_response_destination(
            command_input=command_input
        )
        producer = _claim_sequential_http_response_construction_lane_producer(destination)
        _publish_duplicate(producer, command_input)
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
                    destination, handoff=handoff
                )
            _acknowledge_sequential_http_response_construction_handoff(destination, handoff=handoff)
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
        with assert_clean_failure(
            self,
            RuntimeError,
            _publish_sequential_http_response_construction_metadata_result,
            _CANARY,
        ):
            _publish_sequential_http_response_construction_metadata_result(
                producer=producer,
                command_input=command_input,
                result=_duplicate_in_progress(wrong),
            )


if __name__ == "__main__":
    unittest.main()
