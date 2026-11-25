import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { UpdateSetupItem, UpdateSetupOperations, UpdateSetupSnapshot } from "../../../contracts/plugins/updateSetup";
import { createUpdateSetupController, type UpdateSetupController } from "./controller";
import { FinishUpdateSetup } from "./FinishUpdateSetup";

const disposers: (() => void)[] = [];
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); localStorage.clear(); });
const item = (ownerId: string, state: UpdateSetupItem["state"] = "permissions", ownerKind: UpdateSetupItem["ownerKind"] = "agent_profile"): UpdateSetupItem => ({
  ownerId, ownerKind, displayName: ownerId, state, reasonCodes: [], dependencyPluginIds: ["plugin.updated"],
  target: { kind: ownerKind, pluginId: null, profileId: null, profileRevision: null, family: null,
    sourcePluginId: null, focusSessionId: null, focusTurnId: null, connectionId: null, connectionTypeId: null },
});
const snapshot = (...items: UpdateSetupItem[]): UpdateSetupSnapshot => ({ items, checkedOwnerCount: items.length, complete: items.every(value => value.state === "ready") });
const tick = () => new Promise(resolve => setTimeout(resolve, 0));
function mount(operations: () => UpdateSetupOperations | undefined, onOpen = vi.fn(async (_item: UpdateSetupItem) => {}), enabled = () => true,
  preferenceScope: () => string | undefined = () => undefined) {
  let controller!: UpdateSetupController;
  const host = document.createElement("div"); document.body.append(host);
  disposers.push(render(() => {
    controller = createUpdateSetupController({ operations, preferenceScope, controls: () => undefined, enabled, focus: () => undefined, onOpen });
    return <FinishUpdateSetup controller={controller} />;
  }, host));
  return { controller, onOpen };
}
function button(label: string) {
  const found = [...document.querySelectorAll<HTMLButtonElement>("button")].find(value => value.textContent?.trim() === label);
  expect(found, label).toBeTruthy(); return found!;
}

