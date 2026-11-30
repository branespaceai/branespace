from __future__ import annotations

if __name__ == "__main__":
    import sys

    from .app.runtime.desktop.tls import configure_bundled_tls

    configure_bundled_tls()
    if sys.argv[1:3] == ["shell", "desktop"]:
        from .app.cli.commands.desktop.application import run_desktop_cli

        raise SystemExit(run_desktop_cli(sys.argv[2:]))

    from .app.cli.main import main

    raise SystemExit(main())
