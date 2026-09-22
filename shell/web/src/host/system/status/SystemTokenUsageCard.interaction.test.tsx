import { createSignal, type JSX } from "solid-js";
import { render } from "solid-js/web";
import { DialogWindow } from "@brane-uikit";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { NativeStatsOperations, TokenUsage, UsagePeriod } from "../../../contracts/statistics/tokenUsage";
import { SystemTokenUsageCard } from "./SystemTokenUsageCard";

const disposers: Array<() => void> = [];
beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
});
afterEach(() => {
  disposers.splice(0).forEach((dispose) => dispose());
  document.body.replaceChildren(); vi.unstubAllGlobals(); vi.useRealTimers();
});

describe("Overview token usage", () => {
  test("defaults to 30 days with UIKit area, exact daily table and input/output totals", async () => {
    const readTokenUsage = vi.fn(async (days: UsagePeriod) => usage(days));
    const host = mount(() => <SystemTokenUsageCard operations={{ readTokenUsage }} />);
    expect(host.textContent).toContain("Loading token usage");
    expect(host.querySelector('[aria-label="Last 30 days"]')?.getAttribute("aria-pressed")).toBe("true");
    await flush();
    expect(readTokenUsage).toHaveBeenCalledWith(30, expect.objectContaining({ signal: expect.any(AbortSignal) }));
    expect(host.querySelectorAll(".br-area__hit")).toHaveLength(30);
    expect(host.querySelectorAll(".br-chart-data tbody tr")).toHaveLength(30);
    expect(host.querySelector(".system-token-usage__total")?.textContent).toBe("120");
    expect(host.textContent).toContain("Input 100"); expect(host.textContent).toContain("Output 20");
  });

  test("switching periods aborts and ignores stale requests", async () => {
    let resolveOld!: (value: TokenUsage) => void;
    let signal: AbortSignal | undefined;
    const readTokenUsage = vi.fn((days: UsagePeriod, options?: { signal?: AbortSignal }) => {
      if (days === 30) { signal = options?.signal; return new Promise<TokenUsage>((resolve) => { resolveOld = resolve; }); }
      return Promise.resolve(usage(days));
    });
    const host = mount(() => <SystemTokenUsageCard operations={{ readTokenUsage }} />);
    click(host, "Last 7 days"); await flush();
    expect(signal?.aborted).toBe(true);
    expect(host.querySelectorAll(".br-area__hit")).toHaveLength(7);
    resolveOld(usage(30)); await flush();
    expect(host.querySelectorAll(".br-area__hit")).toHaveLength(7);
    click(host, "Last 90 days"); await flush();
    expect(host.querySelectorAll(".br-area__hit")).toHaveLength(90);
  });

  test("loads fresh usage when the retained Overview is reopened and aborts when hidden", async () => {
    const [active, setActive] = createSignal(false);
    const readTokenUsage = vi.fn(async (days: UsagePeriod, _options?: { signal?: AbortSignal }) => usage(days));
    const host = mount(() => <SystemTokenUsageCard active={active()} operations={{ readTokenUsage }} />);
    expect(readTokenUsage).not.toHaveBeenCalled();
    setActive(true); await flush();
    click(host, "Last 7 days"); await flush();
    const signal = readTokenUsage.mock.calls.at(-1)?.[1]?.signal;
    setActive(false);
    expect(signal?.aborted).toBe(true);
    setActive(true); await flush();
    expect(readTokenUsage).toHaveBeenCalledTimes(3);
    expect(readTokenUsage).toHaveBeenLastCalledWith(7, expect.anything());
  });

  test("refreshes the selected period and distinguishes empty history from an observed zero", async () => {
    const [refresh, setRefresh] = createSignal(0);
    const readTokenUsage = vi.fn(async (days: UsagePeriod) => usage(days, "empty"));
    const host = mount(() => <SystemTokenUsageCard operations={{ readTokenUsage }} refreshKey={refresh()} />);
    await flush();
    expect(host.textContent).toContain("No token usage recorded");
    expect(host.querySelector(".system-token-usage__total")?.textContent).toBe("—");
    expect(host.querySelector(".br-area")).toBeNull();
    click(host, "Last 7 days"); await flush();
    readTokenUsage.mockImplementation(async (days) => usage(days, "zero"));
    setRefresh(1); await flush();
    expect(readTokenUsage).toHaveBeenLastCalledWith(7, expect.anything());
    expect(host.querySelector(".system-token-usage__total")?.textContent).toBe("0");
    expect(host.querySelectorAll(".br-area__hit")).toHaveLength(7);
  });

  test("shows incomplete coverage and sanitized, retryable service errors", async () => {
    const readTokenUsage = vi.fn().mockRejectedValueOnce(new Error("PRIVATE_DATABASE_ERROR"))
      .mockResolvedValue(usage(30, "partial"));
    const host = mount(() => <SystemTokenUsageCard operations={{ readTokenUsage }} />);
    await flush();
    expect(host.querySelector('[role="alert"]')?.textContent).toContain("Token usage is unavailable");
    expect(host.textContent).not.toContain("PRIVATE");
    Array.from(host.querySelectorAll("button")).find((button) => button.textContent === "Try again")!.click();
    await flush();
    expect(host.textContent).toContain("2 model calls have missing or incomplete usage");
    expect(host.querySelector(".system-token-usage__total")?.textContent).toBe("120");
  });

  test("aborts on unmount and stops waiting when a provider never responds", async () => {
    vi.useFakeTimers();
    let signal: AbortSignal | undefined;
    const operations: NativeStatsOperations = { readTokenUsage: (_days, options) => {
      signal = options?.signal; return new Promise(() => {});
    } };
    const host = mount(() => <SystemTokenUsageCard operations={operations} />);
    await vi.advanceTimersByTimeAsync(8_000);
    expect(signal?.aborted).toBe(true);
    expect(host.textContent).toContain("took too long to load");
    disposers.pop()!();
  });

  test("chart keyboard tooltips remain visible and accessible inside the settings dialog", async () => {
    mount(() => <DialogWindow title="Settings" open onClose={() => {}}>
      <SystemTokenUsageCard operations={{ readTokenUsage: async (days) => usage(days) }} />
    </DialogWindow>);
    await flush();
    const samples = document.querySelectorAll<HTMLButtonElement>(".br-area__hit");
    samples[0]!.focus();
    samples[0]!.dispatchEvent(new KeyboardEvent("keydown", { key: "End", bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 170));
    expect(document.activeElement).toBe(samples[29]);
    const tip = document.querySelector('[role="tooltip"]');
    expect(tip?.textContent).toContain("120 tokens");
    expect(tip?.closest('[aria-hidden="true"]')).toBeNull();
  });
});

function mount(component: () => JSX.Element) {
  const host = document.createElement("div"); document.body.append(host);
  disposers.push(render(component, host)); return host;
}
function click(host: HTMLElement, label: string) { host.querySelector<HTMLButtonElement>(`[aria-label="${label}"]`)!.click(); }
async function flush() { await Promise.resolve(); await Promise.resolve(); await new Promise((resolve) => setTimeout(resolve, 0)); }
function usage(days: UsagePeriod, state: "normal" | "empty" | "zero" | "partial" = "normal"): TokenUsage {
  const end = Date.UTC(2026, 8, 21), start = end - (days - 1) * 86_400_000;
  const inputTokens = state === "zero" || state === "empty" ? 0 : 100;
  const outputTokens = state === "zero" || state === "empty" ? 0 : 20;
  const reportedCalls = state === "empty" ? 0 : 1, unreportedCalls = state === "partial" ? 2 : 0;
  return { days, timezone: "UTC", startDate: new Date(start).toISOString().slice(0, 10), endDate: "2026-09-21",
    inputTokens, outputTokens, totalTokens: inputTokens + outputTokens, reportedCalls, unreportedCalls,
    daily: Array.from({ length: days }, (_, index) => ({
      date: new Date(start + index * 86_400_000).toISOString().slice(0, 10),
      inputTokens: index === days - 1 ? inputTokens : 0, outputTokens: index === days - 1 ? outputTokens : 0,
      totalTokens: index === days - 1 ? inputTokens + outputTokens : 0,
      reportedCalls: index === days - 1 ? reportedCalls : 0, unreportedCalls: index === days - 1 ? unreportedCalls : 0,
    })),
  };
}
