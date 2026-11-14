"""Canonical ordered metadata changes for generations and history selections.

These two owners share representation only. Neither a record nor its digest
authorizes source access, a model disclosure, or reuse outside the caller read.
"""

import json
from hashlib import sha256

from branespace.kernel.domain.substrate.json_values import to_json_compatible

from .budgets import ContextBudgetError
from .compaction import ContextSourceSpan

CHECKPOINT_INTERVAL = 32
RECORD_SCHEMA = "context.ordered_changes.v1"


def generation_namespace(start):
    """Separate composition domains without retaining any text or authority."""
    keys = (
        "conversation_id",
        "model_target",
        "compaction_provider_id",
        "compaction_revision",
        "profile_revision",
    )
    return record_digest([{key: to_json_compatible(start[key]) for key in keys}])


def require_generation_record(publication, facts):
    """A delta ancestor has exactly one start and one matching publication."""
    from .persistence import (
        CONTEXT_EVENT_SOURCE,
        CONTEXT_GENERATION_PUBLISHED,
        CONTEXT_OPERATION_STARTED,
    )

    if len(facts) != 2:
        raise ContextBudgetError("context generation has ambiguous operation evidence")
    starts = [event for event in facts if event.event_type == CONTEXT_OPERATION_STARTED]
    published = [event for event in facts if event.event_type == CONTEXT_GENERATION_PUBLISHED]
    if (
        len(starts) != 1
        or published != [publication]
        or starts[0].sequence >= publication.sequence
        or any(
            event.source != CONTEXT_EVENT_SOURCE
            or event.actor_id != publication.actor_id
            or event.payload.get("operation_id") != publication.payload.get("operation_id")
            for event in facts
        )
        or starts[0].payload.get("conversation_id") != publication.payload.get("conversation_id")
        or generation_namespace(starts[0].payload) != publication.payload.get("parent_operation_id")
    ):
        raise ContextBudgetError("context generation belongs to another operation")


def generation_rows(publication, *, window):
    from .persistence import CONTEXT_EVENT_SOURCE, CONTEXT_GENERATION_PUBLISHED

    namespace = publication.payload.get("parent_operation_id")
    if type(namespace) is not str or not namespace:
        raise ContextBudgetError("context generation domain is unavailable")
    rows = reconstruct_record(
        publication,
        window,
        key="handle",
        namespace=namespace,
        event_type=CONTEXT_GENERATION_PUBLISHED,
        source=CONTEXT_EVENT_SOURCE,
    )
    if len(rows) != publication.payload.get("unit_count"):
        raise ContextBudgetError("context generation unit count is invalid")
    flag = publication.payload.get("has_summary_units")
    if type(flag) is not bool or flag != any(row.get("summary_id") is not None for row in rows):
        raise ContextBudgetError("context generation summary membership is invalid")
    for row in rows:
        if (
            set(row)
            != {
                "position",
                "handle",
                "role",
                "sources",
                "compactable",
                "splittable",
                "content_digest",
                "summary_id",
            }
            or row["role"] not in {"user", "assistant", "summary", "tool_exchange"}
            or type(row["compactable"]) is not bool
            or type(row["splittable"]) is not bool
            or row["splittable"]
            and (not row["compactable"] or row["role"] == "tool_exchange")
            or type(row["content_digest"]) is not str
            or len(row["content_digest"]) != 64
            or any(c not in "0123456789abcdef" for c in row["content_digest"])
            or type(row["sources"]) is not list
            or not row["sources"]
            or (row["summary_id"] is not None) != (row["role"] == "summary")
            or row["summary_id"] is not None
            and (type(row["summary_id"]) is not str or not row["summary_id"])
        ):
            raise ContextBudgetError("context generation unit metadata is invalid")
        for span in row["sources"]:
            if type(span) is not dict or set(span) != {
                "source_id",
                "source_revision",
                "start",
                "end",
            }:
                raise ContextBudgetError("context generation coverage is invalid")
            ContextSourceSpan(**span)
    return rows


