"""Local clock and lease controls for the three closed preparation reads."""

import time
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.governance.connections.catalog import saved_observations


@contextmanager
def expire_during_cleanup(case, module, name, *, backwards=False):
    """The original tool remains live; only the new observation expires."""
    tool = case.profile.remote_tools[0]
    observed = tool._binding_observation()
    before_wall = (observed.expires_at_epoch_ms - 2_000) * 1_000_000
    original_wall, before_mono = time.time_ns(), time.monotonic_ns()
    clock = [before_wall, before_mono]
    closed = []
    original = getattr(module, name)

    @contextmanager
    def delayed(*args, **kwargs):
        with original(*args, **kwargs) as value:
            yield value
        closed.append(True)
        clock[:] = (
            (observed.observed_at_epoch_ms - 1) * 1_000_000 if backwards else original_wall,
            before_mono + (1_000_000 if backwards else 2_001_000_000),
        )

    with (
        patch.object(module, name, delayed),
        patch.object(
            saved_observations,
            "time",
            SimpleNamespace(
                time_ns=lambda: clock[0],
                monotonic_ns=lambda: clock[1],
            ),
        ),
    ):
        yield closed
    tool._require_lifetime_current()
    tool._require_route_current()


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
