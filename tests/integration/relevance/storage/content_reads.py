"""Shared checks for the focus and maintenance consumers of structured message content."""

from contextlib import contextmanager
from unittest.mock import patch

from branespace.data_layer.sqlite.substrate.content.store import SQLiteStructuredContentStore
from branespace.kernel.domain.substrate.objects import (
    ObjectStoreIntegrityError,
    StructuredContentReadResult,
    StructuredContentReadState,
)


def compare_content_reads(case, consume):
    """The same 33 messages use one set, two legacy batches and a tail, or scalar reads."""
    store = SQLiteStructuredContentStore
    with patch.object(store, "read_set", autospec=True, side_effect=store.read_set) as sets:
        result = consume()
    sets.assert_called_once()
    case.assertEqual(len(sets.call_args.args[1]), 33)
    case.assertEqual(sets.call_args.kwargs, {"max_bytes": 65_536})
    # Substituting read_batch alone makes the native read_set decline the entire set.
    with (
        patch.object(store, "read_set", None),
        patch.object(store, "read_batch", autospec=True, side_effect=store.read_batch) as batches,
    ):
        case.assertEqual(consume(), result)
    case.assertEqual(
        [(len(call.args[1]), call.kwargs["max_bytes"]) for call in batches.call_args_list],
        [(16, 65_536), (16, 65_536)],
    )
    with patch.object(store, "read_batch", None):
        case.assertEqual(consume(), result)
    return result


def check_lookahead(case, consume, clean, ids, limit):
    """Only the first unread item is needed to decide whether there is another page."""
    store = SQLiteStructuredContentStore
    read_set, read_batch, scalar = store.read_set, store.read_batch, store.read
    for position in (limit + 1, limit):
        selected = ids[position]

        def invalidate(result, selected=selected):
            if result.request.brane_id == selected:
                return StructuredContentReadResult(
                    result.request, StructuredContentReadState.INVALID
                )
            return result

        def fail_set(owner, requests, *, max_bytes):
            return tuple(map(invalidate, read_set(owner, requests, max_bytes=max_bytes)))

        def fail_batch(owner, requests, *, max_bytes):
            for result in read_batch(owner, requests, max_bytes=max_bytes):
                yield invalidate(result)

        def fail_scalar(owner, *, brane_id, selected=selected, **values):
            if brane_id == selected:
                raise ObjectStoreIntegrityError("Synthetic canonical payload mismatch")
            return scalar(owner, brane_id=brane_id, **values)

        for path, sets, batches, single in (
            ("set", fail_set, read_batch, scalar),
            ("batch", None, fail_batch, scalar),
            ("scalar", None, None, fail_scalar),
        ):
            with (
                case.subTest(position=position, path=path),
                patch.object(store, "read_set", sets),
                patch.object(store, "read_batch", batches),
                patch.object(store, "read", single),
            ):
                if position == limit:
                    with case.assertRaises(ObjectStoreIntegrityError):
                        consume()
                else:
                    case.assertEqual(consume(), clean)


@contextmanager
def no_content_reads(store):
    failure = AssertionError("Unexpected content probe")
    with (
        patch.object(store, "read_set", side_effect=failure) as sets,
        patch.object(store, "read_batch", side_effect=failure) as batches,
        patch.object(store, "read", side_effect=failure) as scalar,
    ):
        yield
    for reader in sets, batches, scalar:
        reader.assert_not_called()
