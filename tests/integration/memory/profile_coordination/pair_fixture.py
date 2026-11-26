"""A sequential runtime with bound Memory and no model or Memory calls."""

import tempfile
from contextlib import contextmanager
from pathlib import Path

from tests.support.agents.sequential.runtime import sequential_runtime_fixture


@contextmanager
def bound_memory_fixture(case):
    source = (
        "def handle(request, context):\n"
        "    return {'schema_version': 1, 'output': "
        "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
    )
    with (
        tempfile.TemporaryDirectory(prefix="branespace-memory-seal-") as temporary,
        sequential_runtime_fixture(
            Path(temporary), handler_source=source, memory_mode="bound"
        ) as fixture,
    ):
        assert fixture.memory_owners is not None
        yield fixture
        case.assertFalse(fixture.model_call_log.exists())
        case.assertTrue(all(not path.exists() for path in fixture.memory_call_logs))
