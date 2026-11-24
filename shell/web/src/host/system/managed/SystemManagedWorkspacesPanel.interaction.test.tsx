import { createSignal, type JSX } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { ManagedContext, ManagedContextAttempt, ManagedContextConfiguration, ManagedContextOperations } from "../../../contracts/onboarding/managedContexts";
import { SystemManagedWorkspacesPanel } from "./SystemManagedWorkspacesPanel";

const id = "10000000-0000-0000-0000-000000000001";
const configuration: ManagedContextConfiguration = {
  service_origin: "https://workspace.example", store_id: id, history_id: id, context_id: "company",
  issuer: "https://id.example", discovery_url: "https://id.example/.well-known/openid-configuration",
  client_id: "native-client", redirect_uri: "http://127.0.0.1:44100/callback", signing_algorithm: "RS256",
  resource: "https://workspace.example", issuer_ca_file: null, service_ca_file: "/private/company-ca.pem",
};
const review = { configuration, configuration_digest: "a".repeat(64) };
const context: ManagedContext = { context_id: id, ownership_relation_id: id, local_principal_id: id, configuration,
  remote_principal_id: id, remote_private_space_id: id, state: "active", revision: 1 };
const status = (attempt_id: string, state: ManagedContextAttempt["state"] = "signing_in"): ManagedContextAttempt => ({ attempt_id, state, reason: null, context: state === "completed" ? context : null });
const disposers: (() => void)[] = [];
beforeEach(() => { vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} }); vi.spyOn(window, "scrollTo").mockImplementation(() => {}); });
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });
function mount(component: () => JSX.Element) {
  const node = document.createElement("div"); document.body.append(node); disposers.push(render(component, node));
}
function button(label: string) {
  const result = [...document.querySelectorAll<HTMLButtonElement>("button")].find(element => element.textContent?.trim() === label || element.getAttribute("aria-label") === label);
  if (!result) throw new Error(`Missing ${label}`);
  return result;
}
function fixture() {
  return {
    list: vi.fn<ManagedContextOperations["list"]>(async () => []),
    review: vi.fn<ManagedContextOperations["review"]>(async () => review),
    start: vi.fn<ManagedContextOperations["start"]>(async request => status(request.attempt_id)),
    inspect: vi.fn<ManagedContextOperations["inspect"]>(async id => status(id, "ready")),
    complete: vi.fn<ManagedContextOperations["complete"]>(async id => status(id, "completed")),
    cancel: vi.fn<ManagedContextOperations["cancel"]>(async id => status(id, "cancelled")),
    leave: vi.fn<ManagedContextOperations["leave"]>(async () => ({ ...context, state: "left", revision: 2 })),
  };
}
async function reviewed() {
  if (!document.querySelector('[aria-label="Configuration source"]')) button("Connect workspace").click();
  button("Paste JSON").click();
  const input = document.querySelector("textarea")!;
  input.value = JSON.stringify(configuration); input.dispatchEvent(new Event("input", { bubbles: true }));
  button("Review configuration").click();
  await vi.waitFor(() => expect(document.body.textContent).toContain("Configuration digest"));
}
async function expandWorkspace() {
  await vi.waitFor(() => expect(document.querySelector(".managed-workspaces__name")?.textContent).toContain("company"));
  const trigger = document.querySelector<HTMLButtonElement>(".managed-workspaces__connection .br-accordion__trigger")!;
  expect(trigger.getAttribute("aria-expanded")).toBe("false");
  trigger.click();
}
async function started() {
  await reviewed(); button("Trust and sign in").click();
  await vi.waitFor(() => expect(document.body.textContent).toContain("Finish sign-in in your browser."));
}

