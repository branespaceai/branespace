from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from tests.support.substrate.home import initialized_home


class HttpPluginRuntimeCachePolicyTests(unittest.TestCase):
    def test_runtime_responses_are_no_store_and_fail_closed(self) -> None:
        from branespace.app.server.application.main import create_server_app

        class FailingRuntimeReader:
            def inspect_runtime(self) -> object:
                raise RuntimeError("private runtime inspection failure")

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            app = create_server_app(app_home=app_home)
            with TestClient(app, raise_server_exceptions=False) as client:
                succeeded = client.get("/api/v1/plugins/runtime")
                self.assertEqual(succeeded.status_code, 200)
                self.assertEqual(succeeded.headers["cache-control"], "no-store")

                app.state.services = replace(
                    app.state.services,
                    plugin_runtime_inspection_reader=None,
                )
                unavailable = client.get("/api/v1/plugins/runtime")
                self.assertEqual(unavailable.status_code, 503)
                self.assertEqual(unavailable.headers["cache-control"], "no-store")

                app.state.services = replace(
                    app.state.services,
                    plugin_runtime_inspection_reader=FailingRuntimeReader(),
                )
                failed = client.get("/api/v1/plugins/runtime")
                self.assertEqual(failed.status_code, 503)
                self.assertEqual(failed.headers["cache-control"], "no-store")
                self.assertEqual(
                    failed.json(),
                    {"detail": "Plugin runtime inspection endpoint is unavailable."},
                )
                self.assertNotIn("private runtime inspection failure", failed.text)

                wrong_method = client.post("/api/v1/plugins/runtime")
                self.assertEqual(wrong_method.status_code, 405)
                self.assertEqual(wrong_method.headers["cache-control"], "no-store")

                child = client.get("/api/v1/plugins/runtime/missing")
                self.assertEqual(child.status_code, 404)
                self.assertEqual(child.headers["cache-control"], "no-store")

                near_miss = client.get("/api/v1/plugins-evil")
                self.assertEqual(near_miss.status_code, 404)
                self.assertNotIn("cache-control", near_miss.headers)


if __name__ == "__main__":
    unittest.main()
