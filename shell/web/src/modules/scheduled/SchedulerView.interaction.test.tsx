import { render } from "solid-js/web";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { ScheduledTask, SchedulerSnapshot } from "../../contracts/agents/scheduling";
import { SchedulerView } from "./SchedulerView";
import { parseSnapshot } from "../../bridge/operational/schedulingClient";

const id = "00000001-1111-4111-8111-111111111111";
const profile = { id: "preset_" + "a".repeat(32), revision: "rev_" + "b".repeat(32), label: "Basic test", family: "ordinary" as const };
let dispose: (() => void) | undefined;
beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);
});
afterEach(() => { dispose?.(); document.body.innerHTML = ""; vi.unstubAllGlobals(); vi.restoreAllMocks(); });
function button(label: string) {
  const element = [...document.querySelectorAll<HTMLButtonElement>("button")].find(b => b.textContent?.trim() === label || b.getAttribute("aria-label") === label);
  if (!element) throw new Error(`Missing button ${label}`);
  return element;
}
function task(): ScheduledTask {
  return { schedule_id: id, definition_id: id, revision: 2, state: "paused", requires_review: false, next_at: "2026-10-10T09:00:00Z", conversation_id: null, reason: null,
    definition: { title: "Morning report", provider_id: "fixture.scheduler", conversation_mode: "reuse", family: "ordinary",
      rule: { frequency: "daily", timezone: "Europe/Warsaw", hour: 9, minute: 0, weekday: 0, monthday: 1, once_at: "" },
      submission: { preset_id: profile.id, preset_revision: profile.revision, goal: [{ type: "text", text: "Check updates." }] } },
    occurrences: [{ occurrence_id: id, definition_id: id, revision: 3, due_at: "2026-10-03T07:00:00Z", state: "completed", session_id: id, turn_id: id, reason: null, conversation_deleted: false, historical: false }],
  };
}
async function mount(tasks: ScheduledTask[] = []) {
  const value: SchedulerSnapshot = { tasks, providers: [{ provider_id: "fixture.scheduler", plugin_id: "fixture.scheduler", conversation_mode: "new" }], error: null };
  const operations = { snapshot: vi.fn(async () => value), profiles: vi.fn(async () => [profile]), save: vi.fn(async () => value), control: vi.fn(async () => value) };
  const open = vi.fn(), host = document.createElement("div"); document.body.append(host);
  dispose = render(() => <SchedulerView operations={operations} onOpenConversation={open} />, host);
  await vi.waitFor(() => expect(button("New task").disabled).toBe(false));
  return { operations, open, host };
}
test("editing a paused task retains pause, exact profile and conversation preference", async () => {
  const f = await mount([task()]);
  document.querySelector<HTMLButtonElement>(".scheduled__list-item")!.click();
  button("Edit").click();
  await vi.waitFor(() => expect(button("Save changes").disabled).toBe(false));
  button("Save changes").click();
  await vi.waitFor(() => expect(f.operations.save).toHaveBeenCalledOnce());
  expect(f.operations.save.mock.calls[0]).toEqual([expect.objectContaining({ active: false, expected_revision: 2, definition: expect.objectContaining({ conversation_mode: "reuse", submission: expect.objectContaining({ preset_id: profile.id, preset_revision: profile.revision }) }) }), expect.any(AbortSignal)]);
});
test("history opens the existing conversation and creation requires instructions and profile", async () => {
  const f = await mount([task()]);
  document.querySelector<HTMLButtonElement>(".scheduled__list-item")!.click();
  button("Open conversation").click();
  expect(f.open).toHaveBeenCalledWith(id, "Morning report");
  button("New task").click();
  expect(button("Create task").disabled).toBe(true);
  expect(document.querySelector('[aria-label="Conversations"]')?.textContent).toContain("New conversation for each run");
  button("Cancel").click();
  expect(f.operations.save).not.toHaveBeenCalled();
});
test("unavailable scheduler disables creation and exposes recovery in Modules", async () => {
  const f = await mount();
  f.operations.snapshot.mockResolvedValue({ tasks: [], providers: [], error: null });
  button("Refresh scheduled tasks").click();
  await vi.waitFor(() => expect(button("New task").disabled).toBe(true));
  expect(f.host.textContent).toContain("Install and activate a scheduling plugin");
});
test("next run and history use the task's time zone rather than the browser's zone", async () => {
  const scheduled = task();
  scheduled.state = "active";
  scheduled.definition.rule.timezone = "Pacific/Honolulu";
  const f = await mount([scheduled]);
  const expected = (value: string) => new Date(value).toLocaleString([], { dateStyle: "medium", timeStyle: "short", timeZone: "Pacific/Honolulu" });
  const row = document.querySelector<HTMLButtonElement>(".scheduled__list-item")!;
  expect(row.textContent).toContain(expected(scheduled.next_at!));
  row.click();
  expect(f.host.querySelector(".scheduled__next")?.textContent).toBe(`Next run ${expected(scheduled.next_at!)} · Pacific/Honolulu`);
  expect(f.host.querySelector("time")?.textContent).toBe(expected(scheduled.occurrences[0]!.due_at));
});

test("deleted conversation history keeps its outcome without an unavailable link", async () => {
  const scheduled = task();
  scheduled.occurrences[0]!.conversation_deleted = true;
  const f = await mount([scheduled]);
  document.querySelector<HTMLButtonElement>(".scheduled__list-item")!.click();
  expect(f.host.querySelector(".scheduled__history")?.textContent).toContain("Completed");
  expect(f.host.querySelector(".scheduled__history")?.textContent).toContain("Conversation deleted");
  expect([...f.host.querySelectorAll("button")].some(b => b.textContent?.includes("Open conversation"))).toBe(false);
  expect(f.open).not.toHaveBeenCalled();
});

test("restored tasks wait for an explicit resume and historical claims do not disable editing", async () => {
  const scheduled = task();
  scheduled.state = "active"; scheduled.requires_review = true;
  scheduled.occurrences[0]!.historical = true;
  scheduled.occurrences[0]!.state = "claimed";
  const f = await mount([scheduled]);
  document.querySelector<HTMLButtonElement>(".scheduled__list-item")!.click();
  expect(f.host.textContent).toContain("Review after restore");
  expect(f.host.textContent).toContain("Earlier runs will not be repeated");
  expect(f.host.textContent).toContain("Before restore · Starting");
  expect(f.host.querySelector(".scheduled__next")?.textContent).not.toContain("Next run");
  expect(button("Edit").disabled).toBe(false);
  expect(f.operations.control).not.toHaveBeenCalled();
  button("Resume future runs").click();
  await vi.waitFor(() => expect(f.operations.control).toHaveBeenCalledOnce());
  expect(f.operations.control.mock.calls[0]).toEqual([scheduled, "resume", expect.any(AbortSignal)]);
});

test("the scheduling client refuses absent or malformed recovery flags", () => {
  const value = { tasks: [task()], providers: [], error: null };
  expect(parseSnapshot(value)).toEqual(value);
  for (const invalid of [undefined, null, "false"]) {
    expect(() => parseSnapshot({ ...value, tasks: [{ ...task(), requires_review: invalid }] })).toThrow();
    const changed = { ...task(), occurrences: [{ ...task().occurrences[0], historical: invalid }] };
    expect(() => parseSnapshot({ ...value, tasks: [changed] })).toThrow();
  }
});
