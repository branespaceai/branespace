import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { OperationalActionResult, OperationalFailure, OperationalFailureOperations, OperationalStatusSnapshot } from "../../bridge/operational/types";
import { OperationalStatus } from "./OperationalStatus";

const disposers: Array<() => void> = [];
const failure: OperationalFailure = {
  id: "failure-1", revision: 1, status: "unresolved", pluginId: "ai.branespace.relevance.local",
  operation: "Message indexing", scopeLabel: "Messages", title: "Related items unavailable",
  detail: "Indexing could not start. You can continue chatting.",
  firstObservedAt: "2026-09-17T08:00:00Z", lastObservedAt: "2026-09-17T08:01:00Z",
  pendingRecovery: null,
  actions: [{ id: "retry", kind: "command", label: "Retry indexing", available: true, unavailableReason: null },
    { id: "disable", kind: "plugin", label: "Disable plugin…", available: true, unavailableReason: null }],
};

function snapshot(failures: readonly OperationalFailure[] = [failure], count = failures.length): OperationalStatusSnapshot {
  return { failures, mode: count === 0 ? "normal" : "alternate", unresolvedCount: count,
    observedAt: "2026-09-17T08:02:00Z", nextCursor: null };
}

function operations(initial = snapshot()) {
  return {
    readOperationalStatus: vi.fn().mockResolvedValue(initial),
    readOperationalFailureHistory: vi.fn().mockResolvedValue({ items: [{ id: "event-1",
      timestamp: "2026-09-17T08:00:00Z", kind: "observed", detail: "Indexing could not start." }], nextCursor: null }),
    requestOperationalRecovery: vi.fn().mockResolvedValue({ failure, resolved: false, resolutionEventId: null, detail: "Indexing remains unavailable." }),
  } satisfies OperationalFailureOperations;
}

function mount(current = operations()) {
  const host = document.createElement("div");
  document.body.append(host);
  const navigate = vi.fn();
  const [authority, setAuthority] = createSignal<OperationalFailureOperations | undefined>(current);
  disposers.push(render(() => <OperationalStatus operations={authority()} onOpenPlugin={navigate}>
    {(status) => <button aria-label={`Operational status: ${status.label}`} onClick={status.open}>Open status</button>}
  </OperationalStatus>, host));
  return { host: document.body, current, navigate, setAuthority };
}

function button(host: ParentNode, label: string): HTMLButtonElement {
  const found = [...host.querySelectorAll("button")].find((item) => item.textContent?.trim() === label || item.getAttribute("aria-label") === label);
  if (!(found instanceof HTMLButtonElement)) throw new Error(`Missing button: ${label}`);
  return found;
}

function historyDialog(host: ParentNode) {
  return host.querySelector<HTMLElement>(".operational-history-dialog");
}

async function ready(host: ParentNode, label = "Operational status: Alternate · 1") {
  await vi.waitFor(() => expect(button(host, label)).toBeDefined());
  button(host, label).focus();
  button(host, label).click();
  await vi.waitFor(() => expect(host.querySelector('[role="dialog"][data-expanded]')).not.toBeNull());
}

