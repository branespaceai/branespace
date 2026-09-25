"""Disposable browser rehearsal with actual plugins and a loopback Ollama fixture.

Run this module with a separate Vite process whose BRANESPACE_API_TARGET points
at the chosen Core port. Open /rehearsal-launch once to use the normal Shell
handoff. No model, registry, user home, or existing server is contacted.
"""

from __future__ import annotations

import argparse
import json
import tempfile
import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

import uvicorn
from starlette.responses import RedirectResponse

from branespace.app.runtime.web_shell.development_binding import prepare_development_shell_binding
from branespace.app.server.application.main import create_server_app
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import initialize_database
from tests.integration.onboarding.test_first_run_runtime_expansion import (
    CORE_PLUGIN_SOURCE_ROOT,
    EXTERNAL_PLUGIN_SOURCE_ROOT,
    MODEL_DIGEST,
    MODEL_ID,
    stage_first_run_bundle_catalogs,
    stage_manifest_plugin,
)


class LocalModelFixture(BaseHTTPRequestHandler):
    calls: Counter[str] = Counter()
    memory_marker = "The disposable rehearsal stores the marker cobalt-orbit."

    def log_message(self, *_args: object) -> None:
        pass

    def do_GET(self) -> None:
        if self.path == "/api/tags":
            self.reply({"models": [{"name": MODEL_ID, "model": MODEL_ID, "digest": MODEL_DIGEST}]})
        else:
            self.send_error(404)

    def do_POST(self) -> None:
        request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        self.calls[self.path] += 1
        if request.get("model") != MODEL_ID:
            self.send_error(400)
        elif self.path == "/api/show":
            self.reply(
                {
                    "capabilities": ["completion", "embedding", "tools"],
                    "model_info": {
                        "general.architecture": "granite",
                        "granite.embedding_length": 768,
                        "granite.context_length": 8192,
                    },
                }
            )
        elif self.path == "/api/embed":
            items = request.get("input", [])
            count = 1 if isinstance(items, str) else len(items)
            self.reply(
                {"model": MODEL_ID, "embeddings": [[1.0] + [0.0] * 767 for _ in range(count)]}
            )
        elif self.path in {"/api/generate", "/api/chat"}:
            if "format" in request or "system" in request:
                # Deterministic protocol fixture, not a memory-quality benchmark.
                if "system" in request:
                    schema = json.loads(request["system"].split("\n", 1)[1])
                    assert schema["properties"]["propositions"]["maxItems"] == 8
                self.calls["structured_retention"] += 1
                retain = self.calls["structured_retention"] == 1
                self.reply(
                    {
                        "model": MODEL_ID,
                        "response": json.dumps(
                            {
                                "decision": "retain" if retain else "decline",
                                "propositions": [self.memory_marker] if retain else [],
                            }
                        ),
                        "done": True,
                        "done_reason": "stop",
                        "prompt_eval_count": 8,
                        "eval_count": 8,
                    }
                )
                return
            if self.memory_marker in request.get("prompt", ""):
                self.calls["agent_received_recalled_memory"] += 1
            response = json.dumps(
                {
                    "schema_id": "agentic_engine.action.v1",
                    "schema_version": 1,
                    "action": "final",
                    "output": [
                        {"type": "text", "text": "Hello from the disposable model fixture."}
                    ],
                }
            )
            self.reply(
                {
                    "model": MODEL_ID,
                    "response": response,
                    "done": True,
                    "done_reason": "stop",
                    "message": {"role": "assistant", "content": response},
                    "prompt_eval_count": 8,
                    "eval_count": 8,
                },
                stream=request.get("stream") is True,
            )
        else:
            self.send_error(404)

    def reply(self, document: object, *, stream: bool = False) -> None:
        body = (json.dumps(document) + ("\n" if stream else "")).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson" if stream else "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8877)
    parser.add_argument("--shell-url", default="http://127.0.0.1:5273/")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="branespace-onboarding-") as directory:
        root = Path(directory)
        home = ensure_home(root / "home")
        initialize_database(home)
        roots = stage_first_run_bundle_catalogs(root / "plugins")
        for source in sorted(CORE_PLUGIN_SOURCE_ROOT.iterdir()):
            if (source / "plugin.json").is_file() and not (roots[0] / source.name).exists():
                stage_manifest_plugin(source, roots[0] / source.name)
        stage_manifest_plugin(
            EXTERNAL_PLUGIN_SOURCE_ROOT / "provider.openai", roots[1] / "provider.openai"
        )
        model = ThreadingHTTPServer(("127.0.0.1", 0), LocalModelFixture)
        thread = threading.Thread(target=model.serve_forever, daemon=True)
        thread.start()
        try:
            binding = prepare_development_shell_binding(
                app_home=home, shell_url=args.shell_url.rstrip("/")
            )
            app = create_server_app(
                app_home=home,
                plugin_source_roots=roots,
                core_port=args.port,
                local_shell_authority_handoff_shell_url=args.shell_url,
                installed_runtime_installation_id=binding.installation_id,
                supervisor_lifetime_id=str(uuid4()),
                reconcile_standard_agentic_foundation_on_start=True,
            )
            launch_url = app.state.shell_authority_handoff_launch_url
            delattr(app.state, "shell_authority_handoff_launch_url")

            async def launch(_request):
                nonlocal launch_url
                if launch_url is None:
                    return RedirectResponse(args.shell_url)
                target, launch_url = launch_url, None
                return RedirectResponse(target, headers={"Cache-Control": "no-store"})

            # Fixture-only, loopback, one-use redirect: no credentials in console evidence.
            app.add_route("/rehearsal-launch", launch)
            print(f"Disposable home: {home}", flush=True)
            print(f"Ollama fixture: http://127.0.0.1:{model.server_port}/api", flush=True)
            print(f"Browser entry: http://127.0.0.1:{args.port}/rehearsal-launch", flush=True)
            uvicorn.run(
                app, host="127.0.0.1", port=args.port, access_log=False, log_level="warning"
            )
        finally:
            model.shutdown()
            model.server_close()
            thread.join(timeout=5)
            print(f"Fixture requests: {dict(LocalModelFixture.calls)}", flush=True)


if __name__ == "__main__":
    main()