describe("explicit local managed workspace ceremony", () => {
  test("file import opens a focused review without starting sign-in", async () => {
    const operations = fixture(); mount(() => <SystemManagedWorkspacesPanel operations={operations} active />);
    expect(document.querySelector('[aria-label="Configuration source"]')).toBeNull();
    expect(document.querySelector('input[type="file"]')).toBeNull();
    button("Connect workspace").click();
    expect(button("Import file").getAttribute("aria-selected")).toBe("true");
    expect(document.querySelector("textarea")).toBeNull();
    const input = document.querySelector<HTMLInputElement>('input[type="file"]')!;
    expect(input.hidden).toBe(true);
    const chooser = vi.spyOn(input, "click"); button("Choose configuration file…").click(); expect(chooser).toHaveBeenCalledOnce();
    const file = new File([JSON.stringify(configuration)], "workspace.json", { type: "application/json" });
    Object.defineProperty(file, "text", { value: async () => JSON.stringify(configuration) });
    Object.defineProperty(input, "files", { value: [file] }); input.dispatchEvent(new Event("change", { bubbles: true }));
    await vi.waitFor(() => expect(document.activeElement?.textContent).toBe("Review workspace trust"));
    expect(operations.review).toHaveBeenCalledExactlyOnceWith(configuration);
    expect(operations.start).not.toHaveBeenCalled(); expect(operations.complete).not.toHaveBeenCalled();
    button("Discard review").click(); button("Paste JSON").click();
    expect(document.querySelector("textarea")?.value).toBe(JSON.stringify(configuration));
  });
  test("configuration tabs preserve a draft until Back and return focus to Connect", async () => {
    const operations = fixture(); mount(() => <SystemManagedWorkspacesPanel operations={operations} active />);
    button("Connect workspace").click();
    await vi.waitFor(() => expect(document.activeElement).toBe(button("Choose configuration file…")));
    button("Paste JSON").click(); const input = document.querySelector("textarea")!;
    input.value = "draft"; input.dispatchEvent(new Event("input", { bubbles: true }));
    button("Import file").click(); expect(document.querySelector("textarea")).toBeNull();
    button("Paste JSON").click(); expect(document.querySelector("textarea")?.value).toBe("draft");
    button("Back to workspaces").click();
    await vi.waitFor(() => expect(document.activeElement).toBe(button("Connect workspace")));
    expect(document.querySelector('[aria-label="Configuration source"]')).toBeNull();
    button("Connect workspace").click(); button("Paste JSON").click();
    expect(document.querySelector("textarea")?.value).toBe("");
    expect(operations.review).not.toHaveBeenCalled(); expect(operations.start).not.toHaveBeenCalled();
  });
  test("saved-workspace loading never claims an empty result", async () => {
    const operations = fixture(); let finish!: (value: ManagedContext[]) => void;
    operations.list.mockImplementation(() => new Promise(resolve => { finish = resolve; }));
    mount(() => <SystemManagedWorkspacesPanel operations={operations} active />);
    expect(document.body.textContent).toContain("Loading saved workspaces");
    expect(document.body.textContent).not.toContain("No managed workspaces saved");
    finish([]); await vi.waitFor(() => expect(document.body.textContent).toContain("No managed workspaces saved"));
  });
  test("onboarding disposal requests cancellation of its owned unfinished ceremony", async () => {
    const operations = fixture(); mount(() => <SystemManagedWorkspacesPanel operations={operations} active onboarding />);
    await started();
    disposers.pop()!();
    expect(operations.cancel).toHaveBeenCalledExactlyOnceWith(operations.start.mock.calls[0]![0].attempt_id);
  });
  test("a failed list stays distinct from an empty list until refresh succeeds", async () => {
    const operations = fixture(); operations.list.mockRejectedValueOnce(new Error("offline"));
    mount(() => <SystemManagedWorkspacesPanel operations={operations} active />);
    await vi.waitFor(() => expect(document.body.textContent).toContain("Couldn’t load saved workspaces"));
    expect(document.body.textContent).not.toContain("No managed workspaces saved");
    button("Connect workspace").click(); button("Back to workspaces").click();
    expect(document.body.textContent).toContain("Couldn’t load saved workspaces");
    button("Refresh saved workspaces").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("No managed workspaces saved"));
    expect(document.body.textContent).not.toContain("Couldn’t load saved workspaces");
    expect(operations.start).not.toHaveBeenCalled();
  });
  test("reports an installation without optional identity support honestly", async () => {
    const operations = fixture(); operations.list.mockRejectedValue({ detailCode: "managed_context.identity_unavailable" });
    mount(() => <SystemManagedWorkspacesPanel operations={operations} active />);
    await vi.waitFor(() => expect(document.body.textContent).toContain("Managed sign-in is unavailable in this Core installation."));
    expect(operations.start).not.toHaveBeenCalled();
  });
  test("reviews locally, requires explicit trust and explicit completion, leaving Personal independent", async () => {
    const operations = fixture(); mount(() => <SystemManagedWorkspacesPanel operations={operations} active />);
    await reviewed();
    expect(operations.start).not.toHaveBeenCalled(); expect(operations.complete).not.toHaveBeenCalled();
    for (const value of Object.values(configuration).filter(value => value !== null)) expect(document.body.textContent).toContain(value);
    button("Trust and sign in").click();
    await vi.waitFor(() => expect(operations.start).toHaveBeenCalledOnce());
    await vi.waitFor(() => expect(button("Inspect sign-in").disabled).toBe(false));
    button("Inspect sign-in").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Sign-in is ready."));
    expect(operations.complete).not.toHaveBeenCalled();
    button("Complete workspace join").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Workspace saved on this device."));
    expect(operations.complete).toHaveBeenCalledExactlyOnceWith(operations.start.mock.calls[0]![0].attempt_id);
  });
  test("keeps cancellation available during completion and does not resurrect a cancelled attempt", async () => {
    const operations = fixture(); let finish!: (value: ManagedContextAttempt) => void;
    operations.complete.mockImplementation(() => new Promise(resolve => { finish = resolve; }));
    mount(() => <SystemManagedWorkspacesPanel operations={operations} active />); await started();
    button("Inspect sign-in").click(); await vi.waitFor(() => expect(document.body.textContent).toContain("Sign-in is ready."));
    button("Complete workspace join").click();
    expect(button("Cancel sign-in").disabled).toBe(false); button("Cancel sign-in").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Sign-in cancelled."));
    finish(status(operations.start.mock.calls[0]![0].attempt_id, "ready"));
    await Promise.resolve(); expect(document.body.textContent).not.toContain("Sign-in is ready.");
  });
  test("lost start acknowledgement retains the caller attempt and inspects without replay", async () => {
    const operations = fixture(); operations.start.mockRejectedValue(new Error("lost response"));
    mount(() => <SystemManagedWorkspacesPanel operations={operations} active />); await reviewed();
    button("Trust and sign in").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("request may have started"));
    const id = operations.start.mock.calls[0]![0].attempt_id;
    button("Inspect sign-in").click(); await vi.waitFor(() => expect(document.body.textContent).toContain("Sign-in is ready."));
    expect(operations.inspect).toHaveBeenCalledWith(id); expect(operations.start).toHaveBeenCalledOnce();
    expect(operations.complete).not.toHaveBeenCalled();
  });
  test("polls only while visible; closing retains the pending attempt without a mutation", async () => {
    const operations = fixture(); const [active, setActive] = createSignal(true);
    mount(() => <SystemManagedWorkspacesPanel operations={operations} active={active()} />); await started();
    vi.useFakeTimers(); setActive(false);
    await vi.advanceTimersByTimeAsync(3_000); expect(operations.inspect).not.toHaveBeenCalled(); expect(operations.cancel).not.toHaveBeenCalled();
    setActive(true); await vi.advanceTimersByTimeAsync(1_001);
    expect(operations.inspect).toHaveBeenCalledOnce(); expect(operations.complete).not.toHaveBeenCalled();
    expect(document.body.textContent).toContain("Sign-in is ready.");
  });
  test("authority replacement discards late review and saved rows", async () => {
    const first = fixture(); let finish!: (value: typeof review) => void;
    first.review.mockImplementation(() => new Promise(resolve => { finish = resolve; }));
    first.list.mockResolvedValue([context]);
    const [operations, setOperations] = createSignal<ManagedContextOperations | undefined>(first);
    mount(() => <SystemManagedWorkspacesPanel operations={operations()} active />);
    await expandWorkspace();
    button("Connect workspace").click();
    button("Paste JSON").click();
    const input = document.querySelector("textarea")!; input.value = JSON.stringify(configuration); input.dispatchEvent(new Event("input", { bubbles: true }));
    button("Review configuration").click(); setOperations(undefined); finish(review); await Promise.resolve();
    expect(document.body.textContent).not.toContain("Configuration digest"); expect(document.body.textContent).not.toContain("Leave workspace");
    expect(document.body.textContent).toContain("authority is unavailable"); expect(first.start).not.toHaveBeenCalled();
  });
  test("leave requires confirmation, and rejoin reviews the saved configuration and binds its revision", async () => {
    const operations = fixture(); operations.list.mockResolvedValue([context]);
    mount(() => <SystemManagedWorkspacesPanel operations={operations} active />);
    await expandWorkspace();
    button("Leave workspace").click(); expect(operations.leave).not.toHaveBeenCalled();
    button("Confirm leave").click(); await vi.waitFor(() => expect(document.body.textContent).toContain("Workspace left."));
    expect(operations.leave).toHaveBeenCalledExactlyOnceWith(id, 1);
    button("Review rejoin").click(); await vi.waitFor(() => expect(document.body.textContent).toContain("Review workspace rejoin"));
    expect(operations.review).toHaveBeenCalledExactlyOnceWith(configuration);
    button("Trust and sign in").click(); await vi.waitFor(() => expect(operations.start).toHaveBeenCalledOnce());
    expect(operations.start.mock.calls[0]![0]).toEqual({ action: "rejoin", attempt_id: expect.any(String), context_id: id, expected_revision: 2, configuration_digest: review.configuration_digest });
  });
  test("uncertain leave blocks replay even if a list still reports active", async () => {
    const operations = fixture(); operations.list.mockResolvedValue([context]); operations.leave.mockRejectedValue(new Error("lost"));
    mount(() => <SystemManagedWorkspacesPanel operations={operations} active />);
    await expandWorkspace();
    button("Leave workspace").click(); button("Confirm leave").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("leave outcome is uncertain"));
    button("Refresh saved workspaces").click(); await vi.waitFor(() => expect(document.body.textContent).toContain("does not prove an earlier command has stopped"));
    expect(button("Confirm leave").disabled).toBe(true); expect(operations.leave).toHaveBeenCalledOnce();
    operations.list.mockResolvedValue([{ ...context, state: "left", revision: 2 }]);
    button("Refresh saved workspaces").click(); await vi.waitFor(() => expect(document.body.textContent).toContain("Workspace left."));
  });
  test("invalid or oversized import does not invoke review or sign-in", async () => {
    const operations = fixture(); mount(() => <SystemManagedWorkspacesPanel operations={operations} active />);
    button("Connect workspace").click();
    button("Paste JSON").click();
    const input = document.querySelector("textarea")!; input.value = "a".repeat(24_577); input.dispatchEvent(new Event("input", { bubbles: true }));
    button("Review configuration").click();
    expect(document.body.textContent).toContain("valid JSON no larger than 24 KiB");
    expect(operations.review).not.toHaveBeenCalled(); expect(operations.start).not.toHaveBeenCalled();
  });
});
