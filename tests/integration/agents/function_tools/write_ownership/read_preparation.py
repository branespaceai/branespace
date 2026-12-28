"""Local clock and lease controls for the three closed preparation reads."""

from contextlib import contextmanager
from unittest.mock import patch


@contextmanager
def active_read(module, name):
    original, active = getattr(module, name), []

    @contextmanager
    def read(*args, **kwargs):
        with original(*args, **kwargs) as value:
            active.append(True)
            try:
                yield value
            finally:
                active.pop()

    with patch.object(module, name, read):
        yield active


@contextmanager
def generation_refusal(profile, module, name, *, restores=False):
    """Exercise the public index callback without calling it during eligibility."""
    index = profile._configuration.lease._owner
    original, reached = index._is_current, []
    with active_read(module, name) as active:

        def refuse():
            reached.append(bool(active))
            if restores:
                index._is_current = original
            return False

        with patch.object(index, "_is_current", refuse):
            yield reached
