"""Reopen the original synthetic attachment objects and accepted events after the installed row has stopped."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
from contextlib import closing
from pathlib import Path

from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError


def _check(predicate: bool) -> None:
    if not predicate:
        raise WebShellAcceptanceError(
            "The history and attachments row failed its cold content and turn readback"
        )


def _regular(path: Path, limit: int) -> bytes:
    _check(path.resolve(strict=True) == path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
        before = os.fstat(stream.fileno())
        _check(stat.S_ISREG(before.st_mode) and before.st_uid == os.getuid())
        _check(before.st_nlink == 1 and before.st_mode & 0o022 == 0 and 0 < before.st_size <= limit)
        contents = stream.read(limit + 1)
        after = path.lstat()
        _check(before.st_size == len(contents) and before.st_ctime_ns == after.st_ctime_ns)
        _check((before.st_dev, before.st_ino) == (after.st_dev, after.st_ino))
        return contents


def verify(home: Path, source: Path) -> dict[str, int]:
    _check(home.resolve(strict=True) == home and source.resolve(strict=True) == source)
    paths = sorted(source.iterdir())
    _check(len(paths) == 3)
    roles: dict[str, tuple[str, str, str, int]] = {}
    suffixes = set()
    for path in paths:
        found = re.fullmatch(r"(current|unsupported|drift)-([a-f0-9]{32})\.(png|txt)", path.name)
        if found is None:
            raise WebShellAcceptanceError("The history fixture inventory was invalid")
        role, suffix, extension = found.groups()
        suffixes.add(suffix)
        data = _regular(path, 68)
        _check(len(data) == (64 if role == "unsupported" else 68))
        _check(extension == ("txt" if role == "unsupported" else "png"))
        digest = hashlib.sha256(data).hexdigest()
        roles[role] = (
            path.name,
            digest,
            "text/plain" if role == "unsupported" else "image/png",
            len(data),
        )
        actual = _regular(home / "objects" / "sha256" / digest[:2] / digest, len(data))
        _check(actual == (bytes(len(data)) if role == "drift" else data))
    _check(set(roles) == {"current", "unsupported", "drift"} and len(suffixes) == 1)

    database = home / "data" / "branespace.sqlite3"
    _check(database.is_file() and database.resolve(strict=True) == database)
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        _check(db.execute("PRAGMA quick_check").fetchall() == [("ok",)])
        rows = db.execute(
            "SELECT json_extract(payload_json,'$.turn_id'), json_extract(payload_json,'$.attachments'), "
            "json_extract(payload_json,'$.attachment_egress_confirmed'), "
            "json_extract(payload_json,'$.command_origin'), "
            "json_type(payload_json,'$.web_presenter_session_id') FROM events "
            "WHERE event_type='kernel.conversation.turn.accepted' ORDER BY sequence"
        ).fetchall()
        accepted = [item[0] for item in rows]
        _check(len(accepted) == len(set(accepted)) == 7)
        ownership = db.execute(
            "SELECT COUNT(DISTINCT json_extract(payload_json,'$.conversation_id')), "
            "MIN(length(json_extract(payload_json,'$.conversation_id'))), "
            "MIN(length(json_extract(payload_json,'$.web_presenter_session_id'))) "
            "FROM events WHERE event_type='kernel.conversation.turn.accepted'"
        ).fetchone()
        _check(ownership == (1, 36, 36))
        expected = [
            (),
            (),
            ("current",),
            ("current",),
            (),
            ("unsupported", "current"),
            ("drift", "current"),
        ]
        for (_, encoded, authorized, origin, presenter), chosen in zip(rows, expected, strict=True):
            _check(
                authorized == int(bool(chosen)) and origin == "local.http" and presenter == "text"
            )
            actual = json.loads(encoded)
            _check(type(actual) is list and len(actual) == len(chosen))
            for index, (item, role) in enumerate(zip(actual, chosen, strict=True), 1):
                _check(item["position"] == index)
                _check(
                    (
                        item["display_name"],
                        item["content_object_id"],
                        item["media_type"],
                        item["size_bytes"],
                    )
                    == roles[role]
                )

        def ids(event: str) -> list[str]:
            return [
                r[0]
                for r in db.execute(
                    "SELECT json_extract(payload_json,'$.turn_id') FROM events WHERE event_type=? ORDER BY sequence",
                    ("kernel.conversation.turn." + event,),
                )
            ]

        dispatched = ids("dispatch_started")
        completed = ids("completed")
        failed = ids("failed")
        _check(dispatched == accepted and completed == accepted[:5] and failed == accepted[5:])
        reasons = db.execute(
            "SELECT json_extract(payload_json,'$.reason_code'), json_extract(payload_json,'$.job_id') IS NOT NULL "
            "FROM events WHERE event_type='kernel.conversation.turn.failed' ORDER BY sequence"
        ).fetchall()
        _check(reasons == [("model_inference_failed", 1), ("submitted_content_unavailable", 0)])
        terminal_jobs = dict(
            db.execute(
                "SELECT json_extract(payload_json, '$.job_id'), "
                "CASE event_type WHEN 'kernel.conversation.turn.completed' THEN 'completed' ELSE 'failed' END "
                "FROM events WHERE event_type IN "
                "('kernel.conversation.turn.completed', 'kernel.conversation.turn.failed') "
                "AND json_extract(payload_json, '$.job_id') IS NOT NULL"
            )
        )
        _check(
            len(terminal_jobs) == 6
            and terminal_jobs == dict(db.execute("SELECT id, state FROM jobs"))
        )
        jobs = dict(db.execute("SELECT state, COUNT(*) FROM jobs GROUP BY state"))
        _check(jobs == {"completed": 5, "failed": 1})
        _check(
            db.execute(
                "SELECT COUNT(*) FROM events WHERE event_type='kernel.job.created'"
            ).fetchone()[0]
            == 6
        )
        _check(db.execute("SELECT COUNT(*) FROM conversation_pending_inputs").fetchone()[0] == 0)
        pauses = [
            row[0]
            for row in db.execute(
                "SELECT json_extract(payload_json,'$.paused') FROM events "
                "WHERE event_type='kernel.conversation_inputs.control.updated' ORDER BY sequence"
            )
        ]
        _check(pauses == [1, 0, 1])
        _check(
            db.execute(
                "SELECT count(*) FROM local_shell_browser_bindings WHERE lifecycle_state='active'"
            ).fetchone()
            == (1,)
        )
        _check(
            db.execute(
                "SELECT count(*) FROM events WHERE event_type='kernel.local_shell_browser_binding.registered.v1'"
            ).fetchone()
            == (1,)
        )
        material_graph_count = 0
        for _, digest, _, _ in roles.values():
            graphs = db.execute(
                "SELECT COUNT(*) FROM relations r JOIN relation_participants p "
                "ON p.relation_id=r.id AND p.role='content' "
                "JOIN events e ON e.id=r.source_event_id WHERE r.relation_type='core.artifact.has_content_object' "
                "AND p.target_type='object' AND p.target_id=?",
                (digest,),
            ).fetchone()[0]
            _check(graphs == 1)
            material_graph_count += graphs
    return {
        "presenter_accepted_turn_count": len(accepted),
        "presenter_dispatched_turn_count": len(dispatched),
        "completed_turn_count": len(completed),
        "failed_turn_count": len(failed),
        "job_count": sum(jobs.values()),
        "material_graph_count": material_graph_count,
    }
