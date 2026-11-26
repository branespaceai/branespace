"""Provider dispatch may drop images only after a definitive modality refusal."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.plugin_api.model_context import (
    image_free_messages,
    measure_image_input,
    send_on_model_connection,
    send_with_image_fallback,
)


class ImageUnsupported(Exception):
    pass


class ImageFallbackTests(unittest.TestCase):
    def setUp(self):
        self.full = {"model": "fixture", "prompt": "Build a table", "images": ["fixture"]}
        self.text = {"model": "fixture", "prompt": "Build a table"}
        self.core = {"input": "table request"}
        self.context = SimpleNamespace(
            model_request_prepared=True,
            consume_prepared_image_fallback=Mock(return_value=self.text),
        )
        self.send = Mock(side_effect=[ImageUnsupported(), "table"])
        self.measure = Mock(return_value=11)
        self.revalidate = Mock()

    def dispatch(self):
        return send_with_image_fallback(
            self.context,
            self.core,
            self.full,
            alternative=self.text,
            image_supported=None,
            rejection=ImageUnsupported,
            send=self.send,
            measure=self.measure,
            revalidate=self.revalidate,
            timeout=30,
            model_revision="revision",
        )

    def test_explicit_refusal_uses_the_measured_alternative_on_the_remaining_deadline(self):
        with patch("time.monotonic", side_effect=[100, 103, 107, 110]):
            self.assertEqual(self.dispatch(), "table")
        self.revalidate.assert_called_once_with(27)
        self.measure.assert_called_once_with(self.text, 23)
        self.context.consume_prepared_image_fallback.assert_called_once_with(
            self.core,
            self.text,
            11,
            model_revision="revision",
        )
        self.assertEqual(
            [args.args for args in self.send.call_args_list], [(self.full, 30), (self.text, 20)]
        )

    def test_uncertain_rejection_or_deadline_expiry_sends_no_second_request(self):
        for error in (TimeoutError(), PermissionError(), ValueError()):
            with self.subTest(error=type(error)), self.assertRaises(type(error)):
                self.send.reset_mock(side_effect=True)
                self.send.side_effect = error
                self.dispatch()
            self.send.assert_called_once()
            self.revalidate.assert_not_called()
        self.send.reset_mock(side_effect=True)
        self.send.side_effect = ImageUnsupported()
        with patch("time.monotonic", side_effect=[100, 131]), self.assertRaises(TimeoutError):
            self.dispatch()
        self.send.assert_called_once()
        self.context.consume_prepared_image_fallback.assert_not_called()

    def test_a_changed_model_blocks_a_second_request_and_a_second_refusal_stops(self):
        self.revalidate.side_effect = ValueError("model changed")
        with self.assertRaises(ValueError):
            self.dispatch()
        self.send.assert_called_once()
        self.measure.assert_not_called()
        self.revalidate.side_effect = None
        self.send.reset_mock(side_effect=True)
        self.send.side_effect = ImageUnsupported()
        with self.assertRaises(ImageUnsupported):
            self.dispatch()
        self.assertEqual(self.send.call_count, 2)


class ImageInputPolicyTests(unittest.TestCase):
    def test_reduces_only_user_images_and_preserves_other_input_and_options(self):
        document = {"type": "document", "data": "fixture"}
        image = {"type": "image", "data": "fixture"}
        text = {"type": "text", "text": "Make a table"}
        system = {"role": "system", "content": [text]}
        user = {"role": "user", "content": [image, document, text, image]}
        native = {"model": "selected", "messages": [system, user], "tools": [{"name": "search"}]}

        def reduced():
            return image_free_messages(native, is_image=lambda part: part["type"] == "image")

        alternative = reduced()
        self.assertEqual(alternative["tools"], native["tools"])
        self.assertEqual(alternative["model"], "selected")
        self.assertEqual(alternative["messages"][0], system)
        self.assertEqual(alternative["messages"][1]["content"][:-1], [document, text])
        self.assertEqual(alternative["messages"][1]["content"][-1]["type"], "text")
        self.assertEqual(len(user["content"]), 4)
        for content in ([image], [image, {"type": "text", "text": "  "}], [document], [text]):
            with self.subTest(content=content):
                user["content"] = content
                self.assertIsNone(reduced())

    def test_count_rejection_is_definitive_and_shares_a_deadline(self):
        for evidence, outcomes, bodies, expected in (
            (False, [9], ["text"], ("text", None, 9)),
            (True, [22], ["full"], ("full", "text", 22)),
            (None, [ImageUnsupported(), 9], ["full", "text"], ("text", None, 9)),
        ):
            count = Mock(side_effect=outcomes)
            with (
                self.subTest(evidence=evidence),
                patch(
                    "branespace.plugin_api.model_context.image_input.monotonic",
                    side_effect=[100, 107],
                ),
            ):
                self.assertEqual(
                    measure_image_input(
                        "full",
                        "text",
                        measure=count,
                        rejection=ImageUnsupported,
                        timeout=10,
                        image_supported=evidence,
                    ),
                    expected,
                )
            self.assertEqual([c.args[0] for c in count.call_args_list], bodies)
            self.assertEqual(count.call_args.args[1], 3 if len(bodies) == 2 else 10)
        count = Mock(side_effect=ValueError())
        with self.assertRaises(ValueError):
            measure_image_input(
                "full", "text", measure=count, rejection=ImageUnsupported, timeout=10
            )
        count.assert_called_once()

    def test_second_send_requires_same_connection_and_revision_and_uses_fresh_grant(self):
        old = SimpleNamespace(connection_id="a", settings={"deployment": "first"})
        fresh = SimpleNamespace(connection_id="a", settings=old.settings.copy())
        context = SimpleNamespace(
            require_default_connection=Mock(return_value=fresh),
            model_request_prepared=True,
            consume_prepared_image_fallback=Mock(return_value="text"),
        )
        send = Mock()
        measure = Mock(return_value=3)
        verify = Mock(return_value="revision")

        def dispatch():
            send.reset_mock()
            send.side_effect = [ImageUnsupported(), "ok"]
            return send_on_model_connection(
                context,
                "core",
                "full",
                connection_type="account",
                connection=old,
                alternative="text",
                rejection=ImageUnsupported,
                send=send,
                measure=measure,
                verify_target=verify,
                model_revision="revision",
                timeout=10,
            )

        self.assertEqual(dispatch(), "ok")
        self.assertIs(send.call_args.args[0], fresh)
        self.assertIs(measure.call_args.args[0], fresh)
        context.consume_prepared_image_fallback.assert_called_once_with(
            "core", "text", 3, model_revision="revision"
        )
        verify.return_value = "different"
        with self.assertRaises(ValueError):
            dispatch()
        self.assertEqual(send.call_count, 1)
        fresh.settings = {"deployment": "changed"}
        with self.assertRaises(PermissionError):
            dispatch()
        self.assertEqual(send.call_count, 1)
