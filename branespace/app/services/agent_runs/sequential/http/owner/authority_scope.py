from __future__ import annotations

import hmac
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home

_APP_HOME_AUTHORITY_SCOPE_PREFIX = "app_home:"


def constant_time_text_equal(left: object, right: object) -> bool:
    """Compare exact Unicode text through its unambiguous UTF-8 byte form."""

    if type(left) is not str or type(right) is not str:
        return False
    try:
        return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
    except UnicodeError:
        return False


def authority_scope_resolves_to_home(value: object, *, app_home: Path) -> bool:
    """Prove one retained lexical app-home scope resolves to the exact local home."""

    if type(value) is not str or not value.startswith(_APP_HOME_AUTHORITY_SCOPE_PREFIX):
        return False
    suffix = value[len(_APP_HOME_AUTHORITY_SCOPE_PREFIX) :]
    if not suffix or "\x00" in suffix:
        return False
    scope_home = Path(suffix)
    if not scope_home.is_absolute():
        return False
    try:
        resolved_scope_home = resolve_home(scope_home)
        resolved_app_home = resolve_home(app_home)
    except OSError, RuntimeError, ValueError:
        return False
    return constant_time_text_equal(str(resolved_scope_home), str(resolved_app_home))


__all__ = (
    "authority_scope_resolves_to_home",
    "constant_time_text_equal",
)