describe("finish update setup", () => {
  test("all-setup offers combined review when the only pending item is a stale router", async () => {
    const router = item("my router", "profile_review", "routing_profile");
    const operations = { inspectUpdateSetup: vi.fn(async () => snapshot(router)),
      permissions: { review: vi.fn(async () => ({ reviewId: "router-review", expiresInSeconds: 300, entries: [] })), authorize: vi.fn() } };
    const { controller, onOpen } = mount(() => operations);
    controller.openAll(); await tick();
    button("Review changes together").click();
    await vi.waitFor(() => expect(controller.permissions.review()?.reviewId).toBe("router-review"));
    expect(onOpen).not.toHaveBeenCalled();
  });
  test("unrelated workspace updates neither cancel an inspection nor repeat a completed check", async () => {
    let finish!: (value: UpdateSetupSnapshot) => void;
    let signal: AbortSignal | undefined;
    const operations = { inspectUpdateSetup: vi.fn((options?: Parameters<UpdateSetupOperations["inspectUpdateSetup"]>[0]) => {
      signal = options?.signal;
      return new Promise<UpdateSetupSnapshot>(resolve => { finish = resolve; });
    }) };
    const [workspace, setWorkspace] = createSignal({ safeMode: false, busy: false });
    const { controller } = mount(() => operations, undefined, () => !workspace().safeMode);
    controller.openAll(); await tick();
    const originalSignal = signal;
    setWorkspace({ safeMode: false, busy: true }); await tick();
    expect(originalSignal?.aborted).toBe(false);
    expect(operations.inspectUpdateSetup).toHaveBeenCalledOnce();
    finish(snapshot(item("Agent"))); await tick();
    setWorkspace({ safeMode: false, busy: false }); await tick();
    expect(operations.inspectUpdateSetup).toHaveBeenCalledOnce();
    expect(controller.needsReview()[0]?.ownerId).toBe("Agent");
    expect(button("Review permissions")).toBeTruthy();
    // A real loss of access still invalidates the inspection and resumes once.
    setWorkspace({ safeMode: true, busy: false }); await tick();
    expect(controller.snapshot()).toBeUndefined();
    setWorkspace({ safeMode: false, busy: false }); await tick();
    expect(operations.inspectUpdateSetup).toHaveBeenCalledTimes(2);
    controller.close();
  });
  test("one review skips current owners and places module settings before profiles and routers", async () => {
    const inspectUpdateSetup = vi.fn(async (_options?: Parameters<UpdateSetupOperations["inspectUpdateSetup"]>[0]) => snapshot(item("Router", "profile_review", "routing_profile"), item("Already ready", "ready"), item("Agent"), item("Account", "connection_review", "connection"), item("Settings", "settings_review", "plugin_settings")));
    const operations = { inspectUpdateSetup };
    const { controller } = mount(() => operations);
    controller.open(["plugin.updated", "plugin.updated"]); await tick();
    expect(inspectUpdateSetup.mock.calls[0]?.[0]).toMatchObject({ updatedPluginIds: ["plugin.updated"] });
    expect(controller.pending().map(value => value.ownerId)).toEqual(["Settings", "Account", "Agent", "Router"]);
    expect(document.body.textContent).not.toContain("Already ready");
    expect(button("Review module settings").getAttribute("data-variant")).toBe("primary");
  });
  test.each([
    ["connection_definition_changed", "The plugin changed its connection settings"],
    ["indexing_connection_definition_changed", "Review them so Branespace can check semantic indexing"],
  ])("opens the exact connection and explains the review for %s", async (reason, explanation) => {
    const account = { ...item("Account", "connection_review", "connection"), reasonCodes: [reason] };
    const operations = { inspectUpdateSetup: vi.fn(async () => snapshot(item("Agent"), account)) };
    const { controller, onOpen } = mount(() => operations);
    controller.openAll(); await tick();
    expect(button("Review connection").closest("li")?.textContent).toContain("Account");
    expect(button("Review connection").closest("li")?.textContent).toContain(explanation);
    expect(button("Review permissions").closest("li")?.textContent).toContain("Agent");
    button("Review connection").click(); await tick(); await tick();
    expect(onOpen).toHaveBeenCalledExactlyOnceWith(account);
    expect(controller.needsReview()[0]?.state).toBe("connection_review");
    expect(document.body.textContent).not.toContain("Setup is ready");
  });
  test("returning from a child rechecks instead of treating a click or close as approval", async () => {
    let finishChild!: () => void;
    const onOpen = vi.fn(() => new Promise<void>(resolve => { finishChild = resolve; }));
    const inspectUpdateSetup = vi.fn(async () => snapshot(item("Agent")));
    const operations = { inspectUpdateSetup };
    const { controller } = mount(() => operations, onOpen);
    controller.openAll(); await tick(); button("Review permissions").click(); await tick();
    expect(controller.navigating()).toBe(true); expect(onOpen).toHaveBeenCalledOnce();
    finishChild(); await tick(); await tick();
    expect(inspectUpdateSetup).toHaveBeenCalledTimes(2);
    expect(controller.needsReview()[0]?.state).toBe("permissions");
    expect(button("Review permissions")).toBeTruthy();
    inspectUpdateSetup.mockResolvedValue(snapshot(item("Agent", "ready")));
    button("Refresh setup").click(); await tick();
    expect(document.body.textContent).toContain("Setup is ready"); expect(button("Done")).toBeTruthy();
  });
  test("text access and stale router choices remain distinct setup steps", async () => {
    const basic = item("Basic", "permissions", "basic_profile");
    const router = item("Router", "profile_review", "routing_profile");
    const operations = { inspectUpdateSetup: vi.fn(async () => snapshot(basic, router)) };
    const { controller, onOpen } = mount(() => operations);
    controller.openAll(); await tick();
    expect(document.body.textContent).toContain("Review text access.");
    expect(document.body.textContent).toContain("review file access separately");
    operations.inspectUpdateSetup.mockResolvedValue(snapshot({ ...basic, state: "ready" }, router));
    button("Review permissions").click(); await tick(); await tick();
    expect(onOpen).toHaveBeenCalledExactlyOnceWith(basic);
    expect(controller.pending()).toEqual([router]);
    expect(document.body.textContent).toContain("Check which profiles this router can send tasks to.");
    expect(button("Review saved profile")).toBeTruthy();
    expect(document.body.textContent).not.toContain("Setup is ready");
  });
  test("unavailable checks offer a read-only refresh, not an Allow action", async () => {
    const operations = { inspectUpdateSetup: vi.fn(async () => snapshot(item("Agent", "unavailable"))) };
    const { controller, onOpen } = mount(() => operations);
    controller.openAll(); await tick(); button("Check again").click(); await tick();
    expect(operations.inspectUpdateSetup).toHaveBeenCalledTimes(2);
    expect(onOpen).not.toHaveBeenCalled();
    expect(document.body.textContent).not.toContain("Setup is ready");
    expect(document.body.textContent).toContain("Some checks could not be completed");
    expect(button("Checks unavailable (1)").getAttribute("aria-expanded")).toBe("true");
    expect(document.querySelector('[aria-label="Unavailable checks list"] button')).toBeNull();
    expect(document.querySelector('[aria-label="Setup steps"]')).toBeNull();
  });
  test("an allowed router cannot hide a destination permission from another provider", async () => {
    const destination = { ...item("Local destination", "permissions", "basic_profile"), dependencyPluginIds: ["plugin.local"] };
    const router = item("Router", "ready", "routing_profile");
    const inspectUpdateSetup = vi.fn(async () => snapshot(router, destination));
    const { controller, onOpen } = mount(() => ({ inspectUpdateSetup }));
    controller.open(["plugin.updated"]); await tick();
    expect(controller.opened()).toBe(true);
    expect(controller.pending()).toEqual([destination]);
    expect(document.body.textContent).toContain("Local destination");
    expect(document.body.textContent).toContain("Review text access.");
    expect(document.body.textContent).not.toContain("Setup is ready");
    inspectUpdateSetup.mockResolvedValue(snapshot(router, { ...destination, state: "ready" }));
    button("Review permissions").click(); await tick(); await tick();
    expect(onOpen).toHaveBeenCalledExactlyOnceWith(destination);
    expect(inspectUpdateSetup).toHaveBeenCalledTimes(2);
    expect(controller.pending()).toEqual([]);
    expect(document.body.textContent).toContain("Setup is ready");
  });
  test("required reviews and unavailable checks are separate and actionable reviews come first", async () => {
    const unavailable = { ...item("Unavailable account", "unavailable", "connection"), reasonCodes: ["review_required"] };
    const agent = item("Agent");
    const operations = { inspectUpdateSetup: vi.fn(async () => snapshot(unavailable, agent, item("Current", "ready"))) };
    const { controller, onOpen } = mount(() => operations);
    controller.chooseUpdate(["plugin.updated"]); await tick();
    expect(controller.needsReview()[0]?.ownerId).toBe("Agent");
    expect(document.body.textContent).toContain("1 item needs review");
    expect(document.querySelector('[aria-label="Setup steps"]')?.textContent).toContain("Agent");
    expect(document.querySelector('[aria-label="Setup steps"]')?.textContent).not.toContain("Unavailable account");
    const disclosure = button("Checks unavailable (1)");
    expect(disclosure.getAttribute("aria-expanded")).not.toBe("true");
    disclosure.click(); await tick();
    const unavailableList = document.querySelector('[aria-label="Unavailable checks list"]');
    expect(unavailableList?.textContent).toContain("Unavailable account");
    button("Open details").click(); await tick(); await tick();
    expect(onOpen).toHaveBeenCalledExactlyOnceWith(unavailable);
    expect(operations.inspectUpdateSetup).toHaveBeenCalledTimes(2);
    expect(document.body.textContent).not.toContain("Setup is ready");
  });
  test("an unknown update scope requires an explicit choice before checking all saved owners", async () => {
    const operations = { inspectUpdateSetup: vi.fn(async (_options?: Parameters<UpdateSetupOperations["inspectUpdateSetup"]>[0]) => snapshot(item("Unrelated profile"))) };
    const { controller } = mount(() => operations);
    controller.open(); await tick();
    expect(operations.inspectUpdateSetup).not.toHaveBeenCalled();
    expect(document.body.textContent).toContain("No update selected");
    expect(document.body.textContent).not.toContain("Unrelated profile");
    button("Check all setup").click(); await tick();
    expect(operations.inspectUpdateSetup).toHaveBeenCalledOnce();
    expect(operations.inspectUpdateSetup.mock.calls[0]?.[0]?.updatedPluginIds).toBeUndefined();
    expect(document.body.textContent).toContain("including items unrelated to a plugin update");
    expect(document.body.textContent).toContain("Unrelated profile");
  });
  test("Later discards snapshots and an explicit resume derives fresh requirements", async () => {
    const operations = { inspectUpdateSetup: vi.fn(async (_options?: Parameters<UpdateSetupOperations["inspectUpdateSetup"]>[0]) => snapshot(item("Settings", "settings_review", "plugin_settings"))) };
    const { controller } = mount(() => operations);
    controller.open(["plugin.updated"]); await tick(); button("Later").click(); await tick();
    expect(controller.opened()).toBe(false); expect(controller.snapshot()).toBeUndefined();
    controller.open(); await tick();
    expect(operations.inspectUpdateSetup.mock.calls[1]?.[0]).toMatchObject({ updatedPluginIds: ["plugin.updated"] });
  });
  test("a replaced client for the same authority discards the old result and reads the replacement", async () => {
    let finishOld!: (value: UpdateSetupSnapshot) => void;
    const old = { inspectUpdateSetup: vi.fn(() => new Promise<UpdateSetupSnapshot>(resolve => { finishOld = resolve; })) };
    const replacement = { inspectUpdateSetup: vi.fn(async () => snapshot(item("Current owner"))) };
    const [operations, setOperations] = createSignal<UpdateSetupOperations>(old);
    const { controller } = mount(operations, undefined, undefined, () => "same-core");
    controller.openAll(); await tick(); setOperations(replacement); await tick();
    finishOld(snapshot(item("Old owner", "ready"))); await tick();
    expect(controller.pending()[0]?.displayName).toBe("Current owner");
    expect(controller.snapshot()?.complete).toBe(false);
  });
  test("a fully ready automatic check does not interrupt the user with another dialog", async () => {
    const operations = { inspectUpdateSetup: vi.fn(async () => snapshot(item("Current", "ready"))) };
    const { controller } = mount(() => operations);
    controller.open(["plugin.updated"]); await tick();
    expect(controller.opened()).toBe(false);
    controller.open(); await tick(); expect(controller.opened()).toBe(true);
    expect(document.body.textContent).toContain("No update selected");
    expect(operations.inspectUpdateSetup).toHaveBeenCalledOnce();
    button("Check all setup").click(); await tick();
    expect(document.body.textContent).toContain("Setup is ready");
  });
  test("late completion cannot reopen a review dismissed during a read", async () => {
    let finish!: (value: UpdateSetupSnapshot) => void;
    const operations = { inspectUpdateSetup: vi.fn(() => new Promise<UpdateSetupSnapshot>(resolve => { finish = resolve; })) };
    const { controller } = mount(() => operations);
    controller.openAll(); await tick(); controller.close(); finish(snapshot(item("Late owner"))); await tick();
    expect(controller.opened()).toBe(false); expect(controller.snapshot()).toBeUndefined();
  });
});
