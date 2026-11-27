import { render } from "solid-js/web";
import { expect, test, vi } from "vitest";
import type { RecordPreparationStatus } from "../../../../contracts/plugins/recordPreparation";
import { DatabasePreparation } from "./DatabasePreparation";

test("shows measured progress and requires a new click and receipt to resume after a safe stop", async () => {
  vi.useFakeTimers();
  const host = document.createElement("div");
  document.body.append(host);
  let value: RecordPreparationStatus = {
    requestId: "request", phase: "preparing", completed: 3, total: 8, attemptId: "attempt", resumeId: null, stopRequested: false,
  };
  const monitor = {
    read: vi.fn(async () => value),
    stop: vi.fn(async () => (value = { ...value, stopRequested: true })),
    resume: vi.fn(async () => (value = { ...value, phase: "checking", completed: null, total: null, stopRequested: false, attemptId: "second-attempt", resumeId: null })),
  };
  const dispose = render(() => <DatabasePreparation monitor={monitor} />, host);
  const button = (text: string) => [...host.querySelectorAll("button")].find((item) => item.textContent === text);
  try {
    await vi.advanceTimersByTimeAsync(0);
    expect(host.textContent).toContain("3 of 8 preparation steps");
    expect(host.querySelector('[role="progressbar"]')?.getAttribute("aria-valuenow")).toBe("3");
    button("Stop update")!.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(monitor.stop).toHaveBeenCalledExactlyOnceWith("attempt");
    expect(host.textContent).toContain("Finishing the current database step before stopping");
    expect(button("Stop update")?.disabled).toBe(true);
    value = { ...value, phase: "stopped", attemptId: null, resumeId: "resume" };
    await vi.advanceTimersByTimeAsync(4_000);
    expect(button("Resume update")).toBeDefined();
    expect(monitor.resume).not.toHaveBeenCalled();
    button("Resume update")!.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(monitor.resume).toHaveBeenCalledExactlyOnceWith("resume");
    expect(host.querySelector('[role="progressbar"]')).toBeNull();
  } finally {
    dispose();
    host.remove();
    vi.useRealTimers();
  }
});

test.each([
  ["storage_unavailable", "database is busy or unavailable"],
  ["approval_changed", "plugin release or database changed"],
  ["schema_unverified", "could not verify the database structure"],
] as const)("explains what to do for %s and waits for a decision", async (reason, description) => {
  const host = document.createElement("div");
  const value: RecordPreparationStatus = { requestId: "request", phase: "failed", reason, completed: 2, total: 8,
    attemptId: null, resumeId: "next", stopRequested: false };
  const monitor = { read: vi.fn(async () => value), stop: vi.fn(), resume: vi.fn() };
  const dispose = render(() => <DatabasePreparation monitor={monitor} />, host);
  try {
    await vi.waitFor(() => expect(host.textContent).toContain(description));
    expect(host.textContent).toContain("Resume update");
    expect(monitor.resume).not.toHaveBeenCalled();
  } finally { dispose(); }
});

test("shows completion and stops polling a terminal receipt", async () => {
  vi.useFakeTimers();
  const host = document.createElement("div");
  const value: RecordPreparationStatus = { requestId: "request", phase: "completed", completed: 8, total: 8,
    attemptId: null, resumeId: null, stopRequested: false };
  const monitor = { read: vi.fn(async () => value), stop: vi.fn(), resume: vi.fn() };
  const dispose = render(() => <DatabasePreparation monitor={monitor} />, host);
  try {
    await vi.advanceTimersByTimeAsync(12_000);
    expect(host.textContent).toContain("Database preparation complete.");
    expect(monitor.read).toHaveBeenCalledOnce();
    expect(host.querySelector("button")).toBeNull();
  } finally { dispose(); vi.useRealTimers(); }
});
