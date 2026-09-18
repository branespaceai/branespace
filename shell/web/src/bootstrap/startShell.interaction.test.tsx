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
});

function deferred<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void;
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}
