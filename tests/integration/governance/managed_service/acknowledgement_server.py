"""Real service composition with a one-shot post-commit response interruption.

Only the outgoing ASGI response is held. The route, authentication, native
transaction and response validation have already succeeded. No request bodies,
tokens or credentials are copied into the fault-control files.
"""

import argparse
import asyncio
import json
from pathlib import Path


class WithholdAcknowledgement:
    def __init__(self, app, directory):
        self.app, self.directory = app, directory

    async def __call__(self, scope, receive, send):
        withheld = False

        async def outgoing(message):
            nonlocal withheld
            arm = self.directory / "armed.json"
            if (
                scope["type"] == "http"
                and message["type"] == "http.response.start"
                and message["status"] == 200
                and arm.exists()
                and json.loads(arm.read_text())["path"] == scope["path"]
            ):
                arm.unlink()
                withheld = True
                (self.directory / "committed.json").write_text(
                    json.dumps({"path": scope["path"], "status": 200})
                )
                # The real native client has a shorter exchange deadline. Its
                # transport must close, rather than receive a manufactured 500.
                async with asyncio.timeout(20):
                    while (await receive())["type"] != "http.disconnect":
                        pass
                (self.directory / "disconnected.json").write_text('{"observed":true}')
            if not withheld:
                await send(message)

        await self.app(scope, receive, outgoing)


def main():
    from branespace.app.runtime.managed_service.composition import compose_managed_service
    from branespace.app.server.application.managed_transport import run_managed_https_server

    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("--configuration", required=True, type=Path)
    parser.add_argument("--fault-directory", required=True, type=Path)
    parser.add_argument("--plugin-source-root", action="append", type=Path, default=[])
    args = parser.parse_args()
    with compose_managed_service(
        home=args.home,
        configuration_file=args.configuration,
        plugin_source_roots=args.plugin_source_root,
    ) as (app, configuration):
        run_managed_https_server(
            app=WithholdAcknowledgement(app, args.fault_directory),
            host=configuration.bind_host,
            port=configuration.bind_port,
            certificate_file=Path(configuration.certificate_file),
            private_key_file=Path(configuration.private_key_file),
        )


if __name__ == "__main__":
    main()
