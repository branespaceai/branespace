"""Stage real fixture providers with exact request measurement and compaction."""

import json
import shutil
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from tests.integration.agents.function_tools.execution.test_model_moves import (
    AGENT_PLUGIN,
    PRIVATE_TOOL_RESULT,
)
from tests.integration.agents.function_tools.profiles import test_tool_options as options
from tests.integration.models.context.test_basic_runtime import COMPACTOR, write_fixture
from tests.support.plugins.lifecycle import install_enable_activate_plugin


def with_context_install(install, *, expand_tool_result=True, context_limit=4000):
    def staged(root, home, plugin_id, manifest, source, **kwargs):
        if plugin_id == options.PROVIDER_PLUGIN and expand_tool_result:
            source = source.replace(repr(PRIVATE_TOOL_RESULT), repr("T" * 2500))
        if plugin_id == options.MODEL_PLUGIN:
            source = source.replace(
                "handler=handle)", "handler=handle, model_request_preparer=prepare)"
            )
            source = source.replace(
                "def handle(request, context):",
                "def handle(request, context):\n"
                "    if context.model_request_prepared:\n"
                "        native = context.consume_prepared_model_request(request.payload)\n"
                "        if native.get('fixture_effort') != context.model_reasoning_effort:\n"
                "            raise ValueError('Reasoning preference changed after measurement')\n"
                f"    if request.caller_plugin_id == {COMPACTOR!r}:\n"
                "        return {'schema_version': 1, 'stop_reason': 'complete', "
                "'output': [{'type': 'text', 'text': 'Facts.'}]}\n",
            )
            source = source.replace(
                "    return value\n",
                "    if type(value) is list:\n"
                "        return value[len(destination.with_suffix('.calls').read_text().splitlines()) - 1]\n"
                "    return value\n",
            )
            source = source.replace(
                "    value = json.loads(destination.read_text())",
                "    if context.model_reasoning_effort is not None:\n"
                "        with destination.with_suffix('.effort').open('a') as observations:\n"
                "            print(context.model_reasoning_effort, file=observations)\n"
                "    value = json.loads(destination.read_text())",
            )
            source += """
from branespace.plugin_api.model_context import ModelContextFacts, native_request_bytes, prepared_native_model_request

def prepare(request, context):
    native = dict(request.payload)
    if context.model_reasoning_effort is not None:
        native["fixture_effort"] = context.model_reasoning_effort
    return prepared_native_model_request(
        core_request=request.payload, native_request=native,
        facts=ModelContextFacts('fixture', 4000), input_tokens=len(native_request_bytes(native)),
        kind='measured', method='fixture-native-request',
    )
""".replace("ModelContextFacts('fixture', 4000)", f"ModelContextFacts('fixture', {context_limit})")
        if plugin_id == AGENT_PLUGIN:
            # The same registered compactor as Basic, with a larger fixture model.
            with tempfile.TemporaryDirectory() as temporary:
                fixtures = Path(temporary) / "plugins"
                write_fixture(fixtures, home / "unused-basic-log")
                for name in ("context_fixture", "core.context_assembly"):
                    shutil.copytree(fixtures / name, root / name)
            compact = root / "context_fixture/context_fixture_runtime.py"
            compact.write_text(compact.read_text().replace("1000, 10", f"{context_limit}, 10"))
            install_enable_activate_plugin(home, COMPACTOR, root)
            manifest = json.loads(json.dumps(manifest))
            manifest["capabilities"]["requires"].append("context.compact")
        return install(root, home, plugin_id, manifest, source, **kwargs)

    return staged


def with_context_profile(harness):
    def staged(owner, *args, **kwargs):
        source = harness(owner, *args, **kwargs)
        source.document = replace(
            source.document,
            compaction_provider_id=COMPACTOR + ".default",
            compaction_provider_plugin_id=COMPACTOR,
        )
        from tests.integration.agents.function_tool_preparation.profiles.test_preparation import (
            FunctionToolProfilePreparationTests,
        )

        FunctionToolProfilePreparationTests.replace_profile(
            owner,
            source,
            compaction_provider_id=COMPACTOR + ".default",
            compaction_provider_plugin_id=COMPACTOR,
        )
        return source

    return staged


def setup_context_worker(owner, setup, *, expand_tool_result=True, context_limit=4000):
    """Compose the public worker's canonical history and actual Context providers."""
    from tests.integration.agents.function_tool_approval.worker import test_remote_worker
    from tests.integration.agents.function_tool_preparation.profiles.test_preparation import (
        FunctionToolProfilePreparationTests,
    )
    from tests.integration.agents.function_tools.execution import test_model_moves

    case = FunctionToolProfilePreparationTests
    with (
        patch.object(test_model_moves, "WORKER_SOURCE", test_remote_worker.WORKER_SOURCE),
        patch.object(
            options,
            "_install",
            with_context_install(
                options._install, expand_tool_result=expand_tool_result, context_limit=context_limit
            ),
        ),
        patch.object(case, "harness", with_context_profile(case.harness)),
    ):
        return setup(owner)
