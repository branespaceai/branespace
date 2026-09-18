import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { HEALTH_QUERY_DEADLINE_MS, SystemHealthPanel } from "./SystemHealthPanel";

describe("SystemHealthPanel typed Core projection", () => {
  beforeEach(() => {
    document.body.replaceChildren();
  });

  test("renders the shared loading indicator while Core health is pending", async () => {
    const pendingStatus = deferred<Response>();
    const fetchImpl = vi.fn<typeof fetch>().mockReturnValue(pendingStatus.promise);
    vi.stubGlobal("fetch", fetchImpl);
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(() => <SystemHealthPanel />, host);

    await waitFor(() => fetchImpl.mock.calls.length === 1);
    const indicator = host.querySelector<HTMLElement>(".ui-loading-indicator");
    expect(indicator?.getAttribute("role")).toBe("status");
    expect(indicator?.textContent).toBe(
      "Reading current node health from Core…",
    );
    expect(host.querySelector(".system-health")?.getAttribute("aria-busy")).toBe(
      "true",
    );

    pendingStatus.resolve(jsonResponse({ healthy: true, checks: [] }));
    await waitFor(() => host.textContent?.includes("Healthy"));
    expect(host.querySelector(".ui-loading-indicator")).toBeNull();
    dispose();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    document.body.replaceChildren();
  });

  test("renders bounded safe check identity and state without free-form detail", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
      jsonResponse({
        healthy: true,
        checks: [
          {
            name: "database",
            state: "pass",
            detail: "/private/path/must-not-render",
          },
          {
            name: "brane registry",
            state: "pass",
            detail: "private configuration detail",
          },
        ],
      }),
    );
    vi.stubGlobal("fetch", fetchImpl);
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(() => <SystemHealthPanel />, host);

    await waitFor(() => host.dataset.unused === undefined && host.textContent?.includes("Healthy"));
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    expect(host.querySelector(".system-health")?.getAttribute("data-node-health-state"))
      .toBe("healthy");
    expect(host.textContent).toContain("database");
    expect(host.textContent).toContain("brane registry");
    expect(host.textContent).not.toContain("/private/path");
    expect(host.textContent).not.toContain("private configuration");
    expect(
      Array.from(
        host.querySelectorAll(".system-health__table thead th"),
        (heading) => heading.textContent,
      ),
    ).toEqual(["Check", "Status"]);
    expect(
      host.querySelectorAll('[aria-label="Node health checks"] tbody tr'),
    ).toHaveLength(2);
    expect(
      host.querySelector('[data-state="pass"] .system-health__status')
        ?.textContent,
    ).toBe("Pass");

    dispose();
  });

  test("reports degraded and refreshes only after an explicit action", async () => {
    const fetchImpl = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        jsonResponse({
          healthy: false,
          checks: [
            { name: "database", state: "fail", detail: "private" },
            { name: "plugin runtime", state: "warn", detail: "private" },
          ],
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          healthy: true,
          checks: [{ name: "database", state: "pass", detail: "private" }],
        }),
      );
    vi.stubGlobal("fetch", fetchImpl);
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(() => <SystemHealthPanel />, host);

    await waitFor(() => host.textContent?.includes("Degraded"));
    expect(host.textContent).toContain("1 failed and 1 warning");
    expect(fetchImpl).toHaveBeenCalledTimes(1);

    button(host, "Refresh node health").click();
    await waitFor(() => host.textContent?.includes("1 of 1 checks pass"));
    expect(fetchImpl).toHaveBeenCalledTimes(2);

    dispose();
  });

  test("aborts at the deadline, renders no raw failure, and aborts on disposal", async () => {
    vi.useFakeTimers();
    const signals: AbortSignal[] = [];
    const fetchImpl = vi.fn<typeof fetch>((_input, init) => {
      const signal = init?.signal;
      if (signal instanceof AbortSignal) signals.push(signal);
      return new Promise((_resolve, reject) => {
        signal?.addEventListener("abort", () => reject(new DOMException("private", "AbortError")));
      });
    });
    vi.stubGlobal("fetch", fetchImpl);
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(() => <SystemHealthPanel />, host);

    await vi.advanceTimersByTimeAsync(HEALTH_QUERY_DEADLINE_MS);
    await vi.runAllTicks();
    expect(signals[0]?.aborted).toBe(true);
    expect(host.textContent).toContain("Node health is temporarily unavailable");
    expect(host.textContent).not.toContain("private");

    button(host, "Refresh node health").click();
    await vi.runAllTicks();
    expect(signals).toHaveLength(2);
    dispose();
    expect(signals[1]?.aborted).toBe(true);
  });

  test("rejects oversized or duplicate check inventories as unavailable", async () => {
    for (const checks of [
      Array.from({ length: 65 }, (_value, index) => ({
        name: `check-${index}`,
        state: "pass",
        detail: "private",
      })),
      [
        { name: "database", state: "pass", detail: "private" },
        { name: "database", state: "warn", detail: "private" },
      ],
    ]) {
      const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
        jsonResponse({ healthy: false, checks }),
      );
      vi.stubGlobal("fetch", fetchImpl);
      const host = document.createElement("div");
      document.body.append(host);
      const dispose = render(() => <SystemHealthPanel />, host);

      await waitFor(() => host.textContent?.includes("temporarily unavailable"));
      expect(host.querySelector('[aria-label="Node health checks"]')).toBeNull();

      dispose();
      host.remove();
    }
  });
});

function button(root: ParentNode, label: string): HTMLButtonElement {
  const found = root.querySelector<HTMLButtonElement>(
    `button[aria-label="${label}"]`,
  );
  if (found === null) throw new Error(`missing button: ${label}`);
  return found;
}

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function deferred<T>(): {
  readonly promise: Promise<T>;
  readonly resolve: (value: T | PromiseLike<T>) => void;
} {
  let resolve!: (value: T | PromiseLike<T>) => void;
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}

async function waitFor(predicate: () => boolean | undefined): Promise<void> {
  for (let attempt = 0; attempt < 100; attempt += 1) {
    if (predicate()) return;
    await new Promise((resolve) => window.setTimeout(resolve, 0));
  }
  throw new Error("condition was not met");
}
