// @vitest-environment jsdom
import { afterEach, describe, expect, test, vi } from "vitest";

import type { FrontendModuleContext, FrontendViewContext } from "../../../composition/contracts";
import {
  AgenticRunDefaultsMutationError,
  type AgenticRunDefaultsOperations,
  type AgenticRunDefaultsSnapshot,
} from "../../../contracts/agents/agenticRunDefaults";
import {
  AGENTIC_SETTINGS_CONTRIBUTION_ID,
  AGENTIC_SETTINGS_FRONTEND_MODULE_ID,
  agenticSettingsModuleDescriptor,
} from "./settingsDescriptor";
import { createAgenticSettingsModule } from "./settingsModule";

const initial: AgenticRunDefaultsSnapshot = {
  revision: 7,
  defaults: { computerAllowance: 8, delegationLifetimeSeconds: 900, responseOperators: null },
};
const disposers: Array<() => Promise<void>> = [];

describe("Agentic Engine saved run defaults", () => {
  afterEach(async () => {
    for (const dispose of disposers.splice(0).reverse()) await dispose();
    document.body.replaceChildren();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  test("declares the exact compiled module and rejects a wider facade", () => {
    expect(agenticSettingsModuleDescriptor).toMatchObject({
      id: "ai.branespace.shell.agentic-settings",
      title: "Agentic Engine",
      trust: "bundled-trusted",
      backendPluginDependencies: ["ai.branespace.core.agentic_engine"],
      views: [{ id: "settings", placement: "system.module" }],
    });
    expect(() => createAgenticSettingsModule({ operations: {
      inspectAgenticRunDefaults: vi.fn(), replaceAgenticRunDefaults: vi.fn(), fetch: vi.fn(),
    } as unknown as AgenticRunDefaultsOperations })).toThrow("not narrowly bound");
  });

  test("loads persisted settings without saving or showing editable fallback defaults", async () => {
    const pending = deferred<AgenticRunDefaultsSnapshot>();
    const operations = stubOperations();
    operations.inspectAgenticRunDefaults.mockReturnValue(pending.promise);
    const { host } = await mount(operations);
    expect(host.textContent).toContain("Loading run defaults");
    expect(input(host, "actions").matches(":disabled")).toBe(true);
    expect(input(host, "actions").value).toBe("");
    expect(button(host, "Save defaults").disabled).toBe(true);
    expect(operations.replaceAgenticRunDefaults).not.toHaveBeenCalled();

    pending.resolve(initial);
    await settled();
    expect(input(host, "actions").value).toBe("8");
    expect(input(host, "minutes").value).toBe("15");
    expect(input(host, "filters").checked).toBe(false);
    expect(host.textContent).toContain("No unsaved changes");
    expect(operations.replaceAgenticRunDefaults).not.toHaveBeenCalled();
  });

  test("saves one exact CAS replacement and applies its returned canonical values", async () => {
    const operations = stubOperations();
    const pending = deferred<AgenticRunDefaultsSnapshot>();
    operations.replaceAgenticRunDefaults.mockReturnValue(pending.promise);
    const { host } = await mount(operations);
    await settled();
    edit(input(host, "actions"), "12");
    edit(input(host, "minutes"), "0.5");
    toggle(input(host, "filters"), true);
    edit(textarea(host), "example.first\nexample.second\nexample.first");
    expect(host.textContent).toContain("Unsaved changes");
    button(host, "Save defaults").click();
    expect(button(host, "Saving…").disabled).toBe(true);
    submit(host);
    expect(operations.replaceAgenticRunDefaults).toHaveBeenCalledTimes(1);
    expect(operations.replaceAgenticRunDefaults.mock.calls[0]?.[0]).toEqual({
      expectedRevision: 7,
      defaults: { computerAllowance: 12, delegationLifetimeSeconds: 30,
        responseOperators: ["example.first", "example.second", "example.first"] },
      signal: expect.any(AbortSignal),
    });
    pending.resolve({ revision: 8, defaults: { computerAllowance: 12,
      delegationLifetimeSeconds: 30, responseOperators: ["example.first", "example.second", "example.first"] } });
    await settled();
    expect(host.textContent).toContain("Run defaults saved");
    expect(button(host, "Save defaults").disabled).toBe(true);
    expect(operations.inspectAgenticRunDefaults).toHaveBeenCalledTimes(1);
  });

  test("retains null revision and distinguishes an enabled empty filter stack from off", async () => {
    const operations = stubOperations({ ...initial, revision: null });
    const { host } = await mount(operations);
    await settled();
    toggle(input(host, "filters"), true);
    button(host, "Save defaults").click();
    await settled();
    expect(operations.replaceAgenticRunDefaults.mock.calls[0]?.[0]).toMatchObject({
      expectedRevision: null, defaults: { responseOperators: [] },
    });
    toggle(input(host, "filters"), false);
    button(host, "Save defaults").click();
    await settled();
    expect(operations.replaceAgenticRunDefaults.mock.calls[1]?.[0]).toMatchObject({
      expectedRevision: 8, defaults: { responseOperators: null },
    });
  });

  test("preserves a sub-minute saved lifetime when another field changes", async () => {
    const operations = stubOperations({ ...initial, defaults: {
      ...initial.defaults, delegationLifetimeSeconds: 7,
    } });
    const { host } = await mount(operations);
    await settled();
    edit(input(host, "actions"), "10");
    button(host, "Save defaults").click();
    await settled();
    expect(operations.replaceAgenticRunDefaults.mock.calls[0]?.[0].defaults.delegationLifetimeSeconds).toBe(7);
  });

  test("blocks invalid limits and filter IDs instead of silently truncating", async () => {
    const operations = stubOperations();
    const { host } = await mount(operations);
    await settled();
    for (const value of ["", "0", "17", "1.5"]) {
      edit(input(host, "actions"), value);
      submit(host);
      expect(button(host, "Save defaults").disabled).toBe(true);
    }
    edit(input(host, "actions"), "16");
    for (const value of ["", "0", "61", "0.001"]) {
      edit(input(host, "minutes"), value);
      submit(host);
      expect(button(host, "Save defaults").disabled).toBe(true);
    }
    edit(input(host, "minutes"), "30");
    toggle(input(host, "filters"), true);
    for (const value of ["invalid provider", "x".repeat(256), Array(33).fill("example.filter").join("\n")]) {
      edit(textarea(host), value);
      submit(host);
      expect(button(host, "Save defaults").disabled).toBe(true);
    }
    expect(host.textContent).toContain("Check the run defaults");
    expect(operations.replaceAgenticRunDefaults).not.toHaveBeenCalled();
  });

  test("discards only the local draft without issuing any mutation", async () => {
    const operations = stubOperations();
    const { host } = await mount(operations);
    await settled();
    edit(input(host, "actions"), "0");
    toggle(input(host, "filters"), true);
    edit(textarea(host), "example.filter");
    button(host, "Discard changes").click();
    expect(input(host, "actions").value).toBe("8");
    expect(input(host, "filters").checked).toBe(false);
    expect(button(host, "Save defaults").disabled).toBe(true);
    expect(operations.replaceAgenticRunDefaults).not.toHaveBeenCalled();
  });

  test.each(["conflict", "outcome_unknown", "unavailable", "refused"] as const)(
    "%s requires explicit inspection before another save", async (state) => {
      const operations = stubOperations();
      operations.replaceAgenticRunDefaults.mockRejectedValueOnce(new AgenticRunDefaultsMutationError(state));
      const { host } = await mount(operations);
      await settled();
      edit(input(host, "actions"), "12");
      button(host, "Save defaults").click();
      await settled();
      expect(button(host, "Save defaults").disabled).toBe(true);
      expect(input(host, "actions").value).toBe("12");
      submit(host);
      expect(operations.replaceAgenticRunDefaults).toHaveBeenCalledTimes(1);
      expect(operations.inspectAgenticRunDefaults).toHaveBeenCalledTimes(1);
      operations.inspectAgenticRunDefaults.mockResolvedValue({ revision: 11,
        defaults: { ...initial.defaults, computerAllowance: 10 } });
      button(host, "Reload saved settings").click();
      await settled();
      expect(input(host, "actions").value).toBe("10");
      edit(input(host, "actions"), "12");
      button(host, "Save defaults").click();
      await settled();
      expect(operations.replaceAgenticRunDefaults.mock.calls[1]?.[0].expectedRevision).toBe(11);
    },
  );

  test("a failed explicit reload cannot unlock an unknown save", async () => {
    const operations = stubOperations();
    operations.replaceAgenticRunDefaults.mockRejectedValueOnce(new Error("lost transport"));
    const { host } = await mount(operations);
    await settled();
    edit(input(host, "actions"), "12");
    button(host, "Save defaults").click();
    await settled();
    expect(host.textContent).toContain("Save result is unknown");
    operations.inspectAgenticRunDefaults.mockRejectedValueOnce(new Error("offline"));
    button(host, "Reload saved settings").click();
    await settled();
    expect(host.textContent).toContain("Run defaults unavailable");
    expect(host.textContent).not.toContain("have not been replaced");
    expect(button(host, "Save defaults").disabled).toBe(true);
    submit(host);
    expect(operations.replaceAgenticRunDefaults).toHaveBeenCalledTimes(1);
  });

  test("a late inspection after disposal cannot update the view", async () => {
    const pending = deferred<AgenticRunDefaultsSnapshot>();
    const operations = stubOperations();
    operations.inspectAgenticRunDefaults.mockReturnValue(pending.promise);
    const { host, dispose } = await mount(operations);
    const signal = operations.inspectAgenticRunDefaults.mock.calls[0]?.[0]?.signal;
    await dispose();
    expect(signal?.aborted).toBe(true);
    pending.resolve(initial);
    await settled();
    expect(host.textContent).toBe("");
    expect(operations.replaceAgenticRunDefaults).not.toHaveBeenCalled();
  });

  test("authority abort fences an ignored late save reply and any later input", async () => {
    const pending = deferred<AgenticRunDefaultsSnapshot>();
    const operations = stubOperations();
    operations.replaceAgenticRunDefaults.mockReturnValue(pending.promise);
    const { host, abortController } = await mount(operations);
    await settled();
    edit(input(host, "actions"), "12");
    button(host, "Save defaults").click();
    const signal = operations.replaceAgenticRunDefaults.mock.calls[0]?.[0].signal;
    abortController.abort();
    expect(signal?.aborted).toBe(true);
    pending.resolve({ revision: 8, defaults: { ...initial.defaults, computerAllowance: 12 } });
    await settled();
    expect(host.textContent).toContain("Settings session ended");
    expect(host.textContent).not.toContain("Run defaults saved");
    expect(button(host, "Reload saved settings").disabled).toBe(true);
    submit(host);
    expect(operations.replaceAgenticRunDefaults).toHaveBeenCalledTimes(1);
  });

  test("bounds ignored read and save requests without accepting their late replies", async () => {
    vi.useFakeTimers();
    const read = deferred<AgenticRunDefaultsSnapshot>();
    const operations = stubOperations();
    operations.inspectAgenticRunDefaults.mockReturnValueOnce(read.promise);
    const { host } = await mount(operations);
    await vi.advanceTimersByTimeAsync(8_000);
    expect(host.textContent).toContain("Run defaults unavailable");
    expect(operations.inspectAgenticRunDefaults.mock.calls[0]?.[0]?.signal?.aborted).toBe(true);
    button(host, "Reload saved settings").click();
    await vi.advanceTimersByTimeAsync(0);
    read.resolve({ revision: 1, defaults: { ...initial.defaults, computerAllowance: 1 } });
    await vi.advanceTimersByTimeAsync(0);
    expect(input(host, "actions").value).toBe("8");
    const write = deferred<AgenticRunDefaultsSnapshot>();
    operations.replaceAgenticRunDefaults.mockReturnValueOnce(write.promise);
    edit(input(host, "actions"), "12");
    button(host, "Save defaults").click();
    await vi.advanceTimersByTimeAsync(15_000);
    expect(host.textContent).toContain("Save result is unknown");
    expect(button(host, "Save defaults").disabled).toBe(true);
    write.resolve({ revision: 8, defaults: { ...initial.defaults, computerAllowance: 12 } });
    await vi.advanceTimersByTimeAsync(0);
    expect(host.textContent).toContain("Save result is unknown");
    expect(host.textContent).not.toContain("Run defaults saved");
    expect(operations.replaceAgenticRunDefaults).toHaveBeenCalledTimes(1);
  });
});

function stubOperations(snapshot: AgenticRunDefaultsSnapshot = initial) {
  return {
    inspectAgenticRunDefaults: vi.fn<AgenticRunDefaultsOperations["inspectAgenticRunDefaults"]>().mockResolvedValue(snapshot),
    replaceAgenticRunDefaults: vi.fn<AgenticRunDefaultsOperations["replaceAgenticRunDefaults"]>()
      .mockImplementation(async ({ defaults }) => ({ revision: 8, defaults })),
  };
}

async function mount(operations: AgenticRunDefaultsOperations) {
  const abortController = new AbortController();
  const disposable = () => ({ dispose() {} });
  const moduleContext: FrontendModuleContext = {
    moduleId: AGENTIC_SETTINGS_FRONTEND_MODULE_ID, abortSignal: abortController.signal,
    extensions: { contribute: disposable },
    presentations: { register: disposable, decorate: disposable },
    uiCommands: { register: disposable },
  };
  const runtime = await createAgenticSettingsModule({ operations }).activate(moduleContext);
  const context: FrontendViewContext = {
    view: { id: "settings-test", moduleId: AGENTIC_SETTINGS_FRONTEND_MODULE_ID,
      contributionId: AGENTIC_SETTINGS_CONTRIBUTION_ID, hostId: "ai.branespace.shell.native",
      createdAt: 1, title: "Agentic Engine", state: {} },
    abortSignal: abortController.signal, extensions: { createOutlet: disposable }, setTitle: vi.fn(),
  };
  const controller = await runtime.createView(AGENTIC_SETTINGS_CONTRIBUTION_ID, context);
  const host = document.createElement("div");
  document.body.append(host);
  const mounted = await controller.mount(host, context);
  let disposed = false;
  const dispose = async () => {
    if (disposed) return;
    disposed = true;
    // Exercise Solid disposal without relying on the caller's signal cleanup.
    await mounted?.dispose();
    await controller.dispose();
    await runtime.dispose();
  };
  disposers.push(dispose);
  return { host, dispose, abortController };
}

function input(root: Element, suffix: string) {
  return root.querySelector<HTMLInputElement>(`input[id$="-${suffix}"]`)!;
}
function textarea(root: Element) { return root.querySelector<HTMLTextAreaElement>("textarea")!; }
function button(root: Element, text: string) {
  const result = Array.from(root.querySelectorAll("button")).find((candidate) => candidate.textContent?.trim() === text);
  if (!result) throw new Error(`Missing button: ${text}`);
  return result;
}
function edit(element: HTMLInputElement | HTMLTextAreaElement, value: string) {
  element.value = value;
  element.dispatchEvent(new Event("input", { bubbles: true }));
}
function toggle(element: HTMLInputElement, checked: boolean) {
  element.checked = checked;
  element.dispatchEvent(new Event("change", { bubbles: true }));
}
function submit(root: Element) { root.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); }
async function settled() { await new Promise((resolve) => setTimeout(resolve, 0)); }
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((accept) => { resolve = accept; });
  return { promise, resolve };
}
