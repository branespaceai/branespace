import { afterEach, describe, expect, test, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  bootstrapShellSession: vi.fn(),
}));

vi.mock("./trustedShellBootstrap", () => ({
  bootstrapShellSession: mocks.bootstrapShellSession,
}));

vi.mock("../host/app/App", () => ({
  App: (props: { bootstrap: { readonly state: string } }) => (
    <div data-shell-application="">{props.bootstrap.state}</div>
  ),
}));

import { startShell } from "./startShell";

describe("Web Shell bootstrap progress", () => {
  afterEach(() => {
    vi.useRealTimers();
    mocks.bootstrapShellSession.mockReset();
    document.body.replaceChildren();
  });

  test("renders animated accessible progress until Shell bootstrap settles", async () => {
    let resolveBootstrap:
      | ((value: { readonly state: "absent" }) => void)
      | undefined;
    const pending = new Promise<{ readonly state: "absent" }>((resolve) => {
      resolveBootstrap = resolve;
    });
    mocks.bootstrapShellSession.mockReturnValueOnce(pending);
    const root = document.createElement("div");
    root.id = "root";
    document.body.append(root);

    const started = startShell({ state: "absent" });

    // A root bookmark uses durable pairing even when served by Vite. An
    // expired generation-bound credential must never be the normal entry.
    expect(mocks.bootstrapShellSession).toHaveBeenCalledWith({ state: "absent" });

    const indicator = root.querySelector<HTMLElement>(
      '.ui-loading-indicator[role="status"]',
    );
    expect(indicator?.textContent).toBe("Opening your local Branespace…");
    expect(indicator?.classList.contains("ui-loading-indicator--linear")).toBe(
      true,
    );
    expect(indicator?.getAttribute("aria-live")).toBe("polite");
    expect(indicator?.getAttribute("aria-atomic")).toBe("true");
    expect(
      root.querySelector<HTMLElement>(".workspace-empty")?.getAttribute(
        "aria-busy",
      ),
    ).toBe("true");

    resolveBootstrap?.({ state: "absent" });
    await started;

    expect(root.querySelector(".ui-loading-indicator")).toBeNull();
    expect(root.querySelector("[data-shell-application]")?.textContent).toBe(
      "absent",
    );
  });

  test("adopts the fragment-safe pre-import indicator without duplicating it", async () => {
    const pending = deferred<{ readonly state: "absent" }>();
    mocks.bootstrapShellSession.mockReturnValueOnce(pending.promise);
    const root = document.createElement("div");
    root.id = "root";
    const preImportIndicator = document.createElement("div");
    preImportIndicator.className =
      "ui-loading-indicator ui-loading-indicator--linear";
    preImportIndicator.dataset.shellBootstrapLoading = "";
    preImportIndicator.setAttribute("role", "status");
    preImportIndicator.textContent = "Opening your local Branespace…";
    root.append(preImportIndicator);
    document.body.append(root);

    const started = startShell({ state: "absent" });

    expect(root.querySelectorAll(".ui-loading-indicator")).toHaveLength(1);
    expect(root.querySelector(".ui-loading-indicator")).toBe(
      preImportIndicator,
    );

    pending.resolve({ state: "absent" });
    await started;

    expect(root.querySelector(".ui-loading-indicator")).toBeNull();
    expect(root.querySelector("[data-shell-application]")?.textContent).toBe(
      "absent",
    );
  });

  test("removes the pending render when bootstrap rejects unexpectedly", async () => {
    mocks.bootstrapShellSession.mockRejectedValueOnce(
      new Error("unexpected bootstrap failure"),
    );
    const root = document.createElement("div");
    root.id = "root";
    document.body.append(root);

    await expect(startShell({ state: "absent" })).rejects.toThrow(
      "unexpected bootstrap failure",
    );

    expect(root.childElementCount).toBe(0);
  });

  test("waits between stored-binding renewals and opens the workspace when Core returns", async () => {
    vi.useFakeTimers();
    const secondAttempt = deferred<{ readonly state: "temporarily_unavailable" }>();
    mocks.bootstrapShellSession
      .mockResolvedValueOnce({ state: "temporarily_unavailable" })
      .mockReturnValueOnce(secondAttempt.promise)
      .mockResolvedValueOnce({ state: "redeemed" });
    const root = shellRoot();
    const started = startShell({ state: "absent" });
    await vi.advanceTimersByTimeAsync(0);
    const status = root.querySelector('[role="status"]');
    expect(status?.textContent).toBe("Waiting for Branespace… Reconnecting automatically.");
    expect(status?.getAttribute("aria-live")).toBe("polite");
    expect(root.querySelector("[data-shell-application]")).toBeNull();
    await vi.advanceTimersByTimeAsync(4_999);
    expect(mocks.bootstrapShellSession).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(mocks.bootstrapShellSession).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(mocks.bootstrapShellSession).toHaveBeenCalledTimes(2);
    secondAttempt.resolve({ state: "temporarily_unavailable" });
    await vi.advanceTimersByTimeAsync(4_999);
    expect(mocks.bootstrapShellSession).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    await started;
    expect(mocks.bootstrapShellSession.mock.calls).toEqual([
      [{ state: "absent" }], [{ state: "absent" }], [{ state: "absent" }],
    ]);
    expect(root.querySelector('[role="status"]')).toBeNull();
    expect(root.querySelector("[data-shell-application]")?.textContent).toBe("redeemed");
  });

  test.each(["absent", "failed", "runtime_restart_required"])(
    "stops automatic renewal after the definitive %s outcome", async (state) => {
      vi.useFakeTimers();
      mocks.bootstrapShellSession.mockResolvedValueOnce({ state: "temporarily_unavailable" }).mockResolvedValueOnce({ state });
      const root = shellRoot();
      const started = startShell({ state: "absent" });
      await vi.advanceTimersByTimeAsync(5_000);
      await started;
      await vi.advanceTimersByTimeAsync(60_000);
      expect(mocks.bootstrapShellSession).toHaveBeenCalledTimes(2);
      expect(root.querySelector("[data-shell-application]")?.textContent).toBe(state);
      expect(vi.getTimerCount()).toBe(0);
    },
  );

  test("never replays a captured launch handoff after an initial failure", async () => {
    vi.useFakeTimers();
    const launch = { state: "captured" as const, consume: vi.fn(() => undefined) };
    mocks.bootstrapShellSession.mockResolvedValueOnce({ state: "failed" });
    shellRoot();
    await startShell(launch);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(mocks.bootstrapShellSession).toHaveBeenCalledExactlyOnceWith(launch);
    expect(vi.getTimerCount()).toBe(0);
  });

  test("updates the existing pre-import progress label while reconnecting", async () => {
    vi.useFakeTimers();
    mocks.bootstrapShellSession.mockResolvedValueOnce({ state: "temporarily_unavailable" }).mockResolvedValueOnce({ state: "absent" });
    const root = shellRoot();
    root.innerHTML = '<div data-shell-bootstrap-loading role="status" aria-live="polite"><span class="ui-loading-indicator__graphic"></span><span class="ui-loading-indicator__label">Opening your local Branespace…</span></div>';
    const started = startShell({ state: "absent" });
    await vi.advanceTimersByTimeAsync(0);
    expect(root.querySelector('[role="status"]')?.textContent).toBe("Waiting for Branespace… Reconnecting automatically.");
    expect(root.querySelector(".ui-loading-indicator__graphic")).not.toBeNull();
    await vi.advanceTimersByTimeAsync(5_000);
    await started;
  });
});

function shellRoot() {
  const root = document.createElement("div");
  root.id = "root";
  document.body.append(root);
  return root;
}

function deferred<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void;
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}
