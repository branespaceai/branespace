"""Lend a disposable fixture's credential reference to a spawned test child."""

import os
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from uuid import uuid4


def _fixture_secret(name):
    return os.environ[name]


@contextmanager
def process_destination(destination):
    """Serialize no callback closure or password; the child inherits one reference."""
    name = "BRANESPACE_TEST_CHILD_PASSWORD_" + uuid4().hex.upper()
    os.environ[name] = destination.password()
    try:
        yield replace(destination, password=partial(_fixture_secret, name))
    finally:
        del os.environ[name]
