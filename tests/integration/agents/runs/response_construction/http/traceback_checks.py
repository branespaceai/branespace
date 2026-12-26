"""Inspect live exception frames before unittest clears them."""

from contextlib import contextmanager
from traceback import walk_tb


@contextmanager
def assert_clean_failure(case, expected, owner, *canaries, excluded=(), message=None):
    try:
        yield
    except expected as error:
        if message is not None:
            case.assertEqual(str(error), message)
        case.assertIsNone(error.__cause__)
        case.assertIsNone(error.__context__)
        modules = set()
        for frame, _ in walk_tb(error.__traceback__):
            module = frame.f_globals.get("__name__", "")
            if module.startswith("branespace."):
                modules.add(module)
                local_values = frame.f_locals
                for canary in canaries:
                    case.assertNotIn(canary, repr(local_values))
                for value in excluded:
                    case.assertNotIn(value, tuple(local_values.values()))
        case.assertIn(owner.__module__, modules)
    else:
        case.fail(f"Expected {expected.__name__} from {owner.__module__}")
