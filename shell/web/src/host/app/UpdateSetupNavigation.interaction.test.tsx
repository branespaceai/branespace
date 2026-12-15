import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { UpdatePermissionOperations, UpdateSetupItem, UpdateSetupSnapshot } from "../../contracts/plugins/updateSetup";
import type { OpenRoutingProfileDetails } from "../../contracts/routing/profileNavigation";
import { ProductSurfaceHost } from "./SurfaceHost";

type WorkspaceNavigation = { onOpenRoutingProfileDetails: OpenRoutingProfileDetails; onOpenPlugins: () => void };
const captured = vi.hoisted(() => ({ settings: undefined as Record<string, unknown> | undefined, modules: undefined as Record<string, unknown> | undefined,
  workspace: undefined as WorkspaceNavigation | undefined }));
vi.mock("../workspace/composition/ShellCompositionWorkspace", () => ({ ShellCompositionWorkspace: (props: WorkspaceNavigation) => {
  captured.workspace = props;
  const node = document.createElement("textarea"); node.value = "Preserved draft"; node.dataset.workspace = ""; return node;
} }));
vi.mock("../system/composition/SystemSurface", () => ({ SystemSurface: (props: Record<string, unknown>) => {
  captured.settings = props; return <p>Existing settings</p>;
} }));
vi.mock("../system/modules/DeclaredModuleHost", () => ({ DeclaredModuleHost: (props: Record<string, unknown>) => {
  captured.modules = props; return <p>Existing modules</p>;
} }));
const disposers: (() => void)[] = [];
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); captured.settings = undefined; captured.modules = undefined; captured.workspace = undefined; });
const tick = () => new Promise(resolve => setTimeout(resolve, 0));
const profile: UpdateSetupItem = {
  ownerKind: "basic_profile", ownerId: "basic", displayName: "Quick answers", state: "permissions",
  reasonCodes: ["permissions_required"], dependencyPluginIds: ["updated.provider"],
  target: { kind: "basic_profile", pluginId: null, profileId: "basic", profileRevision: "revision-1",
    family: "agent.run.composition_preset.model_only.v1", sourcePluginId: null, focusSessionId: null, focusTurnId: null, connectionId: null, connectionTypeId: null },
};
const value = (item: UpdateSetupItem): UpdateSetupSnapshot => ({ complete: item.state === "ready", checkedOwnerCount: 1, items: [item] });
function mount(item: UpdateSetupItem, autoOpen = true, permissions?: UpdatePermissionOperations) {
  const inspectUpdateSetup = vi.fn(async () => value(item));
  const host = document.createElement("div"); document.body.append(host);
  disposers.push(render(() => <ProductSurfaceHost updateSetup={{ inspectUpdateSetup, permissions }}
    pluginSettings={undefined} pluginLifecycle={undefined} pluginRegistries={undefined}
    onboarding={undefined} agenticHost={undefined} />, host));
  if (autoOpen) (captured.settings!.onPluginChangesSettled as (ids: readonly string[]) => void)(["updated.provider"]);
  return { inspectUpdateSetup, host };
}
function click(label: string) {
  const button = [...document.querySelectorAll<HTMLButtonElement>("button")].find(item => item.textContent?.trim() === label);
  expect(button).toBeTruthy(); button!.click();
}

