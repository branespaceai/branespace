from __future__ import annotations

if __name__ == "__main__":
    from .app.runtime.desktop.tls import configure_bundled_tls

    configure_bundled_tls()
    from .app.cli.main import main

    raise SystemExit(main())