def record_digest(rows):
    digest = sha256()
    for row in rows:
        digest.update(json.dumps(row, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        digest.update(b"\n")
    return "sha256:" + digest.hexdigest()


def _indexed(rows, key, position_base=0):
    if type(rows) is not list:
        raise ContextBudgetError("context record rows are invalid")
    result = {}
    for index, row in enumerate(rows, start=position_base):
        if (
            type(row) is not dict
            or type(row.get(key)) is not str
            or not row[key]
            or type(row.get("position")) is not int
            or row["position"] != index
            or row[key] in result
        ):
            raise ContextBudgetError("context record order or identity is invalid")
        result[row[key]] = {name: value for name, value in row.items() if name != "position"}
    return result


def make_record(rows, *, key, parent=None, previous=(), force_checkpoint=False, position_base=0):
    current = _indexed(rows, key, position_base)
    old = _indexed(list(previous), key, position_base)
    depth = 0 if parent is None else parent.payload["record"]["depth"] + 1
    checkpoint = parent is None or force_checkpoint or depth == CHECKPOINT_INTERVAL
    if checkpoint:
        depth, added, removed = 0, rows, []
    else:
        kept = {
            identity
            for identity in current
            if identity in old and current[identity] == old[identity]
        }
        # A changed order is an explicit removal/addition, never implicit sorting.
        if [value for value in old if value in kept] != [
            value for value in current if value in kept
        ]:
            kept = set()
        added = [row for row in rows if row[key] not in kept]
        removed = [identity for identity in old if identity not in kept]
    return {
        "schema": RECORD_SCHEMA,
        "parent_event_id": None if parent is None else parent.id,
        "checkpoint": checkpoint,
        "depth": depth,
        "added": added,
        "removed": removed,
        "count": len(rows),
        "digest": record_digest(rows),
    }


def reconstruct_record(event, window, *, key, namespace, event_type, source, position_base=0):
    """Replay one bounded, newest-first canonical window; validate each ancestor."""
    records = tuple(window)
    if not records or len(records) > CHECKPOINT_INTERVAL + 1:
        raise ContextBudgetError("context record ancestry is unavailable")
    by_id = {item.id: item for item in records}
    if len(by_id) != len(records) or event.id not in by_id or by_id[event.id] != event:
        raise ContextBudgetError("context record ancestry is ambiguous")
    if any(a.sequence <= b.sequence for a, b in zip(records, records[1:], strict=False)):
        raise ContextBudgetError("context record ancestry is unordered")
    chain, current = [], event
    while True:
        if (
            current.event_type != event_type
            or current.source != source
            or current.actor_id != event.actor_id
            or current.payload.get("parent_operation_id") != namespace
            or current.payload.get("conversation_id") != event.payload.get("conversation_id")
        ):
            raise ContextBudgetError("context record ancestry belongs to another domain")
        value = to_json_compatible(current.payload.get("record"))
        if (
            type(value) is not dict
            or set(value)
            != {
                "schema",
                "parent_event_id",
                "checkpoint",
                "depth",
                "added",
                "removed",
                "count",
                "digest",
            }
            or value["schema"] != RECORD_SCHEMA
            or type(value["checkpoint"]) is not bool
            or type(value["depth"]) is not int
            or not 0 <= value["depth"] < CHECKPOINT_INTERVAL
            or type(value["count"]) is not int
            or value["count"] < 0
            or type(value["added"]) is not list
            or type(value["removed"]) is not list
            or type(value["digest"]) is not str
        ):
            raise ContextBudgetError("context record changes are invalid")
        chain.append((current, value))
        if len(chain) > CHECKPOINT_INTERVAL:
            raise ContextBudgetError("context record ancestry exceeds its checkpoint")
        parent_id = value["parent_event_id"]
        parent = by_id.get(parent_id)
        position = records.index(current)
        preceding = records[position + 1] if position + 1 < len(records) else None
        if parent_id is not None and (
            type(parent_id) is not str
            or parent is None
            or parent.sequence >= current.sequence
            or parent is not preceding
        ):
            raise ContextBudgetError("context record parent is missing or conflicting")
        if parent_id is None and preceding is not None:
            raise ContextBudgetError("context record discarded its predecessor")
        if value["checkpoint"]:
            if value["depth"] != 0 or value["removed"]:
                raise ContextBudgetError("context checkpoint is invalid")
            rows = value["added"]
            _indexed(rows, key, position_base)
            break
        if parent is None or value["depth"] == 0:
            raise ContextBudgetError("context change record has no parent")
        current = parent
    previous_depth = -1
    for _current, value in reversed(chain):
        if not value["checkpoint"]:
            if value["depth"] != previous_depth + 1:
                raise ContextBudgetError("context record checkpoint distance is invalid")
            indexed = _indexed(rows, key, position_base)
            removed = value["removed"]
            if any(
                type(identity) is not str or identity not in indexed for identity in removed
            ) or len(set(removed)) != len(removed):
                raise ContextBudgetError("context record removes an unknown identity")
            dropped = set(removed)
            rows = [row for row in rows if row[key] not in dropped]
            seen = {row[key] for row in rows}
            last = position_base - 1
            for row in value["added"]:
                if (
                    type(row) is not dict
                    or type(row.get(key)) is not str
                    or not row[key]
                    or row[key] in seen
                    or type(row.get("position")) is not int
                    or not last < row["position"] <= len(rows) + position_base
                ):
                    raise ContextBudgetError("context record addition is invalid")
                last = row["position"]
                rows.insert(last - position_base, row)
                seen.add(row[key])
            rows = [
                {**row, "position": index} for index, row in enumerate(rows, start=position_base)
            ]
        if len(rows) != value["count"] or record_digest(rows) != value["digest"]:
            raise ContextBudgetError("context record count or digest does not match")
        previous_depth = value["depth"]
    return rows