describe("update setup navigation", () => {
  test.each(["ready", "permissions"] as const)("automatic %s checks keep Plugins Manager open", async state => {
    const { inspectUpdateSetup } = mount({ ...profile, state }, false);
    captured.workspace!.onOpenPlugins();
    const manager = document.querySelector(".system-modal");
    expect(manager).not.toBeNull();
    (captured.settings!.onPluginChangesSettled as (ids: readonly string[]) => void)(["updated.provider"]);
    await tick();
    expect(inspectUpdateSetup).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ updatedPluginIds: ["updated.provider"] }));
    if (state === "permissions") click("Later");
    await tick();
    expect(document.querySelector(".system-modal")).toBe(manager);
    expect(captured.settings!.sectionRequest).toMatchObject({ section: "plugins" });
  });

  test("a router can recover from the composer after reload without a remembered update or sending the draft", async () => {
    const review = vi.fn<UpdatePermissionOperations["review"]>(async () => ({ reviewId: "fresh", entries: [], expiresInSeconds: 300 }));
    const authorize = vi.fn<UpdatePermissionOperations["authorize"]>();
    const { host, inspectUpdateSetup } = mount({ ...profile, state: "ready" }, false, { review, authorize });
    expect(captured.settings!.pendingUpdateSetup).toBe(false);
    const draft = host.querySelector<HTMLTextAreaElement>("[data-workspace]")!;
    await expect(captured.workspace!.onOpenRoutingProfileDetails({
      profileId: "router", expectedRevision: "router-revision", repairPluginIds: ["updated.provider"],
    })).resolves.toBe("closed");
    expect(review).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ updatedPluginIds: ["updated.provider"] }));
    expect(inspectUpdateSetup).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ updatedPluginIds: ["updated.provider"] }));
    expect(authorize).not.toHaveBeenCalled();
    expect(host.querySelector("[data-workspace]")).toBe(draft);
    expect(draft.value).toBe("Preserved draft");
  });
  test("a changed agent tool opens the exact saved profile at tool selection", async () => {
    const changed: UpdateSetupItem = { ...profile, ownerKind: "agent_profile", state: "profile_review",
      reasonCodes: ["profile_binding_changed"], target: { ...profile.target, kind: "agent_profile",
        profileId: "weather-agent", family: "agent.run.composition_preset.sequential_function_tools_trusted_host.v1" } };
    const { host } = mount(changed, false);
    // Let Kobalte hold the closing frame, as it does during the CSS exit animation.
    host.appendChild(document.createElement("style")).textContent = ".system-modal { animation-name: br-dialog-out; }";
    captured.workspace!.onOpenPlugins();
    await tick();
    const settings = document.querySelector(".system-modal p");
    expect(settings).not.toBeNull();
    (captured.settings!.onPluginChangesSettled as (ids: readonly string[]) => void)(["updated.provider"]);
    await tick(); click("Review tools"); await tick();
    expect(document.querySelector(".system-modal p")).toBe(settings);
    expect(captured.settings!.visible).toBe(true);
    expect(captured.settings!.sectionRequest).toMatchObject({ section: "profiles", setupProfileRequest: {
      profileId: "weather-agent", expectedRevision: "revision-1", mode: "edit", initialStep: "tools",
    } });
  });
  test("native Agent review reaches the existing profile permission screen", async () => {
    const native: UpdateSetupItem = { ...profile, ownerKind: "agent_profile", ownerId: "native", displayName: "Agent",
      target: { ...profile.target, kind: "agent_profile", profileId: "native", family: "agent.run.composition_preset.sequential_trusted_host.v5" } };
    const { inspectUpdateSetup } = mount(native); await tick(); click("Review permissions"); await tick();
    expect(captured.settings!.sectionRequest).toMatchObject({ section: "profiles", setupProfileRequest: {
      profileId: "native", expectedRevision: "revision-1", family: native.target.family, mode: "permissions",
    } });
    (captured.settings!.onClose as () => void)(); await tick(); await tick();
    expect(inspectUpdateSetup).toHaveBeenCalledTimes(2);
  });
  test("records a verified update without opening setup, then resumes only that plugin", async () => {
    const { inspectUpdateSetup } = mount(profile, false);
    expect(captured.settings!.pendingUpdateSetup).toBe(false);
    (captured.settings!.onPluginChangeVerified as (id: string) => void)("updated.provider");
    expect(captured.settings!.pendingUpdateSetup).toBe(true);
    expect(inspectUpdateSetup).not.toHaveBeenCalled();
    (captured.settings!.onResumeUpdateSetup as () => void)(); await tick();
    expect(inspectUpdateSetup).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ updatedPluginIds: ["updated.provider"] }));
  });
  test("manual plugin review keeps a ready result visible without scanning everything", async () => {
    const { inspectUpdateSetup } = mount({ ...profile, state: "ready" }, false);
    (captured.settings!.onReviewPluginUpdateSetup as (id: string) => void)("updated.provider"); await tick();
    expect(inspectUpdateSetup).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ updatedPluginIds: ["updated.provider"] }));
    expect(document.body.textContent).toContain("Setup is ready");
  });
  test("explicit all-setup inspection does not replace the remembered update scope", async () => {
    const { inspectUpdateSetup } = mount(profile); await tick(); click("Later");
    (captured.settings!.onCheckAllSetup as () => void)(); await tick();
    expect(inspectUpdateSetup).toHaveBeenLastCalledWith(expect.objectContaining({ updatedPluginIds: undefined }));
    click("Later");
    (captured.settings!.onResumeUpdateSetup as () => void)(); await tick();
    expect(inspectUpdateSetup).toHaveBeenLastCalledWith(expect.objectContaining({ updatedPluginIds: ["updated.provider"] }));
  });
  test("connection review opens the exact account editor and returns to current setup", async () => {
    const account: UpdateSetupItem = { ...profile, ownerKind: "connection", ownerId: "saved-account", displayName: "Model account", state: "connection_review",
      target: { ...profile.target, kind: "connection", connectionId: "saved-account", connectionTypeId: "example.account",
        profileId: null, profileRevision: null, family: null } };
    const { inspectUpdateSetup, host } = mount(account); await tick();
    click("Review connection"); await tick();
    expect(captured.settings!.sectionRequest).toMatchObject({ section: "connections", connectionReviewRequest: {
      connectionId: "saved-account", connectionTypeId: "example.account",
    } });
    (captured.settings!.onClose as () => void)(); await tick(); await tick();
    expect(inspectUpdateSetup).toHaveBeenCalledTimes(2);
    expect(document.body.textContent).toContain("Review connection");
    expect(document.body.textContent).not.toContain("Setup is ready");
    expect(host.querySelector<HTMLTextAreaElement>("[data-workspace]")!.value).toBe("Preserved draft");
  });
  test("opens an exact existing profile review and returns to fresh status while preserving the composer", async () => {
    const { inspectUpdateSetup, host } = mount(profile); await tick();
    const draft = host.querySelector<HTMLTextAreaElement>("[data-workspace]")!;
    click("Review permissions"); await tick();
    expect(captured.settings!.sectionRequest).toMatchObject({ section: "profiles", setupProfileRequest: {
      profileId: "basic", expectedRevision: "revision-1", mode: "permissions", family: profile.target.family,
    } });
    inspectUpdateSetup.mockResolvedValue(value({ ...profile, state: "ready" }));
    (captured.settings!.onClose as () => void)(); await tick(); await tick();
    expect(inspectUpdateSetup).toHaveBeenCalledTimes(2);
    expect(document.body.textContent).toContain("Setup is ready");
    expect(host.querySelector("[data-workspace]")).toBe(draft); expect(draft.value).toBe("Preserved draft");
  });
  test("module settings return to the combined review and closure alone never marks them ready", async () => {
    const module: UpdateSetupItem = { ...profile, ownerKind: "plugin_settings", ownerId: "updated.provider", displayName: "Provider settings", state: "settings_review",
      target: { ...profile.target, kind: "plugin_settings", pluginId: "updated.provider", profileId: null, profileRevision: null, family: null } };
    const { inspectUpdateSetup } = mount(module); await tick(); click("Review module settings"); await tick();
    expect(captured.modules!.moduleRequest).toMatchObject({ pluginId: "updated.provider" });
    (captured.modules!.onRequestRestoreFocus as () => void)(); await tick(); await tick();
    expect(inspectUpdateSetup).toHaveBeenCalledTimes(2);
    expect(document.body.textContent).toContain("Check the settings this module will use.");
    expect(document.body.textContent).not.toContain("Setup is ready");
  });
  test("a profile's module-settings detour returns to the profile before completing the setup step", async () => {
    const { inspectUpdateSetup } = mount(profile); await tick(); click("Review permissions"); await tick();
    const request = captured.settings!.sectionRequest;
    (captured.settings!.onOpenModuleSettings as (id: string) => void)("updated.provider"); await tick();
    expect(inspectUpdateSetup).toHaveBeenCalledOnce();
    expect(document.body.textContent).not.toContain("Finish update setup");
    (captured.modules!.onRequestRestoreFocus as () => void)(); await tick(); await tick();
    expect(inspectUpdateSetup).toHaveBeenCalledOnce();
    expect(captured.settings!.sectionRequest).toBe(request);
    expect(document.body.textContent).not.toContain("Finish update setup");
    (captured.settings!.onClose as () => void)(); await tick(); await tick();
    expect(inspectUpdateSetup).toHaveBeenCalledTimes(2);
    expect(document.body.textContent).toContain("Finish update setup");
  });
  test("a profile's Run-controls detour returns only after Run controls closes", async () => {
    const { inspectUpdateSetup } = mount(profile); await tick(); click("Review permissions"); await tick();
    (captured.settings!.onOpenRunControls as () => void)(); await tick();
    expect(inspectUpdateSetup).toHaveBeenCalledOnce();
    expect(document.body.textContent).not.toContain("Finish update setup");
    document.querySelector<HTMLButtonElement>('button[aria-label="Close run controls"]')!.click();
    await tick(); await tick();
    expect(inspectUpdateSetup).toHaveBeenCalledTimes(2);
    expect(document.body.textContent).toContain("Finish update setup");
  });
});
