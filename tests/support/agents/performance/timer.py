"""Content-free stage timing without replacing guarded production functions.

Python monitoring observes selected code objects, including imported aliases.
It never changes their identity, which matters to native acquisition fast paths.
Intervals are unioned: nested decoding and concurrent work are not added twice.
SQL text and parameters are neither retained nor emitted by this timer.
"""

import gc
import re
import sys
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from threading import RLock, get_ident
from time import monotonic, perf_counter_ns, process_time_ns, sleep, thread_time_ns
from types import ModuleType


def _duration(intervals):
    total, low, high = 0, None, None
    for start, stop in sorted(intervals):
        if low is None:
            low, high = start, stop
        elif start <= high:
            high = max(high, stop)
        else:
            total += high - low
            low, high = start, stop
    return total + (0 if low is None else high - low)


def _cpu_duration(rows, *, wall=False):
    threads = defaultdict(list)
    for thread, low, high, *tail in rows:
        threads[thread].append(tuple(tail[-2:]) if wall else (low, high))
    return sum(_duration(spans) for spans in threads.values())


@dataclass(frozen=True)
class _Watch:
    kind: str
    label: str


class StageTimer:
    """One bounded diagnostic run, explicitly installed by the test runner.

    Stage times are inclusive wall intervals. Components and remainder are
    interval unions within each stage, so overlapping components are exposed
    separately and are not incorrectly summed into elapsed latency.
    """

    def __init__(
        self,
        *,
        maximum_intervals=500_000,
        clock=perf_counter_ns,
        observe_statement=None,
        thread_clock=thread_time_ns,
        process_clock=process_time_ns,
        capture_statement_callsites=False,
        maximum_statement_callsite_frames=64,
        statement_check_classifier=None,
        statement_check_labels=(),
    ):
        if type(capture_statement_callsites) is not bool:
            raise ValueError("Statement callsite capture must be explicitly enabled.")
        if (
            type(maximum_statement_callsite_frames) is not int
            or not 16 <= maximum_statement_callsite_frames <= 256
        ):
            raise ValueError("Statement callsite depth must be bounded between 16 and 256.")
        self._capture_statement_callsites = capture_statement_callsites
        self._maximum_statement_callsite_frames = maximum_statement_callsite_frames
        self._statement_callsites = Counter()
        self._clock, self._limit = clock, maximum_intervals
        self._thread_clock, self._process_clock = thread_clock, process_clock
        self._cpu_intervals, self._cpu_samples, self._cpu_marks = [], [], {}
        self._lock = RLock()
        self._watches, self._active = {}, {}
        self._stacks = defaultdict(list)
        self._intervals, self._marks = [], {}
        self._rows, self._calls = Counter(), Counter()
        self._statements = Counter()
        self._statement_time, self._statement_rows = Counter(), Counter()
        self._cursor_statements = {}
        self._statement_sites = {}
        self._statement_intervals = []
        self._execution_receipts = []
        self._thread_executions, self._thread_statements = [], []
        self._event_marks = []
        self._wait_wakes = []
        self._fact_acquisitions = Counter()
        self._tool = None
        self._accepting_events = False
        self._unfinished = None
        self._start = self._stop = None
        self._overflow = False
        self._model_ports = frozenset()
        self._row_receipts = []
        self._stage_sites = Counter()
        self._failures = []
        self._observe_statement = observe_statement
        self._native_statement_methods = {}
        if (
            type(statement_check_labels) is not tuple
            or any(
                label
                not in {"native_structure", "native_session_custody", "native_schema_currentness"}
                for label in statement_check_labels
            )
            or bool(statement_check_labels) != (statement_check_classifier is not None)
        ):
            raise ValueError("Statement check classification requires explicit registered labels.")
        self._statement_check_classifier = statement_check_classifier
        self._statement_check_labels = frozenset(statement_check_labels)
        self._statement_checks = {}
        self._storage_visits, self._storage_visit_receipts = {}, []
        self._storage_check_executions = []
        self._storage_reason_codes, self._storage_reasons = {}, {}

    def storage_check_reasons(self, bindings):
        """Register exact code identities for diagnostic boundary attribution."""
        if self._tool is not None:
            raise RuntimeError("Register storage reasons before starting the timer.")
        for function, reason in bindings:
            if reason not in {"entry", "end", "write", "callback"}:
                raise ValueError("Unknown storage-check reason.")
            self._storage_reason_codes[function.__code__] = reason

    def watch_native_statement(self, function):
        # python-oracledb 26 shares one sync wrapper and does not execute its
        # wrapped documentation function. Observe the real wrapper and admit
        # only the exact five method closures registered by the caller.
        closure = dict(zip(function.__code__.co_freevars, function.__closure__ or (), strict=True))
        if "f" in closure:
            self._native_statement_methods[id(closure["f"].cell_contents)] = function.__name__
            self.watch(function, kind="native_statement", label="native_cursor")
        else:
            self.watch(function, kind="native_statement", label=function.__name__)

    def watch(self, function, *, kind, label):
        if self._tool is not None:
            raise RuntimeError("Register timer boundaries before starting it.")
        if kind not in {
            "stage",
            "decode",
            "statement",
            "native_statement",
            "cursor_next",
            "child",
            "send",
            "network",
            "marker",
            "count",
            "wait",
            "storage_visit",
            "storage_check",
        }:
            raise ValueError("Unknown diagnostic interval kind.")
        if re.fullmatch(r"[a-z][a-z0-9_.-]{0,99}", label) is None:
            raise ValueError("Diagnostic labels must be fixed content-free names.")
        code = function.__code__
        if code in self._watches and self._watches[code] != _Watch(kind, label):
            raise ValueError("A diagnostic function has conflicting boundaries.")
        self._watches[code] = _Watch(kind, label)

    def model_ports(self, ports):
        if self._tool is not None or any(type(p) is not int or not 1 <= p <= 65535 for p in ports):
            raise ValueError("Model transport ports must be configured before timing.")
        self._model_ports = frozenset(ports)

    def mark(self, name):
        if name not in {
            "request_received",
            "model_claim",
            "provider_request_sent",
            "classifier_request_sent",
            "job_terminal",
            "turn_completed",
            "send_preparation_started",
            "send_preparation_completed",
            "approval_requested",
            "approval_received",
            "approval_submitted",
            "final_answer",
        }:
            raise ValueError("Unknown timing marker.")
        with self._lock:
            if self._stop is not None:
                raise RuntimeError("A closed timer cannot record a marker.")
            self._marks.setdefault(name, self._clock())
            self._cpu_marks.setdefault(name, self._process_clock())
            if name in {
                "approval_requested",
                "approval_received",
                "approval_submitted",
                "final_answer",
            }:
                self._event_marks.append((self._clock(), get_ident(), name))

    def _enter(self, code, offset):
        frame = sys._getframe(1)
        with self._lock:
            if self._accepting_events:
                self._enter_locked(code, frame)

    def _enter_locked(self, code, frame):
        watch = self._watches.get(code)
        if watch is None:
            return
        if frame.f_code is not code:
            raise RuntimeError("Monitoring did not expose the observed frame.")
        kind, label, statement = watch.kind, watch.label, None
        if kind == "storage_visit":
            # Contextmanager generators resume once for cleanup. Preserve one
            # visit across the yield instead of counting enter and exit twice.
            self._storage_visits.setdefault(id(frame), (self._clock(), get_ident(), label, False))
            return
        if kind == "storage_check":
            reasons, caller = set(), frame.f_back
            while caller is not None:
                reason = self._storage_reason_codes.get(caller.f_code)
                if reason is not None:
                    visit = self._storage_visits.get(id(caller))
                    if reason == "entry" and visit is not None and visit[3]:
                        reason = "end"
                    reasons.add(reason)
                caller = caller.f_back
            self._storage_reasons[id(frame)] = next(
                (reason for reason in ("write", "end", "callback", "entry") if reason in reasons),
                "internal",
            )
        if kind == "count":
            stack = self._stacks[get_ident()]
            parents = [self._active[item][2] for item in stack if self._active[item][1] == "stage"]
            self._calls[(parents[-1] if parents else "unattributed", kind, label)] += 1
            if label == "fact_acquisition":
                participant = frame.f_locals.get("participant")
                # Registered repository names only; selectors and keys are never recorded.
                if participant in {
                    "personal_turns",
                    "history",
                    "scoped_permissions",
                    "events",
                    "connections",
                    "runtime",
                    "relations",
                    "context_sources",
                }:
                    self._fact_acquisitions[participant] += 1
            return
        if kind == "wait":
            caller = frame.f_back
            module = caller.f_globals.get("__name__", "")
            if module not in {
                "branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_delivery",
                "branespace.app.services.agents.tools.artifact_approvals.presenter",
                "branespace.app.services.agents.sessions.runtime.function_tool_web",
                "branespace.app.services.agents.sessions.runtime.function_tool_wait",
                "branespace.app.services.governance.remote_channels.presenter",
            }:
                return
            label = module.rsplit(".", 1)[-1] + "." + caller.f_code.co_name
        if kind == "marker":
            if label != "approval_requested" or frame.f_locals.get("state") == "pending":
                self.mark(label)
            return
        native_cursor = None
        if kind == "native_statement":
            # Oracle admission/cleanup also execute on the private native
            # connection before/after a repository lease. Observe those calls
            # without counting a leased call twice or replacing driver methods.
            if any(
                self._active[item][1] in {"statement", "cursor_next"}
                for item in self._stacks[get_ident()]
            ):
                return
            if label == "native_cursor":
                label = self._native_statement_methods.get(id(frame.f_locals.get("f")))
                if label is None:
                    return
            native_cursor = frame.f_locals["self"]
            kind = "statement"
        if kind == "stage":
            sites, caller = [], frame.f_back
            while caller is not None and len(sites) < 8:
                module = caller.f_globals.get("__name__", "")
                if module.startswith("branespace."):
                    sites.append(f"{module}:{caller.f_code.co_name}:{caller.f_lineno}")
                caller = caller.f_back
            self._stage_sites[(label, tuple(sites))] += 1
        if kind == "statement":
            call = frame.f_locals.get("call")
            method = label if native_cursor is not None else getattr(call, "__name__", "")
            if method not in {"execute", "executemany", "fetchone", "fetchmany", "fetchall"}:
                return
            label = method
            arguments = (
                frame.f_locals.get("args", ())
                if watch.label == "native_cursor" or native_cursor is None
                else (frame.f_locals.get("statement"), frame.f_locals.get("parameters"))
            )
            cursor = native_cursor if native_cursor is not None else getattr(call, "__self__", None)
            if method in {"execute", "executemany"} and arguments and type(arguments[0]) is str:
                statement = sha256(arguments[0].encode()).hexdigest()
                if self._statement_check_classifier is not None:
                    checks = frozenset(self._statement_check_classifier(arguments[0]))
                    if not checks <= self._statement_check_labels:
                        raise RuntimeError("Unregistered storage statement classification.")
                    self._statement_checks[id(frame)] = checks
                self._cursor_statements[id(cursor)] = statement
                if self._observe_statement is not None:
                    self._observe_statement(arguments, many=method == "executemany")
            else:
                statement = self._cursor_statements.get(id(cursor))
        if kind == "cursor_next":
            statement = self._cursor_statements.get(id(frame.f_locals["self"]._native))
        if kind == "send":
            connection = frame.f_locals.get("self")
            if getattr(connection, "host", None) not in {"127.0.0.1", "localhost", "::1"}:
                return
            if getattr(connection, "port", None) not in self._model_ports:
                return
            if getattr(connection, "_buffer", ())[:1] == [b"POST /route HTTP/1.1"]:
                label = "classifier_request"
        thread, identity, now = get_ident(), id(frame), self._clock()
        stack = self._stacks[thread]
        parents = tuple(
            dict.fromkeys(
                self._active[item][2] for item in stack if self._active[item][1] == "stage"
            )
        )
        if kind == "stage":
            parents = (*parents, label)
        parents = tuple(dict.fromkeys(parents)) or ("unattributed",)
        stage = parents[-1]
        acquisition_sites = None
        if (
            self._capture_statement_callsites
            and statement is not None
            and label in {"execute", "executemany"}
        ):
            # Opt-in focused diagnostics only. Ordinary acceptance timing
            # keeps its original cost and aggregate statement inventory.
            sites, caller = [], frame.f_back
            while caller is not None:
                module = caller.f_globals.get("__name__", "")
                if module.startswith("branespace."):
                    if len(sites) == self._maximum_statement_callsite_frames:
                        self._overflow = True
                        break
                    sites.append(f"{module}:{caller.f_code.co_name}:{caller.f_lineno}")
                caller = caller.f_back
            acquisition_sites = tuple(sites)
        if statement is not None and (stage, statement) not in self._statement_sites:
            sites, caller = [], frame.f_back
            while caller is not None and len(sites) < 8:
                module = caller.f_globals.get("__name__", "")
                if module.startswith("branespace."):
                    sites.append(f"{module}:{caller.f_code.co_name}:{caller.f_lineno}")
                caller = caller.f_back
            self._statement_sites[(stage, statement)] = sites
        self._active[identity] = (
            now,
            kind,
            label,
            stage,
            statement,
            thread,
            parents,
            self._thread_clock(),
            acquisition_sites,
        )
        stack.append(identity)
        self._calls[(stage, kind, label)] += 1

    def _leave(self, code, offset, result=None):
        identity = id(sys._getframe(1))
        with self._lock:
            if not self._accepting_events or code not in self._watches:
                return
            if self._watches[code].kind == "storage_visit":
                self._finish_storage_visit(identity, failed=False)
                return
            self._finish(identity, result, failed=False)

    def _yield(self, code, offset, result=None):
        identity = id(sys._getframe(1))
        with self._lock:
            if not self._accepting_events or code not in self._watches:
                return
            if self._watches[code].kind == "storage_visit":
                if identity in self._storage_visits:
                    start, thread, label, _ = self._storage_visits[identity]
                    self._storage_visits[identity] = start, thread, label, True
                return
            self._finish(identity, result, failed=False)

    def _finish_storage_visit(self, identity, *, failed):
        visit = self._storage_visits.pop(identity, None)
        if visit is not None:
            if len(self._storage_visit_receipts) >= self._limit:
                self._overflow = True
            else:
                start, thread, label, _ = visit
                self._storage_visit_receipts.append((start, self._clock(), thread, label, failed))

    def _unwind(self, code, offset, error):
        if code not in self._watches:
            return
        identity = id(sys._getframe(1))
        with self._lock:
            if not self._accepting_events:
                return
            if code in self._watches:
                watch = self._watches[code]
                if watch.kind == "storage_visit":
                    self._finish_storage_visit(identity, failed=True)
                    return
                if watch.kind == "stage" and len(self._failures) < 64:
                    frames, current = [], error.__traceback__
                    while current is not None:
                        frame = current.tb_frame
                        module = frame.f_globals.get("__name__", "")
                        if module.startswith("branespace."):
                            frames.append(f"{module}:{frame.f_code.co_name}:{current.tb_lineno}")
                        current = current.tb_next
                    self._failures.append(
                        dict(
                            stage=watch.label,
                            error_type=type(error).__name__,
                            source_sites=frames[-12:],
                        )
                    )
                self._finish(identity, None, failed=True)

    def _finish(self, identity, result, *, failed):
        now = self._clock()
        current = self._active.pop(identity, None)
        if current is None:
            return
        start, kind, label, stage, statement, thread, parents, cpu_start, acquisition_sites = (
            current
        )
        self._storage_reasons.pop(identity, None)
        cpu_stop, process_cpu = self._thread_clock(), self._process_clock()
        self._stacks[thread].remove(identity)
        if len(self._intervals) >= self._limit:
            self._overflow = True
        else:
            self._intervals.append((start, now, stage, kind, parents))
            self._cpu_intervals.append(
                (thread, cpu_start, cpu_stop, stage, kind, parents, start, now)
            )
            self._cpu_samples.append((now, process_cpu))
        if statement is not None:
            if not self._overflow:
                self._statement_intervals.append((start, now, stage, statement))
                self._thread_statements.append((start, now, thread, stage, statement, label))
            self._statement_time[(stage, statement)] += now - start
            self._statements[(stage, statement)] += int(label in {"execute", "executemany"})
            if acquisition_sites is not None:
                self._statement_callsites[(stage, statement, acquisition_sites)] += 1
            if label in {"execute", "executemany"} and not self._overflow:
                self._execution_receipts.append((start, stage, statement))
                self._thread_executions.append((start, thread, stage, statement))
                checks = tuple(
                    sorted(
                        self._statement_checks.pop(identity, frozenset())
                        | {
                            self._active[item][2]
                            for item in self._stacks[thread]
                            if self._active[item][1] == "storage_check"
                        }
                    )
                )
                if checks:
                    reasons = tuple(
                        sorted(
                            {
                                self._storage_reasons.get(item, "internal")
                                for item in self._stacks[thread]
                                if self._active[item][1] == "storage_check"
                            }
                        )
                    )
                    self._storage_check_executions.append(
                        (start, stage, statement, checks, reasons)
                    )
            if not failed and label == "execute" and result is not None:
                self._cursor_statements[id(result)] = statement
        if not failed:
            if kind == "wait":
                causes = result if type(result) is tuple else ("signal" if result else "timeout",)
                for cause in causes:
                    self._wait_wakes.append((now, thread, label, cause))
            count = 0
            if kind == "cursor_next" or kind == "statement" and label == "fetchone":
                count = int(result is not None)
                for parent in parents:
                    self._rows[parent] += count
            elif kind == "statement" and label in {"fetchmany", "fetchall"}:
                count = len(result)
                for parent in parents:
                    self._rows[parent] += count
            if count:
                self._row_receipts.append((now, count))
                if statement is not None:
                    self._statement_rows[(stage, statement)] += count
            if kind == "send":
                marker = (
                    "classifier_request_sent"
                    if label == "classifier_request"
                    else "provider_request_sent"
                )
                self._marks.setdefault(marker, now)
                self._cpu_marks.setdefault(marker, process_cpu)
                self._event_marks.append((now, thread, marker))
            if kind == "stage" and label == "turn_completion":
                self._marks.setdefault("turn_completed", now)
                self._cpu_marks.setdefault("turn_completed", process_cpu)

    def __enter__(self):
        if self._start is not None:
            raise RuntimeError("Each timing run needs a new timer.")
        monitor, events = sys.monitoring, sys.monitoring.events
        tool = next((value for value in (2, 3, 4) if monitor.get_tool(value) is None), None)
        if tool is None:
            raise RuntimeError("No monitoring slot is available; existing tools are preserved.")
        monitor.use_tool_id(tool, "branespace-fixed-home-stage-timer")
        self._tool, self._start = tool, self._clock()
        self._cpu_start = self._process_clock()
        self._cpu_samples.append((self._start, self._cpu_start))
        self._wall_start = datetime.now(UTC)
        self._accepting_events = True
        try:
            for event in (events.PY_START, events.PY_RESUME):
                monitor.register_callback(tool, event, self._enter)
            monitor.register_callback(tool, events.PY_RETURN, self._leave)
            monitor.register_callback(tool, events.PY_YIELD, self._yield)
            monitor.register_callback(tool, events.PY_UNWIND, self._unwind)
            monitor.set_events(tool, events.PY_UNWIND)
            for code in self._watches:
                monitor.set_local_events(
                    tool,
                    code,
                    events.PY_START | events.PY_RESUME | events.PY_RETURN | events.PY_YIELD,
                )
        except BaseException:
            with self._lock:
                self._freeze_locked()
            self._release_monitoring(tool)
            raise
        return self

    def _freeze_locked(self):
        # Callback admission and the stop cut share this lock. A callback already
        # admitted must finish its state transition before this point; a callback
        # waiting for the lock belongs after the cut and records nothing.
        self._accepting_events = False
        tool = self._tool
        self._stop = self._clock()
        self._cpu_stop = self._process_clock()
        self._cpu_samples.append((self._stop, self._cpu_stop))
        return tool

    def _release_monitoring(self, tool):
        if tool is None:
            return
        monitor = sys.monitoring
        if monitor.get_tool(tool) != "branespace-fixed-home-stage-timer":
            raise RuntimeError("Timer monitoring ownership changed.")
        # free_tool_id clears callbacks but retains local-event flags. Disable
        # this timer's own code flags before releasing its slot for another tool.
        for code in self._watches:
            monitor.set_local_events(tool, code, 0)
        monitor.set_events(tool, 0)
        monitor.free_tool_id(tool)
        self._tool = None

    def _stop_if_idle(self):
        with self._lock:
            if self._unfinished is not None:
                raise RuntimeError("A watched operation outlived the timing scope.")
            if self._stop is None:
                if self._active or self._storage_visits:
                    return False
                self._freeze_locked()
            tool = self._tool
        self._release_monitoring(tool)
        return True

    def finish_when_idle(self):
        """Close at one quiet boundary, retaining the existing five-second bound."""
        deadline = monotonic() + 5
        while not self._stop_if_idle():
            if monotonic() >= deadline:
                raise RuntimeError("A watched operation outlived the timing scope.")
            sleep(0.005)

    def __exit__(self, *error):
        with self._lock:
            if self._stop is not None:
                tool, unfinished = self._tool, self._unfinished is not None
            else:
                unfinished = bool(self._active or self._storage_visits)
                tool = self._freeze_locked()
            if unfinished and self._unfinished is None:
                self._unfinished = dict(
                    operation_count=len(self._active),
                    storage_visit_count=len(self._storage_visits),
                    operations=[
                        dict(
                            kind=kind,
                            label=label,
                            stage=stage,
                            thread=thread,
                            age_ms=round((self._stop - start) / 1e6, 3),
                        )
                        for start, kind, label, stage, _, thread, *_ in list(self._active.values())[
                            :32
                        ]
                    ],
                    storage_visits=[
                        dict(
                            label=label,
                            thread=thread,
                            yielded=yielded,
                            age_ms=round((self._stop - start) / 1e6, 3),
                        )
                        for start, thread, label, yielded in list(self._storage_visits.values())[
                            :32
                        ]
                    ],
                )
        self._release_monitoring(tool)
        if unfinished:
            raise RuntimeError("A watched operation outlived the timing scope.")

    def snapshot(self, *, include_timeline=False):
        if self._stop is None:
            raise RuntimeError("Finish the run before reporting it.")
        if self._overflow:
            raise RuntimeError("The bounded timer overflowed; no complete result is available.")
        stages = []
        for stage in sorted({row[2] for row in self._intervals}):
            rows = [row for row in self._intervals if stage in row[4]]
            wall = [
                (start, stop)
                for start, stop, label, kind, _ in rows
                if kind == "stage" and label == stage
            ]
            if not wall:
                wall = [(start, stop) for start, stop, *_ in rows]
            components = {
                kind: [(start, stop) for start, stop, _, k, _ in rows if k in kinds]
                for kind, kinds in {
                    "statement": {"statement", "cursor_next"},
                    "decode": {"decode"},
                    "child": {"child"},
                    "network": {"network"},
                }.items()
            }
            accounted = _duration([interval for group in components.values() for interval in group])
            wall_ns = _duration(wall)
            cpu_rows = [row for row in self._cpu_intervals if stage in row[5]]
            cpu_ns = _cpu_duration(cpu_rows)
            component_rows = [
                row
                for row in cpu_rows
                if row[4] in {"statement", "cursor_next", "decode", "child", "network"}
            ]
            component_cpu = _cpu_duration(component_rows)
            thread_wall = _cpu_duration(cpu_rows, wall=True)
            component_wall = _cpu_duration(component_rows, wall=True)
            remainder_cpu = max(0, cpu_ns - component_cpu)
            stages.append(
                dict(
                    stage=stage,
                    wall_ms=round(wall_ns / 1e6, 3),
                    **{
                        kind + "_ms": round(_duration(intervals) / 1e6, 3)
                        for kind, intervals in components.items()
                    },
                    computing_ms=round(cpu_ns / 1e6, 3),
                    thread_wall_ms=round(thread_wall / 1e6, 3),
                    waiting_ms=round(max(0, thread_wall - cpu_ns) / 1e6, 3),
                    remainder_computing_ms=round(remainder_cpu / 1e6, 3),
                    remainder_waiting_ms=round(
                        max(0, thread_wall - component_wall - remainder_cpu) / 1e6, 3
                    ),
                    remainder_ms=round(max(0, wall_ns - accounted) / 1e6, 3),
                    rows_fetched=self._rows[stage],
                )
            )
        result = dict(
            schema_version=1,
            unfinished=self._unfinished,
            timer_scope_complete=self._unfinished is None,
            elapsed_ms=round((self._stop - self._start) / 1e6, 3),
            wall_started_at=self._wall_start.isoformat(),
            failures=list(self._failures),
            event_markers=[
                dict(at_ms=round((point - self._start) / 1e6, 3), thread=thread, event=name)
                for point, thread, name in self._event_marks
            ],
            wakes=[
                dict(
                    at_ms=round((point - self._start) / 1e6, 3),
                    thread=thread,
                    owner=owner,
                    cause=cause,
                )
                for point, thread, owner, cause in self._wait_wakes
            ],
            fact_acquisitions=dict(self._fact_acquisitions),
            computing_ms=round((self._cpu_stop - self._cpu_start) / 1e6, 3),
            waiting_lower_bound_ms=round(
                max(0, self._stop - self._start - self._cpu_stop + self._cpu_start) / 1e6, 3
            ),
            cpu_attribution=(
                "Stage computing/waiting sum per-thread interval unions and may exceed elapsed "
                "wall time when threads overlap. Windows interpolate process CPU; elapsed minus "
                "process CPU is only a waiting lower bound, never a complete wait attribution. "
                "Child CPU is excluded; child transport remains wall time."
            ),
            markers_computing_ms={
                name: round((value - self._cpu_start) / 1e6, 3)
                for name, value in sorted(self._cpu_marks.items())
            },
            markers_ms={
                name: round((value - self._start) / 1e6, 3)
                for name, value in sorted(self._marks.items())
            },
            stages=stages,
            calls=[
                dict(stage=s, kind=k, boundary=b, calls=n)
                for (s, k, b), n in sorted(self._calls.items())
            ],
            stage_callers=[
                dict(stage=s, source_sites=sites, calls=n)
                for (s, sites), n in sorted(self._stage_sites.items())
            ],
            statements=[
                dict(
                    stage=s,
                    statement_sha256=d,
                    executions=n,
                    source_sites=self._statement_sites.get((s, d), []),
                    statement_ms=round(self._statement_time[(s, d)] / 1e6, 3),
                    rows_fetched=self._statement_rows[(s, d)],
                )
                for (s, d), n in sorted(self._statements.items())
            ],
        )
        if self._capture_statement_callsites:
            result["statement_callsites"] = [
                dict(stage=stage, statement_sha256=digest, source_sites=sites, executions=count)
                for (stage, digest, sites), count in sorted(self._statement_callsites.items())
            ]
        result["storage_check_coverage"] = {
            "visits": sorted(
                {watch.label for watch in self._watches.values() if watch.kind == "storage_visit"}
            ),
            "checks": sorted(
                self._statement_check_labels
                | {watch.label for watch in self._watches.values() if watch.kind == "storage_check"}
            ),
            "scope": "SQL executions inside registered checks; closed native transaction/read visits",
        }
        if include_timeline:
            # Explicit live diagnostics can join durable milestones afterwards.
            # Retain only fixed labels, offsets and counts, never arguments/SQL.
            result["timeline"] = dict(
                intervals_ns=[
                    (low - self._start, high - self._start, stage, kind, parents)
                    for low, high, stage, kind, parents in self._intervals
                ],
                rows_ns=[(point - self._start, count) for point, count in self._row_receipts],
                markers_ns={name: value - self._start for name, value in self._marks.items()},
                statements_ns=[
                    (low - self._start, high - self._start, stage, digest)
                    for low, high, stage, digest in self._statement_intervals
                ],
                executions_ns=[
                    (point - self._start, stage, digest)
                    for point, stage, digest in self._execution_receipts
                ],
                thread_executions_ns=[
                    (point - self._start, thread, stage, digest)
                    for point, thread, stage, digest in self._thread_executions
                ],
                thread_statements_ns=[
                    (low - self._start, high - self._start, thread, stage, digest, label)
                    for low, high, thread, stage, digest, label in self._thread_statements
                ],
                storage_visits_ns=[
                    (low - self._start, high - self._start, thread, label, failed)
                    for low, high, thread, label, failed in self._storage_visit_receipts
                ],
                storage_check_executions_ns=[
                    (point - self._start, stage, digest, checks, reasons)
                    for point, stage, digest, checks, reasons in self._storage_check_executions
                ],
            )
        return result

    def windows(self, milestones):
        """Partition the entire run, including gaps outside watched functions.

        Canonical event timestamps are millisecond-resolution wall timestamps;
        transport/completion markers use the monotonic clock. Components are
        clipped to each window; fetched rows belong to their completed fetch.
        """
        self.snapshot()  # Require a complete, bounded run.
        names = {
            "kernel.conversation.turn.accepted": "accepted",
            "kernel.conversation.turn.dispatch_started": "dispatch",
            "kernel.job.created": "job_created",
            "kernel.move.created": "move_created",
            "kernel.conversation.turn.context_selected": "context_selected",
            "kernel.agent.move.model_inference.intent_recorded": "model_claim",
            "kernel.model.invocation.completed": "model_result",
            "kernel.context.generation.used": "result_used",
            "kernel.agent_tool.invocation.dispatch_started": "tool_dispatch",
            "kernel.agent_tool.invocation.settled": "tool_settled",
        }
        preparation = "send_preparation_started" in self._marks
        points = [(self._start, "send_preparation_started" if preparation else "request_received")]
        seen = set()
        for event in milestones:
            name = (
                "job_terminal"
                if event.get("job_terminal") is True
                and event["event_type"] == "kernel.job.state_changed"
                else names.get(event["event_type"])
            )
            if name is not None and name not in seen:
                delta = datetime.fromisoformat(event["created_at"]) - self._wall_start
                point = self._start + int(delta.total_seconds() * 1e9)
                points.append((min(self._stop, max(self._start, point)), name))
                seen.add(name)
        points.extend(
            (value, name)
            for name, value in self._marks.items()
            if name in {"provider_request_sent", "classifier_request_sent", "turn_completed"}
            or preparation
            and name in {"send_preparation_completed", "request_received"}
        )
        points.append((self._stop, "finished"))
        points.sort()
        samples = sorted(self._cpu_samples)
        stamps = [point for point, _ in samples]

        def cpu_at(point):
            index = bisect_left(stamps, point)
            if index == 0:
                return samples[0][1]
            if index == len(samples):
                return samples[-1][1]
            (low, before), (high, after) = samples[index - 1 : index + 1]
            return before + (after - before) * (point - low) / max(1, high - low)

        rows = []
        for (start, name), (stop, next_name) in zip(points, points[1:], strict=False):
            groups = {"statement": [], "decode": [], "child": [], "network": []}
            for low, high, _, kind, _ in self._intervals:
                kind = "statement" if kind == "cursor_next" else kind
                if kind in groups and high > start and low < stop:
                    groups[kind].append((max(low, start), min(high, stop)))
            accounted = _duration([span for spans in groups.values() for span in spans])
            cpu_ns = max(0, cpu_at(stop) - cpu_at(start))
            rows.append(
                dict(
                    stage=name + "_to_" + next_name,
                    wall_ms=round((stop - start) / 1e6, 3),
                    computing_ms=round(cpu_ns / 1e6, 3),
                    waiting_lower_bound_ms=round(max(0, stop - start - cpu_ns) / 1e6, 3),
                    **{
                        kind + "_ms": round(_duration(spans) / 1e6, 3)
                        for kind, spans in groups.items()
                    },
                    remainder_ms=round(max(0, stop - start - accounted) / 1e6, 3),
                    rows_fetched=sum(n for point, n in self._row_receipts if start < point <= stop),
                )
            )
        return rows

    def tool_cycles(self, milestones):
        """All dispatches and settlements, without invocation ids or arguments."""
        self.snapshot()
        names = {
            "kernel.agent_tool.invocation.dispatch_started": "tool_dispatch",
            "kernel.agent_tool.invocation.settled": "tool_settled",
        }
        points = [(point, thread, name) for point, thread, name in self._event_marks]
        for event in milestones:
            name = names.get(event["event_type"])
            if name:
                delta = datetime.fromisoformat(event["created_at"]) - self._wall_start
                points.append((self._start + int(delta.total_seconds() * 1e9), None, name))
        return [
            dict(at_ms=round((point - self._start) / 1e6, 3), thread=thread, event=name)
            for point, thread, name in sorted(points, key=lambda value: value[0])
        ]

    def approval_waits(self):
        """Per-thread executions between delivery and the synthetic decision."""
        requested, waits = None, []
        for point, thread, name in self._event_marks:
            if name == "approval_requested":
                requested = (point, thread)
            elif name == "approval_submitted" and requested is not None:
                start, owner = requested
                counts = Counter(t for at, t, *_ in self._thread_executions if start <= at < point)
                waits.append(
                    dict(
                        wall_ms=(point - start) / 1e6,
                        waiting_thread=owner,
                        executions_by_thread=dict(counts),
                        waiting_thread_executions=counts[owner],
                    )
                )
                requested = None
        return waits


def retained_mcp_modules():
    """One diagnostic discovery, including private modules absent from sys.modules.

    Private runtime owners retain these module objects between callbacks. No
    plugin is imported or invoked, and no discovery runs during the sample.
    """
    return tuple(
        module
        for module in gc.get_objects()
        if issubclass(type(module), ModuleType)
        and str(ModuleType.__getattribute__(module, "__dict__").get("__file__", "")).endswith(
            "/branespace_mcp_http.py"
        )
    )
