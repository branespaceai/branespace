"""Saved local request defaults for future Agent Runs; these grant no authority."""

import re
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.settings.agent_run_defaults import (
    AgentRunDefaultsRevisionConflict,
    SQLiteAgentRunDefaultsStore,
)
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy

_COMMAND = "kernel.agent_runs.defaults.replace"
_POLICY = CommandPolicy(descriptors=(CommandDescriptor(_COMMAND, ("local.http",)),))
_FIELDS = {"computer_allowance", "delegation_lifetime_seconds", "response_operators"}


class AgentRunDefaultsUnavailable(RuntimeError):
    pass


class AgentRunDefaultsRejected(AgentRunDefaultsUnavailable):
    pass


class AgentRunDefaultsConflict(AgentRunDefaultsUnavailable):
    pass


class AgentRunDefaultsOutcomeUnknown(AgentRunDefaultsUnavailable):
    pass


@dataclass(frozen=True, slots=True)
class AgentRunDefaults:
    computer_allowance: int = 16
    delegation_lifetime_seconds: int = 1800
    response_operators: tuple[str, ...] | None = None

    def __post_init__(self):
        if (
            any(
                type(value) is not int or not 1 <= value <= maximum
                for value, maximum in (
                    (self.computer_allowance, 16),
                    (self.delegation_lifetime_seconds, 3600),
                )
            )
            or self.response_operators is not None
            and (
                type(self.response_operators) is not tuple
                or len(self.response_operators) > 32
                or any(
                    type(value) is not str or re.fullmatch(r"[A-Za-z0-9_.:-]{1,255}", value) is None
                    for value in self.response_operators
                )
            )
        ):
            raise ValueError("agent_run_defaults_invalid")

    def value(self):
        return {
            "computer_allowance": self.computer_allowance,
            "delegation_lifetime_seconds": self.delegation_lifetime_seconds,
            "response_operators": None
            if self.response_operators is None
            else list(self.response_operators),
        }


@dataclass(frozen=True, slots=True)
class AgentRunDefaultsSnapshot:
    revision: int | None
    defaults: AgentRunDefaults


def _defaults(value):
    if not isinstance(value, Mapping) or set(value) != _FIELDS:
        raise ValueError("agent_run_defaults_invalid")
    operators = value["response_operators"]
    if operators is not None and not isinstance(operators, list | tuple | FrozenJsonArray):
        raise ValueError("agent_run_defaults_invalid")
    return AgentRunDefaults(
        value["computer_allowance"],
        value["delegation_lifetime_seconds"],
        None if operators is None else tuple(operators),
    )


def _snapshot(setting, revision):
    return AgentRunDefaultsSnapshot(
        revision, AgentRunDefaults() if setting is None else _defaults(setting.value)
    )


def inspect_agent_run_defaults(*, home):
    try:
        with closing(connect_readonly_database(database_path(resolve_home(home)))) as db:
            return _snapshot(*SQLiteAgentRunDefaultsStore(db).get_current())
    except Exception:
        raise AgentRunDefaultsUnavailable("agent_run_defaults_unavailable") from None


def replace_agent_run_defaults(*, home, expected_revision, defaults, command_origin):
    try:
        _POLICY.require_allowed(CommandRequest(_COMMAND, command_origin))
        owned = _defaults(defaults)
        if expected_revision is not None and (
            type(expected_revision) is not int or not 1 <= expected_revision <= 2**53 - 1
        ):
            raise ValueError
    except Exception:
        raise AgentRunDefaultsRejected("agent_run_defaults_invalid") from None
    committed = False
    try:
        with closing(connect_existing_database(database_path(resolve_home(home)))) as db:
            result = SQLiteAgentRunDefaultsStore(db).replace(
                expected_revision=expected_revision,
                value=owned.value(),
                require_valid_current=_defaults,
            )
            committed = True
            return _snapshot(*result)
    except AgentRunDefaultsRevisionConflict:
        raise AgentRunDefaultsConflict("agent_run_defaults_revision_conflict") from None
    except TransactionOutcomeUnknownError:
        raise AgentRunDefaultsOutcomeUnknown("agent_run_defaults_outcome_unknown") from None
    except Exception:
        if committed:
            raise AgentRunDefaultsOutcomeUnknown("agent_run_defaults_outcome_unknown") from None
        raise AgentRunDefaultsUnavailable("agent_run_defaults_unavailable") from None