describe("global operational status", () => {
  afterEach(() => {
    disposers.splice(0).forEach((dispose) => dispose());
    document.body.replaceChildren();
    vi.useRealTimers();
  });

  test("rebuilding an uncertain index requires explicit confirmation and warns about repeated usage", async () => {
    const current = operations(snapshot([{ ...failure, status: "outcome_unknown", actions: [{
      id: "rebuild_index", kind: "command", label: "Discard unfinished index and rebuild…",
      available: true, unavailableReason: null,
    }] }]));
    const { host } = mount(current);
    await ready(host);
    button(host, "Discard unfinished index and rebuild…").click();
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
    expect(host.textContent).toContain("Rebuilding may repeat an embedding request");
    expect(host.textContent).toContain("failed attempt stays in history");
    button(host, "Cancel").click();
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
    button(host, "Discard unfinished index and rebuild…").click();
    button(host, "Discard unfinished index and rebuild").click();
    await vi.waitFor(() => expect(current.requestOperationalRecovery).toHaveBeenCalledOnce());
    expect(current.requestOperationalRecovery).toHaveBeenCalledWith(expect.objectContaining({
      failureId: failure.id, actionId: "rebuild_index", expectedRevision: failure.revision,
    }));
  });

  test("reads history into its own dialog and continues without dispatching recovery; restores focus to each opener", async () => {
    const { host, current } = mount();
    await ready(host);
    expect(host.textContent).toContain("First observed");
    expect(host.textContent).toContain("Last changed");
    expect(historyDialog(host)).toBeNull();
    button(host, "View history").focus();
    button(host, "View history").click();
    await vi.waitFor(() => expect(current.readOperationalFailureHistory).toHaveBeenCalledOnce());
    await vi.waitFor(() => expect(historyDialog(host)?.querySelector("ol")?.textContent).toContain("Indexing could not start."));
    expect(historyDialog(host)?.textContent).toContain(failure.title);
    expect(host.querySelector(".operational-table .operational-history")).toBeNull();
    button(historyDialog(host)!, "Close history").click();
    await vi.waitFor(() => expect(historyDialog(host)).toBeNull());
    await vi.waitFor(() => expect(document.activeElement).toBe(button(host, "View history")));
    button(host, "Continue").click();
    await vi.waitFor(() => expect(host.querySelector('[role="dialog"]')).toBeNull());
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
    await vi.waitFor(() => expect(document.activeElement).toBe(button(host, "Operational status: Alternate · 1")));
  });

  test("closing the status window also closes history, so reopening starts at the table", async () => {
    const { host } = mount();
    await ready(host);
    button(host, "View history").click();
    await vi.waitFor(() => expect(historyDialog(host)).not.toBeNull());
    button(host, "Continue").click();
    await vi.waitFor(() => expect(host.querySelector('[role="dialog"]')).toBeNull());
    await ready(host);
    expect(historyDialog(host)).toBeNull();
  });

  test("copies the history shown as plain text and says when the clipboard refuses", async () => {
    const writeText = vi.fn<(text: string) => Promise<void>>().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    const { host, current } = mount();
    await ready(host);
    button(host, "View history").click();
    await vi.waitFor(() => expect(button(host, "Copy history").disabled).toBe(false));
    button(host, "Copy history").click();
    await vi.waitFor(() => expect(historyDialog(host)?.querySelector('[role="status"]')?.textContent).toBe("History copied."));
    expect(writeText).toHaveBeenCalledExactlyOnceWith(`${failure.title}\n${failure.pluginId} · ${failure.operation}\n\n2026-09-17T08:00:00Z  Indexing could not start.`);
    writeText.mockRejectedValueOnce(new Error("synthetic private browser failure"));
    button(host, "Copy history").click();
    await vi.waitFor(() => expect(historyDialog(host)?.textContent).toContain("Could not copy."));
    expect(historyDialog(host)?.textContent).not.toContain("synthetic private");
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
  });

  test("says so when copied history is one page of a longer history", async () => {
    const writeText = vi.fn<(text: string) => Promise<void>>().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    const current = operations();
    current.readOperationalFailureHistory.mockResolvedValue({ items: [{ id: "event-1",
      timestamp: "2026-09-17T08:00:00Z", kind: "observed", detail: "Indexing could not start." }], nextCursor: "older" });
    const { host } = mount(current);
    await ready(host);
    button(host, "View history").click();
    await vi.waitFor(() => expect(button(host, "Copy history").disabled).toBe(false));
    button(host, "Copy history").click();
    await vi.waitFor(() => expect(writeText).toHaveBeenCalledOnce());
    expect(writeText.mock.lastCall![0].endsWith("\n\nThis is one page of a longer history.")).toBe(true);
  });

  test("shows a data table and dismisses an exact warning locally without clearing its status", async () => {
    const { host, current } = mount();
    await ready(host);
    const table = host.querySelector('table[aria-label="Operational warnings"]');
    expect([...table!.querySelectorAll("thead th")].map(cell => cell.textContent)).toEqual(["Issue", "Source", "State", "Last changed", "Actions"]);
    const retry = button(table!, "Retry indexing");
    expect(retry.textContent).toBe("");
    expect(retry.querySelector('svg[aria-hidden="true"]')).not.toBeNull();
    retry.focus();
    await vi.waitFor(() => expect(document.getElementById(retry.getAttribute("aria-describedby") ?? "")?.textContent)
      .toBe("Retry indexing: Request recovery for this issue."));
    button(host, `Dismiss warning: ${failure.title}`).click();
    expect(host.querySelector("[data-operational-failure]")).toBeNull();
    expect(host.textContent).toContain("They remain unresolved");
    expect(button(host, "Operational status: Alternate · 1")).toBeDefined();
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
    expect(current.readOperationalFailureHistory).not.toHaveBeenCalled();
    button(host, "Continue").click();
    await ready(host);
    expect(host.querySelector("[data-operational-failure]")).toBeNull();
    button(host, "Show dismissed").click();
    expect(host.querySelector('[data-operational-failure][data-dismissed="true"]')).not.toBeNull();
    button(host, `Restore warning: ${failure.title}`).click();
    expect(host.querySelector('[data-operational-failure][data-dismissed="true"]')).toBeNull();
    expect(host.querySelector("[data-operational-failure]")).not.toBeNull();
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
  });

  test("a stale warning can be dismissed while recovery remains unavailable", async () => {
    const { host, current } = mount();
    await ready(host);
    current.readOperationalStatus.mockRejectedValue(new Error("offline"));
    button(host, "Refresh status").click();
    await vi.waitFor(() => expect(button(host, "Operational status: Status unavailable")).toBeDefined());
    expect(button(host, "Retry indexing").disabled).toBe(true);
    expect(button(host, `Dismiss warning: ${failure.title}`).disabled).toBe(false);
    button(host, `Dismiss warning: ${failure.title}`).click();
    expect(host.querySelector("[data-operational-failure]")).toBeNull();
    expect(button(host, "Operational status: Status unavailable")).toBeDefined();
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
  });

  test("dismissal survives renewed operations while a newer warning revision reappears", async () => {
    const { host, current, setAuthority } = mount();
    await ready(host);
    button(host, `Dismiss warning: ${failure.title}`).click();
    const renewed = operations();
    setAuthority(renewed);
    await vi.waitFor(() => expect(renewed.readOperationalStatus).toHaveBeenCalledOnce());
    expect(host.querySelector("[data-operational-failure]")).toBeNull();
    renewed.readOperationalStatus.mockResolvedValue(snapshot([{ ...failure, revision: 2, title: "Updated warning" }]));
    button(host, "Refresh status").click();
    await vi.waitFor(() => expect(host.querySelector("[data-operational-failure]")?.textContent).toContain("Updated warning"));
    expect(button(host, "Operational status: Alternate · 1")).toBeDefined();
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
    expect(renewed.requestOperationalRecovery).not.toHaveBeenCalled();
  });

  test("renewed operations cancel an unfinished dismiss-all read without hiding warnings", async () => {
    const { host, current, setAuthority } = mount();
    await ready(host);
    let complete!: (value: OperationalStatusSnapshot) => void;
    current.readOperationalStatus.mockImplementationOnce(() => new Promise(resolve => { complete = resolve; }));
    button(host, "Dismiss all").click();
    expect(button(host, "Reading warnings…").disabled).toBe(true);
    const requestSignal = current.readOperationalStatus.mock.calls.at(-1)?.[1] as AbortSignal;
    const renewed = operations();
    setAuthority(renewed);
    await vi.waitFor(() => expect(renewed.readOperationalStatus).toHaveBeenCalledOnce());
    expect(requestSignal.aborted).toBe(true);
    complete(snapshot());
    await Promise.resolve();
    expect(() => button(host, "Dismiss warnings")).toThrow();
    expect(host.querySelector("[data-operational-failure]")).not.toBeNull();
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
  });

  test("dismiss all reads every page and requires confirmation without dispatching recovery", async () => {
    const second = { ...failure, id: "failure-2", title: "Second warning" };
    const firstPage = { ...snapshot([failure], 2), nextCursor: "second" };
    const current = operations(firstPage);
    const { host } = mount(current);
    await ready(host, "Operational status: Alternate · 2");
    current.readOperationalStatus.mockImplementation(async (after?: string) => after === "second" ? snapshot([second], 2) : firstPage);
    button(host, "Dismiss all").click();
    await vi.waitFor(() => expect(button(host, "Dismiss warnings")).toBeDefined());
    expect(current.readOperationalStatus).toHaveBeenLastCalledWith("second", expect.any(AbortSignal));
    expect(host.textContent).toContain("Hide 2 warnings in this tab until it is reloaded");
    expect(host.textContent).toContain("No operation will be retried");
    expect(host.querySelector("[data-operational-failure]")).not.toBeNull();
    button(host, "Cancel").click();
    expect(host.querySelector("[data-operational-failure]")).not.toBeNull();
    button(host, "Dismiss all").click();
    await vi.waitFor(() => expect(button(host, "Dismiss warnings")).toBeDefined());
    button(host, "Dismiss warnings").click();
    expect(host.querySelector("[data-operational-failure]")).toBeNull();
    button(host, "More failures").click();
    await vi.waitFor(() => expect(button(host, "First page")).toBeDefined());
    expect(host.querySelector("[data-operational-failure]")).toBeNull();
    button(host, "Show dismissed").click();
    expect(host.querySelector('[data-operational-failure="failure-2"]')).not.toBeNull();
    expect(button(host, "Operational status: Alternate · 2")).toBeDefined();
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
  });

  test("a failed later page leaves all warnings visible and never confirms dismiss all", async () => {
    const firstPage = { ...snapshot([failure], 2), nextCursor: "second" };
    const current = operations(firstPage);
    const { host } = mount(current);
    await ready(host, "Operational status: Alternate · 2");
    current.readOperationalStatus.mockImplementation(async (after?: string) => {
      if (after === "second") throw new Error("private backend detail");
      return firstPage;
    });
    button(host, "Dismiss all").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Nothing was dismissed"));
    expect(() => button(host, "Dismiss warnings")).toThrow();
    expect(host.querySelector("[data-operational-failure]")).not.toBeNull();
    expect(host.textContent).not.toContain("private backend detail");
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
  });

  test("new and changed warnings remain visible when an earlier dismiss-all review is confirmed", async () => {
    const { host, current } = mount();
    await ready(host);
    button(host, "Dismiss all").click();
    await vi.waitFor(() => expect(button(host, "Dismiss warnings")).toBeDefined());
    current.readOperationalStatus.mockResolvedValue(snapshot([
      { ...failure, revision: 2, title: "Updated warning" },
      { ...failure, id: "failure-2", title: "New warning" },
    ]));
    window.dispatchEvent(new Event("focus"));
    await vi.waitFor(() => expect(host.textContent).toContain("Updated warning"));
    button(host, "Dismiss warnings").click();
    expect(host.querySelectorAll("[data-operational-failure]")).toHaveLength(2);
    expect(button(host, "Operational status: Alternate · 2")).toBeDefined();
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
  });

  test("dismiss-all also hides an older displayed revision while later changes reappear", async () => {
    const { host, current } = mount();
    await ready(host);
    current.readOperationalStatus.mockResolvedValue(snapshot([{ ...failure, revision: 2 }]));
    button(host, "Dismiss all").click();
    await vi.waitFor(() => expect(button(host, "Dismiss warnings")).toBeDefined());
    button(host, "Dismiss warnings").click();
    expect(host.querySelector("[data-operational-failure]")).toBeNull();
    button(host, "Refresh status").click();
    await vi.waitFor(() => expect(button(host, "Refresh status").disabled).toBe(false));
    expect(host.querySelector("[data-operational-failure]")).toBeNull();
    current.readOperationalStatus.mockResolvedValue(snapshot([{ ...failure, revision: 3, title: "Newer warning" }]));
    button(host, "Refresh status").click();
    await vi.waitFor(() => expect(host.querySelector("[data-operational-failure]")?.textContent).toContain("Newer warning"));
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
  });

  test("failed reads show unavailable with the last list, never Normal, and no raw diagnostic", async () => {
    const { host, current } = mount();
    await ready(host);
    current.readOperationalStatus.mockRejectedValue(new Error("secret-canary-provider-stack"));
    button(host, "Refresh status").click();
    await vi.waitFor(() => expect(button(host, "Operational status: Status unavailable")).toBeDefined());
    expect(host.textContent).toContain("stale");
    expect(host.textContent).toContain(failure.title);
    expect(host.textContent).not.toContain("secret-canary");
    expect(button(host, "Retry indexing").disabled).toBe(true);
  });

  test("failed first read cannot imply healthy empty state", async () => {
    const current = operations();
    current.readOperationalStatus.mockRejectedValue(new Error("unavailable"));
    const { host } = mount(current);
    await ready(host, "Operational status: Status unavailable");
    expect(host.querySelector(".br-dialog-window__description")?.textContent)
      .toBe("Current status could not be confirmed.");
  });

  test("duplicate clicks dispatch once and only proved resolution produces one toast", async () => {
    const current = operations();
    let complete!: (result: OperationalActionResult) => void;
    current.requestOperationalRecovery.mockImplementation(() => new Promise((resolve) => { complete = resolve; }));
    const { host } = mount(current);
    await ready(host);
    const retry = button(host, "Retry indexing");
    retry.click(); retry.click();
    expect(current.requestOperationalRecovery).toHaveBeenCalledOnce();
    expect(current.requestOperationalRecovery.mock.calls[0]?.[0]).toMatchObject({ failureId: failure.id, expectedRevision: 1, actionId: "retry" });
    expect(host.querySelector(".operational-toast")).toBeNull();
    current.readOperationalStatus.mockResolvedValue(snapshot([]));
    complete({ failure: { ...failure, status: "resolved", revision: 2 }, resolved: true,
      resolutionEventId: "resolution-1", detail: "Related-item indexing restored." });
    await vi.waitFor(() => expect(button(host, "Operational status: Normal")).toBeDefined());
    expect(host.querySelectorAll(".operational-toast")).toHaveLength(1);
    expect(host.querySelector('[role="dialog"] .operational-toast')).not.toBeNull();
    expect(host.querySelector("[data-operational-failure]")).toBeNull();
    button(host, "Dismiss recovery notification").click();
    button(host, "Continue").click();
    await ready(host, "Operational status: Normal");
    expect(host.querySelector(".operational-toast")).toBeNull();
  });

  test("failed recovery keeps the row and an ambiguous response cannot be repeated", async () => {
    const { host, current } = mount();
    await ready(host);
    button(host, "Retry indexing").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Indexing remains unavailable."));
    expect(host.querySelectorAll("[data-operational-failure]")).toHaveLength(1);
    expect(host.querySelector(".operational-toast")).toBeNull();
    current.requestOperationalRecovery.mockRejectedValue(new Error("network timeout"));
    button(host, "Retry indexing").click();
    await vi.waitFor(() => expect(host.textContent).toContain("It will not be repeated."));
    expect(button(host, "Retry indexing").disabled).toBe(true);
    button(host, "Continue").click();
    await ready(host);
    button(host, "Retry indexing").click();
    expect(current.requestOperationalRecovery).toHaveBeenCalledTimes(2);
  });

  test("Disable plugin navigates to the exact existing lifecycle flow without an effect", async () => {
    const { host, current, navigate } = mount();
    await ready(host);
    button(host, "Disable plugin…").click();
    await vi.waitFor(() => expect(navigate).toHaveBeenCalledWith(failure.pluginId, "plugin"));
    expect(host.querySelector('[role="dialog"]')).toBeNull();
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
  });

  test.each(["recovering", "outcome_unknown"] as const)("explicitly inspects a persisted %s request using its original identity", async (state) => {
    const pendingFailure: OperationalFailure = { ...failure, revision: 4, status: state,
      pendingRecovery: { requestId: "persisted-request", actionId: "retry", expectedRevision: 1 } };
    const current = operations(snapshot([pendingFailure]));
    const { host } = mount(current);
    await ready(host);
    button(host, "Refresh status").click();
    await vi.waitFor(() => expect(button(host, "Refresh status").disabled).toBe(false));
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
    let complete!: (result: OperationalActionResult) => void;
    current.requestOperationalRecovery.mockImplementation(() => new Promise((resolve) => { complete = resolve; }));
    const check = button(host, "Check recovery outcome");
    check.click(); check.click();
    expect(check.disabled).toBe(true);
    expect(current.requestOperationalRecovery).toHaveBeenCalledExactlyOnceWith({ failureId: failure.id,
      actionId: "retry", expectedRevision: 1, requestId: "persisted-request" });
    complete({ failure: pendingFailure, resolved: false, resolutionEventId: null, detail: "Outcome remains unconfirmed." });
    await vi.waitFor(() => expect(button(host, "Check recovery outcome").disabled).toBe(false));
    expect(host.querySelector(".operational-toast")).toBeNull();
    expect(host.textContent).toContain("Outcome remains unconfirmed.");
  });

  test("a lost response can inspect the persisted request after refresh without repeating the effect", async () => {
    const { host, current } = mount();
    await ready(host);
    current.requestOperationalRecovery.mockRejectedValue(new Error("lost response"));
    const pendingFailure: OperationalFailure = { ...failure, revision: 2, status: "recovering",
      pendingRecovery: { requestId: "claimed-request", actionId: "retry", expectedRevision: 1 } };
    current.readOperationalStatus.mockResolvedValue(snapshot([pendingFailure]));
    button(host, "Retry indexing").click();
    await vi.waitFor(() => expect(button(host, "Check recovery outcome").disabled).toBe(false));
    expect(button(host, "Retry indexing").disabled).toBe(true);
    expect(current.requestOperationalRecovery).toHaveBeenCalledOnce();
    current.requestOperationalRecovery.mockResolvedValue({ failure: pendingFailure,
      resolved: false, resolutionEventId: null, detail: "Outcome remains unconfirmed." });
    button(host, "Check recovery outcome").click();
    await vi.waitFor(() => expect(current.requestOperationalRecovery).toHaveBeenCalledTimes(2));
    expect(current.requestOperationalRecovery).toHaveBeenLastCalledWith({ failureId: failure.id,
      actionId: "retry", expectedRevision: 1, requestId: "claimed-request" });
  });

  test("inspection is disabled when current status cannot be confirmed", async () => {
    const pendingFailure: OperationalFailure = { ...failure, revision: 2, status: "recovering",
      pendingRecovery: { requestId: "claimed-request", actionId: "retry", expectedRevision: 1 } };
    const current = operations(snapshot([pendingFailure]));
    const { host } = mount(current);
    await ready(host);
    current.readOperationalStatus.mockRejectedValue(new Error("offline"));
    button(host, "Refresh status").click();
    await vi.waitFor(() => expect(button(host, "Operational status: Status unavailable")).toBeDefined());
    expect(button(host, "Check recovery outcome").disabled).toBe(true);
    button(host, "Check recovery outcome").click();
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
  });

  test("uses the total count, pages status/history separately, and keeps history open when its failure changes", async () => {
    const current = operations({ ...snapshot([failure], 51), nextCursor: "page-2" });
    const { host } = mount(current);
    await ready(host, "Operational status: Alternate · 51");
    current.readOperationalFailureHistory.mockResolvedValue({ items: [], nextCursor: "older" });
    button(host, "View history").click();
    await vi.waitFor(() => expect(button(host, "Older history")).toBeDefined());
    const history = historyDialog(host);
    const observed = "2026-09-17T08:03:00Z";
    current.readOperationalStatus.mockResolvedValueOnce({ ...snapshot([{ ...failure, revision: 2, lastObservedAt: observed }], 51), nextCursor: "page-2" });
    button(host, "Refresh status").click();
    await vi.waitFor(() => expect(host.textContent).toContain(new Date(observed).toLocaleString()));
    expect(historyDialog(host)).toBe(history);
    button(host, "Older history").click();
    await vi.waitFor(() => expect(current.readOperationalFailureHistory).toHaveBeenLastCalledWith(failure.id, "older", expect.any(AbortSignal)));
    button(host, "More failures").click();
    await vi.waitFor(() => expect(current.readOperationalStatus).toHaveBeenLastCalledWith("page-2", expect.any(AbortSignal)));
    button(host, "First page").click();
    await vi.waitFor(() => expect(current.readOperationalStatus).toHaveBeenLastCalledWith(undefined, expect.any(AbortSignal)));
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
  });

  test("losing authority hides healthy status and ignores obsolete action completion", async () => {
    const current = operations();
    let complete!: (result: OperationalActionResult) => void;
    current.requestOperationalRecovery.mockImplementation(() => new Promise((resolve) => { complete = resolve; }));
    const { host, setAuthority } = mount(current);
    await ready(host);
    button(host, "Retry indexing").click();
    setAuthority(undefined);
    complete({ failure: { ...failure, status: "resolved" }, resolved: true, resolutionEventId: "old", detail: "Old completion" });
    await vi.waitFor(() => expect(button(host, "Operational status: Status unavailable")).toBeDefined());
    expect(host.querySelector(".operational-toast")).toBeNull();
  });

  test("polls only visible local projections and removes its listeners and timer", async () => {
    vi.useFakeTimers();
    const { current } = mount();
    await vi.advanceTimersByTimeAsync(0);
    const reads = current.readOperationalStatus.mock.calls.length;
    await vi.advanceTimersByTimeAsync(15_000);
    expect(current.readOperationalStatus).toHaveBeenCalledTimes(reads + 1);
    const visibility = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    await vi.advanceTimersByTimeAsync(15_000);
    expect(current.readOperationalStatus).toHaveBeenCalledTimes(reads + 1);
    visibility.mockReturnValue(false);
    window.dispatchEvent(new Event("focus"));
    await vi.advanceTimersByTimeAsync(0);
    expect(current.readOperationalStatus).toHaveBeenCalledTimes(reads + 2);
    disposers.pop()?.();
    window.dispatchEvent(new Event("focus"));
    await vi.advanceTimersByTimeAsync(15_000);
    expect(current.readOperationalStatus).toHaveBeenCalledTimes(reads + 2);
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
    visibility.mockRestore();
  });
});
