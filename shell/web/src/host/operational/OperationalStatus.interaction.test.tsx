import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { OperationalActionResult, OperationalFailure, OperationalFailureOperations, OperationalStatusSnapshot } from "../../bridge/operational/types";
import { OperationalStatus } from "./OperationalStatus";
import { ApiClientError } from "../../bridge/transport/apiClient";
import { dismissalKey } from "./attention";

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
    acknowledgeReportingGap: vi.fn(), readOperationalStatus: vi.fn().mockResolvedValue(initial),
    readOperationalFailureHistory: vi.fn().mockResolvedValue({ items: [{ id: "event-1",
      timestamp: "2026-09-17T08:00:00Z", kind: "observed", detail: "Indexing could not start." }], nextCursor: null }),
    requestOperationalRecovery: vi.fn().mockResolvedValue({ failure, resolved: false, resolutionEventId: null, detail: "Indexing remains unavailable." }),
  } satisfies OperationalFailureOperations;
}

function mount(current = operations()) {
  const host = document.createElement("div");
  document.body.append(host);
  const navigate = vi.fn();
  const openProfiles = vi.fn();
  const [authority, setAuthority] = createSignal<OperationalFailureOperations | undefined>(current);
  disposers.push(render(() => <OperationalStatus operations={authority()} onOpenPlugin={navigate} onOpenProfiles={openProfiles}>
    {(status) => <button aria-label={`Operational status: ${status.label}`} data-attention-count={status.attentionCount}
      data-unresolved-count={status.issueCount} onClick={status.open}>Open status</button>}
  </OperationalStatus>, host));
  return { host: document.body, current, navigate, openProfiles, setAuthority };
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
  test("a reporting gap requires explicit review and never resolves current issues", async () => {
    const coverage = { gapId: "a".repeat(64), historyDigest: "b".repeat(64), acknowledged: false,
      acknowledgedAt: null, acknowledgementEventId: null, stage: "unknown" as const, reportDigest: null,
      diagnostics: ["unavailable", "unavailable", "unavailable"] };
    const initial = { ...snapshot(), mode: "incomplete" as const, reportingCoverage: coverage };
    const current = operations(initial);
    const { host } = mount(current);
    await ready(host, "Operational status: Report incomplete");
    expect(host.textContent).toContain("Related items unavailable");
    expect(current.acknowledgeReportingGap).not.toHaveBeenCalled();
    button(host, "Reporting details").click();
    expect(button(host, "Reporting details").getAttribute("aria-expanded")).toBe("true");
    button(host, "Review reporting gap").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Acknowledge historical reporting gap?"));
    expect(current.acknowledgeReportingGap).not.toHaveBeenCalled();
    // The normal background status poll must not close this exact-gap review.
    button(host, "Refresh status").click();
    await vi.waitFor(() => expect(current.readOperationalStatus).toHaveBeenCalledTimes(3));
    expect(host.textContent).toContain("Acknowledge historical reporting gap?");
    const confirmed = { ...snapshot(), reportingCoverage: { ...coverage, acknowledged: true,
      acknowledgedAt: "2026-11-10T05:00:00Z", acknowledgementEventId: "audit-event" } };
    current.acknowledgeReportingGap.mockResolvedValue(confirmed);
    current.readOperationalStatus.mockResolvedValue(confirmed);
    button(host, "Acknowledge historical reporting gap").click();
    await vi.waitFor(() => expect(button(host, "Reporting history").getAttribute("aria-expanded")).toBe("false"));
    expect(host.querySelector(".ui-alert")).toBeNull();
    expect(current.acknowledgeReportingGap).toHaveBeenCalledExactlyOnceWith(coverage.gapId, coverage.historyDigest);
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
    expect(host.textContent).toContain("Related items unavailable");
  });

  test("acknowledged reporting history stays quiet after reload and never hides a new gap", async () => {
    const coverage = { gapId: "a".repeat(64), historyDigest: "b".repeat(64), acknowledged: true,
      acknowledgedAt: "2026-11-10T05:00:00Z", acknowledgementEventId: "acknowledgement-event",
      stage: "unknown" as const, reportDigest: null, diagnostics: ["unavailable", "unavailable", "unavailable"] };
    const page = { ...snapshot([]), reportingCoverage: coverage };
    const original = mount(operations(page));
    await ready(original.host, "Operational status: Normal");
    expect(button(original.host, "Reporting history").getAttribute("aria-expanded")).toBe("false");
    expect(original.host.querySelector(".ui-alert")).toBeNull();
    disposers.pop()?.(); document.body.replaceChildren();
    const { host, current } = mount(operations(page));
    await ready(host, "Operational status: Normal");
    await vi.waitFor(() => expect(button(host, "Refresh status").disabled).toBe(false));
    expect(button(host, "Reporting history").getAttribute("aria-expanded")).toBe("false");
    expect(host.querySelector(".ui-alert")).toBeNull();
    const reads = current.readOperationalStatus.mock.calls.length;
    button(host, "Reporting history").click();
    await vi.waitFor(() => expect(host.textContent).toContain("No further action is needed for this notice."));
    expect(host.textContent).toContain(coverage.acknowledgementEventId);
    expect(button(host, "Copy diagnostic details")).toBeDefined();
    expect(current.readOperationalStatus).toHaveBeenCalledTimes(reads);
    expect(current.acknowledgeReportingGap).not.toHaveBeenCalled();
    current.readOperationalStatus.mockResolvedValue({ ...snapshot([]), mode: "incomplete",
      reportingCoverage: { ...coverage, gapId: "c".repeat(64), acknowledged: false,
        acknowledgedAt: null, acknowledgementEventId: null } });
    button(host, "Refresh status").click();
    await vi.waitFor(() => expect(button(host, "Review reporting gap")).toBeDefined());
    expect(host.textContent).toContain("An earlier error report may be missing");
    expect(button(host, "Reporting details").getAttribute("aria-expanded")).toBe("false");
    expect(button(host, "Operational status: Report incomplete")).toBeDefined();
    button(host, "Review reporting gap").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Acknowledge historical reporting gap?"));
    // An acknowledgement observed from another tab closes this now-obsolete review.
    current.readOperationalStatus.mockResolvedValue({ ...page,
      reportingCoverage: { ...coverage, gapId: "c".repeat(64), acknowledgementEventId: "new-acknowledgement" } });
    button(host, "Refresh status").click();
    await vi.waitFor(() => expect(button(host, "Reporting history").getAttribute("aria-expanded")).toBe("false"));
    expect(host.textContent).not.toContain("Acknowledge historical reporting gap?");
    expect(current.acknowledgeReportingGap).not.toHaveBeenCalled();
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
  });
  afterEach(() => {
    disposers.splice(0).forEach((dispose) => dispose());
    document.body.replaceChildren();
    localStorage.clear();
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

  test("names the checked model and opens profiles without issuing another check", async () => {
    const check = { ...failure, title: "Image generation compatibility check", scopeLabel: "Model fixture-image",
      actions: [{ id: "open_profiles", kind: "settings", label: "Open profiles", available: true, unavailableReason: null }] } as const;
    const current = operations(snapshot([check]));
    const { host, navigate, openProfiles } = mount(current);
    await ready(host);
    const row = host.querySelector("[data-operational-failure]")!;
    expect(row.textContent).toContain(check.scopeLabel);
    button(row, "View history").click();
    await vi.waitFor(() => expect(historyDialog(host)?.textContent).toContain(check.scopeLabel));
    button(historyDialog(host)!, "Close history").click();
    button(row, "Open profiles").click();
    await vi.waitFor(() => expect(openProfiles).toHaveBeenCalledOnce());
    expect(navigate).not.toHaveBeenCalled();
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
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
    expect(writeText).toHaveBeenCalledExactlyOnceWith(`${failure.title}\n${failure.scopeLabel}\n${failure.pluginId} · ${failure.operation}\n\n2026-09-17T08:00:00Z  Indexing could not start.`);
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
    expect(host.textContent).toContain("Dismiss 2 warnings in this window");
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
    expect(host.querySelector('[data-attention-count="0"]')).not.toBeNull();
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
    expect(button(host, "Dismiss all").disabled).toBe(true);
    expect(button(host, "Try again").disabled).toBe(false);
    expect(host.textContent).not.toContain("No warnings on this page");
  });

  test.each([
    [new ApiClientError("private-sentinel", "network"), "Could not reach Core", "Check that Core is running"],
    [new ApiClientError("private-sentinel", "http", 503), "Core could not load operational status", "check the Core log"],
    [new ApiClientError("private-sentinel", "http", 503, "operational_reporting_incomplete"), "The operational report is incomplete", "Core could not save an earlier operational report"],
    [new ApiClientError("private-sentinel", "http", 503, "operational_startup_check_failed"), "Core could not verify its operational history", "Core startup log"],
    [new ApiClientError("private-sentinel", "http", 503, "operational_reporting_pending"), "Some operation results are not yet confirmed", "Try again shortly"],
    [new ApiClientError("private-sentinel", "http", 401), "Reconnect to Core to check status", "Reconnect this window"],
    [new ApiClientError("private-sentinel", "invalid_json", 200), "Core returned a status report this window could not read", "matching versions"],
  ])("explains a failed status read and provides a read-only retry: %s", async (error, title, nextStep) => {
    const current = operations();
    current.readOperationalStatus.mockRejectedValue(error);
    const { host } = mount(current);
    await ready(host, "Operational status: Status unavailable");
    await vi.waitFor(() => expect(host.textContent).toContain(title));
    expect(host.textContent).toContain(nextStep);
    expect(host.textContent).not.toContain("private-sentinel");
    expect(button(host, "Dismiss all").disabled).toBe(true);
    current.readOperationalStatus.mockResolvedValue(snapshot([]));
    button(host, "Try again").click();
    await vi.waitFor(() => expect(button(host, "Operational status: Normal")).toBeDefined());
    expect(current.readOperationalStatus).toHaveBeenLastCalledWith(undefined, expect.any(AbortSignal));
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
    expect(host.textContent).not.toContain(title);
  });

  test("copies bounded status diagnostics without raw error content or credentials", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    const current = operations();
    current.readOperationalStatus.mockRejectedValue(new ApiClientError("secret-token", "http", 503, "private-body"));
    const { host } = mount(current);
    await ready(host, "Operational status: Status unavailable");
    await vi.waitFor(() => expect(button(host, "Copy diagnostic details")).toBeDefined());
    button(host, "Copy diagnostic details").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Details copied."));
    expect(writeText).toHaveBeenCalledOnce();
    const details = writeText.mock.calls[0]![0];
    expect(details).toContain("GET /api/v1/operational-status");
    expect(details).toContain("HTTP status: 503");
    expect(details).toContain("Code: status_request_failed");
    expect(details).not.toMatch(/secret-token|private-body/);
    writeText.mockRejectedValue(new Error("private-clipboard-error"));
    button(host, "Copy diagnostic details").click();
    await vi.waitFor(() => expect(host.textContent).toContain("copy them manually"));
    button(host, "Diagnostic details").click();
    expect(host.querySelector('[aria-label="Status check details"]')?.textContent).toContain("status_request_failed");
    expect(host.textContent).not.toContain("private-clipboard-error");
  });

  test("a pending first read shows checking without a failure warning", async () => {
    const current = operations();
    current.readOperationalStatus.mockImplementation(() => new Promise(() => {}));
    const { host } = mount(current);
    await ready(host, "Operational status: Checking status");
    expect(host.textContent).toContain("Checking operational status…");
    expect(host.querySelector('[role="alert"]')).toBeNull();
    expect(button(host, "Dismiss all").disabled).toBe(true);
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

  test("dismissal clears attention, survives reload and keeps recovery truth separate", async () => {
    const page = { ...snapshot(), projection: { historyId: "a".repeat(64), revision: 1 } };
    const { host, current } = mount(operations(page));
    await ready(host);
    const reads = current.readOperationalStatus.mock.calls.length;
    button(host, `Dismiss warning: ${failure.title}`).click();
    expect(host.querySelector('[data-attention-count="0"][data-unresolved-count="1"]')).not.toBeNull();
    expect(host.textContent).toContain("0 need attention · 1 dismissed");
    expect(host.textContent).toContain("Some operations have unresolved issues.");
    expect(current.readOperationalStatus).toHaveBeenCalledTimes(reads);
    expect(JSON.parse(localStorage.getItem(dismissalKey(page.projection.historyId))!)).toEqual([[failure.id, 1]]);
    disposers.pop()?.(); document.body.replaceChildren();
    const reloaded = mount(operations(page));
    await ready(reloaded.host);
    expect(reloaded.host.querySelector('[data-attention-count="0"][data-unresolved-count="1"]')).not.toBeNull();
    expect(reloaded.host.querySelector("[data-operational-failure]")).toBeNull();
    button(reloaded.host, "Show dismissed").click();
    button(reloaded.host, `Restore warning: ${failure.title}`).click();
    expect(reloaded.host.querySelector('[data-attention-count="1"]')).not.toBeNull();
    expect(localStorage.getItem(dismissalKey(page.projection.historyId))).toBeNull();
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
    expect(reloaded.current.requestOperationalRecovery).not.toHaveBeenCalled();
  });

  test("updated and replacement issues reappear, and another Core cannot borrow dismissal", async () => {
    const projection = { historyId: "b".repeat(64), revision: 1 };
    const { host, current } = mount(operations({ ...snapshot(), projection }));
    await ready(host);
    button(host, `Dismiss warning: ${failure.title}`).click();
    current.readOperationalStatus.mockResolvedValue({ ...snapshot([{ ...failure, revision: 2 }]),
      projection: { ...projection, revision: 2 } });
    button(host, "Refresh status").click();
    await vi.waitFor(() => expect(host.querySelector('[data-attention-count="1"]')).not.toBeNull());
    button(host, `Dismiss warning: ${failure.title}`).click();
    current.readOperationalStatus.mockResolvedValue({ ...snapshot([{ ...failure, id: "replacement" }]),
      projection: { ...projection, revision: 3 } });
    button(host, "Refresh status").click();
    await vi.waitFor(() => expect(host.querySelector('[data-attention-count="1"]')).not.toBeNull());
    button(host, `Dismiss warning: ${failure.title}`).click();
    current.readOperationalStatus.mockResolvedValue({ ...snapshot([{ ...failure, id: "replacement" }]),
      projection: { historyId: "c".repeat(64), revision: 3 } });
    button(host, "Refresh status").click();
    await vi.waitFor(() => expect(host.querySelector('[data-attention-count="1"]')).not.toBeNull());
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
  });

  test("a paged refresh preserves dismissals made while its later page is loading", async () => {
    const second = { ...failure, id: "second", title: "Second warning" };
    const third = { ...failure, id: "third" };
    const projection = { historyId: "e".repeat(64), revision: 1 };
    const firstPage = { ...snapshot([failure, second], 3), projection, nextCursor: "last" };
    const current = operations(firstPage);
    const { host } = mount(current);
    await ready(host, "Operational status: Alternate · 3");
    button(host, `Dismiss warning: ${failure.title}`).click();
    let complete!: (page: OperationalStatusSnapshot) => void;
    current.readOperationalStatus.mockImplementation(after => after
      ? new Promise(resolve => { complete = resolve; }) : Promise.resolve(firstPage));
    button(host, "Refresh status").click();
    await vi.waitFor(() => expect(complete).toBeDefined());
    button(host, `Dismiss warning: ${second.title}`).click();
    complete({ ...snapshot([third], 3), projection });
    await vi.waitFor(() => expect(button(host, "Refresh status").disabled).toBe(false));
    expect(host.querySelector('[data-attention-count="1"]')).not.toBeNull();
    expect(host.querySelector("[data-operational-failure]")).toBeNull();
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
  });

  test("unchanged paged status reuses attention counts, including when an off-page warning changes", async () => {
    let revision = 1;
    const second = { ...failure, id: "failure-2" };
    const page = (after?: string): OperationalStatusSnapshot => ({
      ...snapshot(after ? [{ ...second, revision }] : [failure], 2),
      nextCursor: after ? null : "second", projection: { historyId: "d".repeat(64), revision },
    });
    const current = operations(); current.readOperationalStatus.mockImplementation(async after => page(after));
    const { host } = mount(current);
    await ready(host, "Operational status: Alternate · 2");
    button(host, "Dismiss all").click();
    await vi.waitFor(() => expect(button(host, "Dismiss warnings")).toBeDefined());
    button(host, "Dismiss warnings").click();
    expect(host.querySelector('[data-attention-count="0"]')).not.toBeNull();
    const reads = current.readOperationalStatus.mock.calls.length;
    button(host, "Refresh status").click();
    await vi.waitFor(() => expect(button(host, "Refresh status").disabled).toBe(false));
    expect(current.readOperationalStatus).toHaveBeenCalledTimes(reads + 1);
    expect(host.querySelector('[data-attention-count="0"]')).not.toBeNull();
    revision = 2;
    button(host, "Refresh status").click();
    await vi.waitFor(() => expect(host.querySelector('[data-attention-count="1"]')).not.toBeNull());
    expect(current.readOperationalStatus).toHaveBeenCalledTimes(reads + 3);
    button(host, "Refresh status").click();
    await vi.waitFor(() => expect(button(host, "Refresh status").disabled).toBe(false));
    expect(current.readOperationalStatus).toHaveBeenCalledTimes(reads + 4);
    expect(current.requestOperationalRecovery).not.toHaveBeenCalled();
  });

  test("unconfirmed Memory index offers Check again from Operational Status and single-flights double-clicks", async () => {
    let settle!: (result: OperationalActionResult) => void;
    const inflight = new Promise<OperationalActionResult>((resolve) => {
      settle = resolve;
    });
    const memoryFailure: OperationalFailure = {
      id: "failure-memory-index",
      revision: 2,
      status: "outcome_unknown",
      pluginId: "ai.branespace.memory",
      operation: "Memory collection rebuild",
      scopeLabel: "Memory collection · default",
      title: "Memory index unconfirmed",
      detail: "The new index hasn’t been confirmed. Your current index is still in use.",
      firstObservedAt: "2026-11-28T10:00:00Z",
      lastObservedAt: "2026-11-28T10:01:00Z",
      pendingRecovery: null,
      actions: [
        {
          id: "check_memory_native_step",
          kind: "command",
          label: "Check again",
          available: true,
          unavailableReason: null,
        },
        {
          id: "open_memory_collection",
          kind: "settings",
          label: "Open Memory collection",
          available: true,
          unavailableReason: null,
        },
      ],
    };
    const current = operations(snapshot([memoryFailure]));
    current.requestOperationalRecovery.mockReturnValueOnce(inflight);
    const { host } = mount(current);
    await ready(host);
    expect(host.textContent).toContain(
      "The new index hasn’t been confirmed. Your current index is still in use.",
    );
    const checkBtn = button(host, "Check again");
    checkBtn.click();
    checkBtn.click();
    await vi.waitFor(() =>
      expect(host.textContent).toContain(
        "Checking saved database status. No index rebuild will be repeated.",
      ),
    );
    expect(checkBtn.disabled).toBe(true);
    expect(current.requestOperationalRecovery).toHaveBeenCalledTimes(1);
    expect(current.requestOperationalRecovery).toHaveBeenCalledWith({
      failureId: "failure-memory-index",
      actionId: "check_memory_native_step",
      expectedRevision: 2,
      requestId: expect.any(String),
    });

    current.readOperationalStatus.mockResolvedValue(snapshot([]));
    settle({
      failure: { ...memoryFailure, revision: 4, status: "resolved" },
      resolved: true,
      resolutionEventId: "evt-mem-resolved",
      detail: "Recovery completed.",
    });
    await vi.waitFor(() =>
      expect(host.querySelector("[data-operational-failure]")).toBeNull(),
    );
  });
});
