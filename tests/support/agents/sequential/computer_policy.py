"""Explicit test-fixture policy and exact delegation timestamps."""

from datetime import UTC, datetime, timedelta

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.governance.computer_delegation_policy import (
    replace_computer_delegation_policy,
)
from branespace.kernel.domain.governance.computer_delegation_policy import (
    MAX_EXACT_INTEGER,
    computer_delegation_deadline,
)


def configure_computer_policy(home, selected_policy, allowance, lifetime):
    for value in (allowance, lifetime):
        if type(value) is not int or not 1 <= value <= MAX_EXACT_INTEGER:
            raise ValueError("sequential runtime fixture computer limits are invalid")
    if selected_policy is not None:
        replace_computer_delegation_policy(
            storage_provider=select_core_storage(home).conversation_storage(),
            expected_revision=None,
            policy=selected_policy,
            command_origin="local.http",
        )


def delegation_times(lifetime_seconds: int = 300) -> tuple[str, str, str, str]:
    now = datetime.now(UTC).replace(microsecond=0)
    consumed = now - timedelta(seconds=1)
    return tuple(
        value.isoformat().replace("+00:00", "Z")
        for value in (
            now - timedelta(seconds=3),
            now - timedelta(seconds=2),
            consumed,
            computer_delegation_deadline(consumed, lifetime_seconds),
        )
    )
