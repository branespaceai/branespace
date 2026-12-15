import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import { ROUTING_PROFILE_FAMILY, RoutingProfileMutationError, RoutingProfileReviewError, type RoutingChoices, type RoutingProfile, type RoutingProfileOperations, type RoutingProfileReview as Review } from "../../../../contracts/routing/routingProfiles";
import type { RoutingProfileNavigationRequest } from "../../../../contracts/routing/profileNavigation";
import { RoutingProfileEditor } from "./RoutingProfileEditor";
import { RoutingProfileReview } from "./RoutingProfileReview";
import { createRoutingProfiles } from "./RoutingProfiles";
import { SystemProfilesPanel } from "../catalog/SystemProfilesPanel";
import { onboardingOperations } from "../../composition/systemSurfaceFixtures";

vi.mock("../../../../bridge/agents/agenticClient", async importOriginal => ({
  ...(await importOriginal<typeof import("../../../../bridge/agents/agenticClient")>()),
  agenticRuntimeOperations: { listProviders: vi.fn().mockResolvedValue({ runtimeStarted: true, lifecycleError: null, activationError: null, agentProviders: [], modelProviders: [], embeddingProviders: [], memoryRecallProviders: [], memoryObserveProviders: [] }) },
}));

const PROFILE: RoutingProfile = {
  compactionProviderId: "fixture.compactor", compactionProviderPluginId: "fixture.compactor.plugin",
  family: ROUTING_PROFILE_FAMILY, profileId: "router-profile", revision: "saved-r1", status: "active", displayName: "Choose for me",
  routerProviderId: "router-provider", routerPluginId: "router-plugin", routerManifestDigest: "manifest", routerRuntimeArtifactRevision: "runtime", routerSettingsRevision: "settings-r2",
  candidates: [{ alias: "basic", family: "agent.run.composition_preset.model_only.v1", presetId: "basic-profile", presetRevision: "basic-r1", description: "Writing and explanations" }],
  fallbackAlias: "basic", createdAt: "2026-10-01", updatedAt: "2026-10-01", deletedAt: null,
};
const CHOICES: RoutingChoices = {
  compactionProviders: [{ providerId: "fixture.compactor", providerPluginId: "fixture.compactor.plugin" }],
  routers: [{ routerProviderId: PROFILE.routerProviderId, routerPluginId: PROFILE.routerPluginId, displayName: "Task router", routerManifestDigest: "manifest", routerRuntimeArtifactRevision: "runtime", routerSettingsRevision: "settings-r2", classifier: { providerId: "model-provider", providerPluginId: "model-plugin", modelId: "classifier", dataEgressClass: "external" } }],
  destinations: [{ family: PROFILE.candidates[0]!.family, presetId: "basic-profile", presetRevision: "basic-r1", displayName: "Writing", modelId: "writer" }],
};
const REVIEW: Review = {
  profile: PROFILE, reviewId: "review-1", expiresInSeconds: 60,
  requirements: [{ role: "routing_disclosure", callerPluginId: "shell", capabilityName: "profile.route", riskClass: "high", authorityScopeSchemaId: "scope", authorityScopeDigest: "digest", grantStatus: "missing", grantRevision: null, destination: "Local router plugin", dataEgressClass: "local" }, { role: "classifier_model", callerPluginId: "router-plugin", capabilityName: "model.infer", riskClass: "high", authorityScopeSchemaId: "model-scope", authorityScopeDigest: "model-digest", grantStatus: "missing", grantRevision: null, destination: "External classifier", dataEgressClass: "external" }],
  destinations: [{ ...PROFILE.candidates[0]!, displayName: "Writing", state: "current", reason: null, permissionReviewPath: "/existing-review" }],
};
const disposers: (() => void)[] = [];
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); vi.useRealTimers(); vi.restoreAllMocks(); });
function operations() {
  return {
    listProfiles: vi.fn().mockResolvedValue({ profiles: [PROFILE], limit: 50, returnedCount: 1, nextAfterProfileId: null }),
    inspectProfile: vi.fn().mockResolvedValue(PROFILE), createProfile: vi.fn().mockResolvedValue({ profile: PROFILE, changed: true }), replaceProfile: vi.fn().mockResolvedValue({ profile: PROFILE, changed: true }), deleteProfile: vi.fn(),
    listChoices: vi.fn().mockResolvedValue(CHOICES), review: vi.fn().mockResolvedValue(REVIEW), authorize: vi.fn().mockResolvedValue({ profileId: PROFILE.profileId, revision: PROFILE.revision, authorized: true, duplicate: false }),
  } satisfies RoutingProfileOperations;
}
function mount(component: () => import("solid-js").JSX.Element) { const host = document.createElement("div"); document.body.append(host); disposers.push(render(component, host)); return document.body; }
function button(name: string) { const value = [...document.body.querySelectorAll<HTMLButtonElement>("button")].find(item => (item.getAttribute("aria-label") ?? item.textContent?.trim()) === name); if (!value) throw new Error(`Missing ${name}`); return value; }
async function readyEditor() {
  await vi.waitFor(() => expect(document.body.textContent).toContain("Model Plugin Model Provider (classifier)"));
  expect(document.body.querySelector('button[aria-label="Router"]')?.textContent).toContain("Task router");
}
function finish() { button("Next").click(); button("Next").click(); button("Save and review access").click(); }

describe("routing profile configuration and exact access review", () => {
  test("shows Available for a ready router in the run profiles inventory without opening a review", async () => {
    const api = { ...operations(), inspectAvailability: vi.fn().mockResolvedValue("available") };
    mount(() => <SystemProfilesPanel profiles={undefined} error={undefined} loading={false} operations={onboardingOperations({})} agenticHost={undefined} routingProfiles={api} />);
    const status = () => document.querySelector('tr[data-profile-id="router-profile"] td:nth-child(3) .br-badge');
    await vi.waitFor(() => expect(status()?.textContent).toBe("Available"));
    expect(status()?.getAttribute("data-tone")).toBe("success");
    expect(api.inspectAvailability).toHaveBeenCalledWith(expect.objectContaining({ profileId: PROFILE.profileId, expectedRevision: PROFILE.revision }));
    expect(api.review).not.toHaveBeenCalled();
    expect(api.authorize).not.toHaveBeenCalled();
  });

  test("takes a newly created router from Needs permission to Available when the user finishes its review", async () => {
    let allowed = false;
    const api = { ...operations(), inspectAvailability: vi.fn(async () => allowed ? "available" as const : "needs_permission" as const) };
    api.listProfiles.mockResolvedValueOnce({ profiles: [], limit: 50, returnedCount: 0, nextAfterProfileId: null });
    api.listChoices.mockResolvedValue({ ...CHOICES, routers: [{ ...CHOICES.routers[0]!, classifier: null }] });
    const destination = { ...PROFILE.candidates[0]!, alias: "profile_1", description: "" };
    const saved = { ...PROFILE, compactionProviderId: null, compactionProviderPluginId: null, candidates: [destination], fallbackAlias: null };
    api.createProfile.mockResolvedValue({ profile: saved, changed: true });
    api.review.mockImplementation(async () => ({ ...REVIEW, profile: saved,
      destinations: [{ ...REVIEW.destinations[0]!, ...destination }],
      requirements: [{ ...REVIEW.requirements[0]!, grantStatus: allowed ? "active" : "missing" }],
    }));
    api.authorize.mockImplementation(async () => {
      allowed = true;
      return { profileId: PROFILE.profileId, revision: PROFILE.revision, authorized: true, duplicate: false };
    });
    mount(() => <SystemProfilesPanel profiles={undefined} error={undefined} loading={false} operations={onboardingOperations({})} agenticHost={undefined} routingProfiles={api} />);
    const badge = () => document.querySelector('tr[data-profile-id="router-profile"] .profile-availability');
    await vi.waitFor(() => expect(button("Create profile").disabled).toBe(false));
    button("Create profile").click();
    const name = document.querySelector<HTMLInputElement>('input[aria-label="Profile name"]')!;
    name.value = PROFILE.displayName;
    name.dispatchEvent(new Event("input", { bubbles: true }));
    document.querySelector<HTMLInputElement>('input[aria-label="Router"]')!.click();
    await vi.waitFor(() => expect(api.listChoices).toHaveBeenCalled());
    const picker = document.querySelector<HTMLButtonElement>('button[aria-label="Router"]')!;
    const option = await vi.waitFor(() => {
      if (picker.getAttribute("aria-expanded") !== "true") {
        picker.focus(); picker.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
      }
      const item = [...document.querySelectorAll<HTMLElement>('[role="option"]')].find(element => element.textContent?.trim() === "Task router");
      expect(item).toBeDefined();
      return item!;
    });
    option.focus(); option.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    button("Next").click();
    document.querySelector<HTMLInputElement>('input[aria-label="Writing · writer"]')!.click();
    button("Next").click(); button("Save and review access").click();
    await vi.waitFor(() => expect(button("Allow reviewed access").disabled).toBe(false));
    button("Close").click();
    expect(api.createProfile).toHaveBeenCalledOnce();
    await vi.waitFor(() => expect(badge()?.textContent).toBe("Needs permission"));
    button("Review permissions for Choose for me").click();
    await vi.waitFor(() => expect(button("Allow reviewed access").disabled).toBe(false));
    expect(api.authorize).not.toHaveBeenCalled();
    button("Allow reviewed access").click();
    await vi.waitFor(() => expect(button("Done").disabled).toBe(false));
    button("Done").click();
    await vi.waitFor(() => expect(badge()?.textContent).toBe("Available"));
    expect(api.authorize).toHaveBeenCalledOnce();
    expect(api.replaceProfile).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(button("View details for Choose for me"));
  });

  test("keeps repairs and failed checks actionable without reporting a blocked router as Available", async () => {
    const api = { ...operations(), inspectAvailability: vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValue("configuration_changed") };
    mount(() => <SystemProfilesPanel profiles={undefined} error={undefined} loading={false} operations={onboardingOperations({})} agenticHost={undefined} routingProfiles={api} />);
    const badge = () => document.querySelector('tr[data-profile-id="router-profile"] .profile-availability');
    await vi.waitFor(() => expect(badge()?.textContent).toBe("Couldn’t check"));
    button("Retry check for Choose for me").click();
    await vi.waitFor(() => expect(badge()?.textContent).toBe("Setup changed"));
    button("Edit router for Choose for me").click();
    await readyEditor();
    expect(api.replaceProfile).not.toHaveBeenCalled();
    expect(api.authorize).not.toHaveBeenCalled();
  });

  test("offers an on-demand check on older nodes and shows the result on return", async () => {
    const api = { ...operations(), inspectAvailability: vi.fn().mockResolvedValueOnce("not_checked").mockResolvedValue("available") };
    api.review.mockResolvedValue({ ...REVIEW, requirements: REVIEW.requirements.map(item => ({ ...item, grantStatus: "active" })) });
    mount(() => <SystemProfilesPanel profiles={undefined} error={undefined} loading={false} operations={onboardingOperations({})} agenticHost={undefined} routingProfiles={api} />);
    await vi.waitFor(() => expect(button("Check availability for Choose for me").disabled).toBe(false));
    button("Check availability for Choose for me").click();
    await vi.waitFor(() => expect(button("Done").disabled).toBe(false));
    button("Done").click();
    await vi.waitFor(() => expect(document.querySelector('tr[data-profile-id="router-profile"] .profile-availability')?.textContent).toBe("Available"));
    expect(api.review).toHaveBeenCalledOnce();
    expect(api.authorize).not.toHaveBeenCalled();
    expect(api.replaceProfile).not.toHaveBeenCalled();
  });

  test("ignores an obsolete availability result after reconnecting", async () => {
    let finish!: (state: "available") => void;
    const first = { ...operations(), inspectAvailability: vi.fn(() => new Promise<"available">(resolve => { finish = resolve; })) };
    const next = { ...operations(), inspectAvailability: vi.fn().mockResolvedValue("unavailable") };
    const [api, setApi] = createSignal<RoutingProfileOperations>(first);
    mount(() => <SystemProfilesPanel profiles={undefined} error={undefined} loading={false} operations={onboardingOperations({})} agenticHost={undefined} routingProfiles={api()} />);
    await vi.waitFor(() => expect(first.inspectAvailability).toHaveBeenCalledOnce());
    setApi(next);
    const badge = () => document.querySelector('tr[data-profile-id="router-profile"] .profile-availability');
    await vi.waitFor(() => expect(badge()?.textContent).toBe("Unavailable"));
    finish("available"); await Promise.resolve(); await Promise.resolve();
    expect(badge()?.textContent).toBe("Unavailable");
    expect(button("Review setup for Choose for me").disabled).toBe(false);
  });
  test("repairs a changed router through explicit save and returns to its fresh permission review", async () => {
    const api = operations(), closed = vi.fn();
    const saved = { ...PROFILE, revision: "saved-r2", routerSettingsRevision: "settings-r3" };
    api.review.mockRejectedValueOnce(new RoutingProfileReviewError("router_changed")).mockResolvedValue({ ...REVIEW, profile: saved, reviewId: "review-new" });
    api.replaceProfile.mockResolvedValue({ profile: saved, changed: true });
    const request: RoutingProfileNavigationRequest = { id: "repair", target: { profileId: PROFILE.profileId, expectedRevision: PROFILE.revision } };
    mount(() => { const view = createRoutingProfiles({ operations: api, request, onNavigationClose: closed, onOpenDestination: vi.fn(), onSelectFamily: vi.fn() }); return <>{view.dialogs()}</>; });
    await vi.waitFor(() => expect(document.body.textContent).toContain("The router’s settings or plugin changed"));
    expect(button("Edit routing profile").dataset.variant).toBe("primary");
    expect(button("Refresh routing review").dataset.variant).toBe("quiet");
    button("Edit routing profile").click();
    await readyEditor();
    expect(api.inspectProfile).toHaveBeenCalledTimes(2);
    expect(api.replaceProfile).not.toHaveBeenCalled(); expect(api.authorize).not.toHaveBeenCalled();
    finish();
    await vi.waitFor(() => expect(api.review).toHaveBeenLastCalledWith(expect.objectContaining({ profileId: saved.profileId, expectedRevision: saved.revision })));
    await vi.waitFor(() => expect(button("Allow reviewed access").disabled).toBe(false));
    expect(api.replaceProfile).toHaveBeenCalledOnce(); expect(api.authorize).not.toHaveBeenCalled(); expect(closed).not.toHaveBeenCalled();
    button("Allow reviewed access").click();
    await vi.waitFor(() => expect(api.authorize).toHaveBeenCalledWith(expect.objectContaining({ expectedRevision: saved.revision, reviewId: "review-new" })));
  });
  test("reloads a changed saved profile for review without editing or granting", async () => {
    const api = operations(); const current = { ...PROFILE, revision: "saved-r2" };
    api.inspectProfile.mockResolvedValueOnce(PROFILE).mockResolvedValue(current);
    api.review.mockRejectedValueOnce(new RoutingProfileReviewError("profile_changed")).mockResolvedValue({ ...REVIEW, profile: current });
    const request: RoutingProfileNavigationRequest = { id: "reload", target: { profileId: PROFILE.profileId, expectedRevision: PROFILE.revision } };
    mount(() => { const view = createRoutingProfiles({ operations: api, request, onOpenDestination: vi.fn(), onSelectFamily: vi.fn() }); return <>{view.dialogs()}</>; });
    await vi.waitFor(() => expect(button("Reload saved profile").dataset.variant).toBe("primary"));
    button("Reload saved profile").click();
    await vi.waitFor(() => expect(api.review).toHaveBeenLastCalledWith(expect.objectContaining({ expectedRevision: current.revision })));
    expect(api.replaceProfile).not.toHaveBeenCalled(); expect(api.authorize).not.toHaveBeenCalled();
  });
  test.each(["cancel", "unknown save"])("%s does not treat router repair as confirmed", async scenario => {
    const api = operations(), closed = vi.fn();
    api.review.mockRejectedValueOnce(new RoutingProfileReviewError("router_changed"));
    api.replaceProfile.mockRejectedValue(new RoutingProfileMutationError("outcome_unknown"));
    const request: RoutingProfileNavigationRequest = { id: "repair", target: { profileId: PROFILE.profileId, expectedRevision: PROFILE.revision } };
    mount(() => { const view = createRoutingProfiles({ operations: api, request, onNavigationClose: closed, onOpenDestination: vi.fn(), onSelectFamily: vi.fn() }); return <>{view.dialogs()}</>; });
    await vi.waitFor(() => expect(button("Edit routing profile").disabled).toBe(false));
    button("Edit routing profile").click(); await readyEditor();
    if (scenario === "cancel") {
      button("Cancel").click();
      button("Close setup").click();
      await vi.waitFor(() => expect(api.review).toHaveBeenCalledTimes(2));
      expect(api.review).toHaveBeenLastCalledWith(expect.objectContaining({ expectedRevision: PROFILE.revision }));
      expect(api.replaceProfile).not.toHaveBeenCalled();
    } else {
      finish();
      await vi.waitFor(() => expect(document.body.textContent).toContain("The routing profile change could not be confirmed"));
      expect(button("Save and review access").disabled).toBe(true);
      expect(api.replaceProfile).toHaveBeenCalledOnce(); expect(api.review).toHaveBeenCalledOnce();
    }
    expect(api.authorize).not.toHaveBeenCalled(); expect(closed).not.toHaveBeenCalled();
  });
  test("a failed current-profile read offers a read-only retry and rejects a mismatched identity", async () => {
    const api = operations();
    api.inspectProfile.mockResolvedValueOnce(PROFILE).mockResolvedValueOnce({ ...PROFILE, profileId: "other-router" }).mockResolvedValue(PROFILE);
    api.review.mockRejectedValueOnce(new RoutingProfileReviewError("router_changed"));
    const request: RoutingProfileNavigationRequest = { id: "repair", target: { profileId: PROFILE.profileId, expectedRevision: PROFILE.revision } };
    mount(() => { const view = createRoutingProfiles({ operations: api, request, onOpenDestination: vi.fn(), onSelectFamily: vi.fn() }); return <>{view.dialogs()}</>; });
    await vi.waitFor(() => expect(button("Edit routing profile").disabled).toBe(false));
    button("Edit routing profile").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("The saved routing profile could not be loaded"));
    expect(api.listChoices).not.toHaveBeenCalled(); expect(api.review).toHaveBeenCalledOnce();
    button("Reload saved profile").click(); await readyEditor();
    expect(api.inspectProfile).toHaveBeenCalledTimes(3);
    expect(api.replaceProfile).not.toHaveBeenCalled(); expect(api.authorize).not.toHaveBeenCalled();
  });
  test.each(["same", "profile", "settings", "compactor"])("a destination retry skips router settings only when still current (%s)", async change => {
    const api = operations(), destination = vi.fn();
    api.review.mockResolvedValue({ ...REVIEW, destinations: [{ ...REVIEW.destinations[0]!, state: "unavailable", reason: "routing_destination_unavailable" }] });
    api.inspectProfile.mockResolvedValueOnce(PROFILE).mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValue(change === "profile" ? { ...PROFILE, revision: "saved-r2" } : PROFILE);
    api.listChoices.mockResolvedValue({ ...CHOICES, destinations: [],
      routers: change === "settings" ? [{ ...CHOICES.routers[0]!, routerSettingsRevision: "new" }] : CHOICES.routers,
      compactionProviders: change === "compactor" ? [] : CHOICES.compactionProviders });
    const request = { id: "repair", target: { profileId: PROFILE.profileId, expectedRevision: PROFILE.revision } };
    mount(() => { const view = createRoutingProfiles({ operations: api, request, onOpenDestination: destination, onSelectFamily: vi.fn() }); return <>{view.dialogs()}</>; });
    (await vi.waitFor(() => button("Edit destinations for Writing"))).click();
    await vi.waitFor(() => expect(button("Reload saved profile").disabled).toBe(false));
    button("Reload saved profile").click();
    if (change === "same") await vi.waitFor(() => expect(button("Remove Destination 1").disabled).toBe(false));
    else await readyEditor();
    expect(destination).not.toHaveBeenCalled(); expect(api.replaceProfile).not.toHaveBeenCalled(); expect(api.authorize).not.toHaveBeenCalled();
  });
  test("closing while recovery reads the current profile ignores its late response", async () => {
    const api = operations(), closed = vi.fn(); let release!: (value: RoutingProfile) => void;
    api.inspectProfile.mockResolvedValueOnce(PROFILE).mockImplementationOnce(() => new Promise(resolve => { release = resolve; }));
    api.review.mockRejectedValueOnce(new RoutingProfileReviewError("router_changed"));
    const request: RoutingProfileNavigationRequest = { id: "repair", target: { profileId: PROFILE.profileId, expectedRevision: PROFILE.revision } };
    mount(() => { const view = createRoutingProfiles({ operations: api, request, onNavigationClose: closed, onOpenDestination: vi.fn(), onSelectFamily: vi.fn() }); return <>{view.dialogs()}</>; });
    await vi.waitFor(() => expect(button("Edit routing profile").disabled).toBe(false));
    button("Edit routing profile").click();
    await vi.waitFor(() => expect(api.inspectProfile).toHaveBeenCalledTimes(2));
    button("Close").click(); release(PROFILE); await Promise.resolve(); await Promise.resolve();
    expect(closed).toHaveBeenCalledOnce(); expect(api.listChoices).not.toHaveBeenCalled(); expect(api.review).toHaveBeenCalledOnce();
    expect(document.body.textContent).not.toContain("Edit routing profile");
  });
  test("creates a Router through the existing profile type picker and preserves its name across family changes", async () => {
    const api = operations();
    mount(() => <SystemProfilesPanel profiles={undefined} error={undefined} loading={false} operations={onboardingOperations({})} agenticHost={undefined} routingProfiles={api} />);
    await vi.waitFor(() => expect(button("Create profile").disabled).toBe(false));
    expect(document.body.querySelector('tr[data-profile-id="router-profile"]')?.textContent).toContain("Router");
    button("Create profile").click();
    const name = document.body.querySelector<HTMLInputElement>('input[aria-label="Profile name"]')!;
    name.value = "My routing choice"; name.dispatchEvent(new InputEvent("input", { bubbles: true }));
    document.body.querySelector<HTMLInputElement>('input[aria-label="Router"]')!.click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Name and router"));
    expect(document.body.querySelector<HTMLInputElement>('input[aria-label="Profile name"]')!.value).toBe("My routing choice");
    document.body.querySelector<HTMLInputElement>('input[aria-label="Basic Inference"]')!.click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Create run profile"));
    expect(document.body.querySelector<HTMLInputElement>('input[aria-label="Profile name"]')!.value).toBe("My routing choice");
    expect(api.createProfile).not.toHaveBeenCalled(); expect(api.authorize).not.toHaveBeenCalled();
  });
  test("saves exact candidate revisions and separate fallback without authorizing", async () => {
    const api = operations(); const saved = vi.fn();
    mount(() => <RoutingProfileEditor operations={api} profile={PROFILE} onSaved={saved} onCancel={vi.fn()} onInspectSaved={vi.fn()} onBusyChange={vi.fn()} />);
    await readyEditor(); finish();
    await vi.waitFor(() => expect(saved).toHaveBeenCalledWith(PROFILE));
    expect(api.replaceProfile).toHaveBeenCalledWith(expect.objectContaining({ profileId: PROFILE.profileId, expectedRevision: PROFILE.revision, candidates: PROFILE.candidates, fallbackAlias: "basic" }));
    expect(api.authorize).not.toHaveBeenCalled(); expect(api.review).not.toHaveBeenCalled();
  });
  test("destination descriptions retain focus and caret through typing and save to the correct profiles", async () => {
    const api = operations();
    const second = { ...PROFILE.candidates[0]!, alias: "local", presetId: "local-profile", presetRevision: "local-r1", description: "Local tasks" };
    api.listChoices.mockResolvedValue({ ...CHOICES, destinations: [...CHOICES.destinations,
      { family: second.family, presetId: second.presetId, presetRevision: second.presetRevision, displayName: "Local computer", modelId: "local-model" },
    ] });
    mount(() => <RoutingProfileEditor operations={api} profile={{ ...PROFILE, candidates: [...PROFILE.candidates, second] }}
      onSaved={vi.fn()} onCancel={vi.fn()} onInspectSaved={vi.fn()} onBusyChange={vi.fn()} />);
    await readyEditor(); button("Next").click();
    const input = (label: string) => document.body.querySelector<HTMLInputElement>(`input[aria-label="When to use ${label}"]`)!;
    const writing = input("Writing"); const local = input("Local computer");
    for (const [label, field] of [["Writing", writing], ["Local computer", local]] as const) {
      field.focus(); field.setSelectionRange(3, 3);
      for (const character of "abc") {
        const caret = field.selectionStart!;
        field.setRangeText(character, caret, caret, "end");
        field.dispatchEvent(new InputEvent("input", { bubbles: true, data: character, inputType: "insertText" }));
        expect(field.isConnected).toBe(true);
        expect(input(label)).toBe(field);
        expect(document.activeElement).toBe(field);
        expect(field.selectionStart).toBe(caret + 1);
      }
    }
    expect(writing.value).toBe("Wriabcting and explanations");
    expect(local.value).toBe("Locabcal tasks");
    button("Next").click(); button("Save and review access").click();
    await vi.waitFor(() => expect(api.replaceProfile).toHaveBeenCalledOnce());
    expect(api.replaceProfile).toHaveBeenCalledWith(expect.objectContaining({ candidates: [
      { ...PROFILE.candidates[0]!, description: writing.value }, { ...second, description: local.value },
    ], fallbackAlias: PROFILE.fallbackAlias }));
    expect(api.authorize).not.toHaveBeenCalled();
  });
  test("removing and reselecting a destination preserves neighboring fields and clears its fallback", async () => {
    const api = operations();
    const second = { ...PROFILE.candidates[0]!, alias: "local", presetId: "local-profile", presetRevision: "local-r1", description: "Local tasks" };
    api.listChoices.mockResolvedValue({ ...CHOICES, destinations: [...CHOICES.destinations,
      { family: second.family, presetId: second.presetId, presetRevision: second.presetRevision, displayName: "Local computer", modelId: "local-model" },
    ] });
    mount(() => <RoutingProfileEditor operations={api} profile={{ ...PROFILE, candidates: [...PROFILE.candidates, second] }}
      onSaved={vi.fn()} onCancel={vi.fn()} onInspectSaved={vi.fn()} onBusyChange={vi.fn()} />);
    await readyEditor(); button("Next").click();
    const local = document.body.querySelector<HTMLInputElement>('input[aria-label="When to use Local computer"]')!;
    const toggleWriting = () => document.body.querySelector<HTMLInputElement>('input[aria-label="Writing · writer"]')!.click();
    toggleWriting();
    expect(document.body.querySelector('input[aria-label="When to use Writing"]')).toBeNull();
    expect(document.body.querySelector('input[aria-label="When to use Local computer"]')).toBe(local);
    expect(local.value).toBe("Local tasks");
    expect(document.body.querySelector('button[aria-label="If the router is unsure"]')!.textContent).toContain("Leave unresolved");
    toggleWriting();
    const writing = document.body.querySelector<HTMLInputElement>('input[aria-label="When to use Writing"]')!;
    expect(writing.value).toBe("");
    expect(document.body.querySelector('input[aria-label="When to use Local computer"]')).toBe(local);
    writing.focus(); writing.value = "New writing purpose"; writing.dispatchEvent(new Event("input", { bubbles: true }));
    expect(document.activeElement).toBe(writing);
    button("Next").click(); button("Save and review access").click();
    await vi.waitFor(() => expect(api.replaceProfile).toHaveBeenCalledOnce());
    expect(api.replaceProfile).toHaveBeenCalledWith(expect.objectContaining({ candidates: [second,
      { ...PROFILE.candidates[0]!, alias: "profile_1", description: "New writing purpose" },
    ], fallbackAlias: null }));
  });
  test("offers the native Web/image Agent as a destination and explicit fallback", async () => {
    const api = operations();
    const native = { family: "agent.run.composition_preset.sequential_trusted_host.v5" as const,
      presetId: "native-agent", presetRevision: "native-r1", displayName: "Weather and illustration Agent", modelId: "agent-model" };
    api.listChoices.mockResolvedValue({ ...CHOICES, destinations: [...CHOICES.destinations, native] });
    mount(() => <RoutingProfileEditor operations={api} profile={PROFILE} onSaved={vi.fn()} onCancel={vi.fn()} onInspectSaved={vi.fn()} onBusyChange={vi.fn()} />);
    await readyEditor(); button("Next").click();
    document.body.querySelector<HTMLInputElement>('input[aria-label="Weather and illustration Agent · agent-model"]')!.click();
    const purpose = document.body.querySelector<HTMLInputElement>('input[aria-label="When to use Weather and illustration Agent"]')!;
    purpose.value = "Use Web search and image generation"; purpose.dispatchEvent(new Event("input", { bubbles: true }));
    const fallback = document.body.querySelector<HTMLButtonElement>('button[aria-label="If the router is unsure"]')!;
    fallback.focus(); fallback.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    await vi.waitFor(() => {
      const option = Array.from(document.body.querySelectorAll<HTMLElement>('[role="option"]')).find(item => item.textContent?.trim() === native.displayName);
      expect(option).toBeDefined();
      option!.focus(); option!.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    });
    button("Next").click(); button("Save and review access").click();
    await vi.waitFor(() => expect(api.replaceProfile).toHaveBeenCalledOnce());
    expect(api.replaceProfile).toHaveBeenCalledWith(expect.objectContaining({
      candidates: [...PROFILE.candidates, { alias: "profile_1", family: native.family, presetId: native.presetId,
        presetRevision: native.presetRevision, description: purpose.value }], fallbackAlias: "profile_1",
    }));
    expect(api.authorize).not.toHaveBeenCalled();
  });
  test("removing a changed destination withdraws its proposed update", async () => {
    const api = operations(); api.listChoices.mockResolvedValue({ ...CHOICES, destinations: [{ ...CHOICES.destinations[0]!, presetRevision: "basic-r2" }] });
    mount(() => <RoutingProfileEditor operations={api} profile={PROFILE} onSaved={vi.fn()} onCancel={vi.fn()} onInspectSaved={vi.fn()} onBusyChange={vi.fn()} />);
    await readyEditor(); button("Next").click();
    expect(button("Use current version and continue").disabled).toBe(false);
    document.querySelector<HTMLInputElement>(`input[aria-label="Writing · ${CHOICES.destinations[0]!.modelId}"]`)!.click();
    expect(document.querySelector('[aria-label="Updated destination profiles"]')).toBeNull();
    button("Next").click(); expect(document.body.textContent).toContain("Choose at least one destination profile.");
    expect(api.replaceProfile).not.toHaveBeenCalled();
  });
  test.each([" Purpose with spaces ", "é".repeat(2049), "bad\ud800text"])("keeps invalid purpose text visible and refuses save (%s)", async description => {
    const api = operations();
    mount(() => <RoutingProfileEditor operations={api} profile={{ ...PROFILE, candidates: [{ ...PROFILE.candidates[0]!, description }] }} onSaved={vi.fn()} onCancel={vi.fn()} onInspectSaved={vi.fn()} onBusyChange={vi.fn()} />);
    await readyEditor(); button("Next").click(); button("Next").click();
    expect(document.body.textContent).toContain("Each purpose description must be valid text");
    expect(api.replaceProfile).not.toHaveBeenCalled();
  });
  test("unknown save requires inspection and never automatically retries", async () => {
    const api = operations(); api.replaceProfile.mockRejectedValue(new RoutingProfileMutationError("outcome_unknown")); const inspect = vi.fn();
    mount(() => <RoutingProfileEditor operations={api} profile={PROFILE} onSaved={vi.fn()} onCancel={vi.fn()} onInspectSaved={inspect} onBusyChange={vi.fn()} />);
    await readyEditor(); finish(); await vi.waitFor(() => expect(document.body.textContent).toContain("could not be confirmed"));
    expect(button("Save and review access").disabled).toBe(true); button("Inspect saved profiles").click(); expect(inspect).toHaveBeenCalledOnce(); expect(api.replaceProfile).toHaveBeenCalledOnce();
  });
  test("discloses classifier and context separately and authorizes only the displayed review", async () => {
    const api = operations(); const destination = vi.fn();
    api.review.mockResolvedValueOnce(REVIEW).mockResolvedValue({ ...REVIEW, requirements: REVIEW.requirements.map(item => ({ ...item, grantStatus: "active" })) });
    mount(() => <RoutingProfileReview operations={api} profile={PROFILE} onOpenDestination={destination} />);
    await vi.waitFor(() => expect(document.body.textContent).toContain("External classifier"));
    expect(document.body.textContent).toContain("canonical conversation history");
    expect(document.body.textContent).toContain("Results show the last review"); expect(api.authorize).not.toHaveBeenCalled();
    button("Review permissions for Writing").click(); expect(destination).toHaveBeenCalledWith(PROFILE.candidates[0]); expect(api.authorize).not.toHaveBeenCalled();
    button("Allow reviewed access").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("No further routing approval is needed"));
    expect(api.authorize).toHaveBeenCalledWith(expect.objectContaining({ profileId: PROFILE.profileId, expectedRevision: PROFILE.revision, reviewId: "review-1" }));
    await vi.waitFor(() => expect(api.review).toHaveBeenCalledTimes(2));
    expect(button("Review permissions for Writing")).toBeDefined(); expect(api.authorize).toHaveBeenCalledOnce();
  });
  test("expired review cannot authorize", async () => {
    vi.useFakeTimers(); const api = operations();
    mount(() => <RoutingProfileReview operations={api} profile={PROFILE} />);
    await vi.advanceTimersByTimeAsync(0); await vi.advanceTimersByTimeAsync(60_001);
    expect(document.body.textContent).toContain("This review expired");
    expect([...document.body.querySelectorAll('button')].some(item => item.textContent === "Allow reviewed access")).toBe(false);
    expect(button("Refresh routing review").dataset.variant).toBe("primary");
    expect(api.authorize).not.toHaveBeenCalled();
  });

  test("shows readable recipients while preserving exact permission details", async () => {
    const api = operations();
    const profile = { ...PROFILE, routerProviderId: "ai.branespace.profile.router.default", routerPluginId: "ai.branespace.profile.router" };
    const requirements = REVIEW.requirements.map(item => ({ ...item,
      destination: item.role === "routing_disclosure" ? profile.routerProviderId : "ai.branespace.provider.ollama.default:gemma4:latest",
      dataEgressClass: item.role === "routing_disclosure" ? "local_process" : "user_owned_remote",
    }));
    api.review.mockResolvedValue({ ...REVIEW, profile, requirements });
    mount(() => <RoutingProfileReview operations={api} profile={profile} />);
    await vi.waitFor(() => expect(document.body.querySelector('[aria-label="Routing access requirements"]')?.textContent).toContain("Ollama (gemma4:latest)"));
    const list = document.body.querySelector('[aria-label="Routing access requirements"]')!;
    expect(list.textContent).toContain("Profile Router");
    expect(list.textContent).toContain("This device");
    expect(list.textContent).toContain("Your remote service");
    expect(list.textContent).not.toContain("ai.branespace");
    expect(list.querySelectorAll(".routing-access__requirement")).toHaveLength(2);
    expect(list.querySelectorAll('td[data-label="Permission"] .br-badge[data-tone="warning"]')).toHaveLength(2);
    expect(list.textContent).toContain("High risk");
    button("Technical details and saved choices").click();
    const exact = document.body.querySelector('[aria-label="Exact permission recipients"]')!;
    expect(exact.textContent).toContain(requirements[1]!.destination);
    expect(exact.textContent).toContain("model-scope · model-digest");
    expect(api.authorize).not.toHaveBeenCalled();
  });

  test("compact tables retain every exact profile's permissions, recipients, risk and revoked state", async () => {
    const api = operations();
    const context = { ...REVIEW.requirements[0]!, role: "context_compaction" as const,
      destination: "ai.branespace.context.compaction.default", dataEgressClass: "none", grantStatus: "revoked" as const };
    const requirements = [
      ...REVIEW.requirements.map(item => ({ ...item, profileId: PROFILE.profileId, profileDisplayName: "Shared name" })),
      { ...context, profileId: PROFILE.profileId, profileDisplayName: "Shared name" },
      { ...context, profileId: "other-profile", profileDisplayName: "Shared name", grantStatus: "active" as const,
        authorityScopeDigest: "other-profile-scope" },
    ];
    api.review.mockResolvedValue({ ...REVIEW, requirements });
    mount(() => <RoutingProfileReview operations={api} profile={PROFILE} onOpenDestination={vi.fn()} />);
    await vi.waitFor(() => expect(document.querySelectorAll('.routing-access__requirement')).toHaveLength(4));
    const table = document.querySelector<HTMLTableElement>('table[aria-label="Routing access requirements"]')!;
    expect([...table.querySelectorAll('thead th')].map(item => item.textContent)).toEqual(["Requested access", "Recipient", "Risk", "Permission"]);
    const groups = table.querySelectorAll('tbody');
    expect(groups).toHaveLength(2);
    expect(groups[0]!.querySelectorAll('.routing-access__requirement')).toHaveLength(3);
    expect(groups[1]!.querySelectorAll('.routing-access__requirement')).toHaveLength(1);
    expect(groups[0]!.textContent).toContain("Previously revoked");
    expect(groups[1]!.textContent).toContain("Allowed");
    expect(table.textContent).toContain("No external transfer");
    expect(table.querySelectorAll('.routing-access__risk')).toHaveLength(4);
    const destinations = document.querySelector('table[aria-label="Destination permission reviews"]')!;
    expect(destinations.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(destinations.textContent).toContain("Not reviewed");
    expect(button("Review permissions for Writing").dataset.variant).toBe("primary");
    expect(document.querySelector('[aria-label="Destination profile permissions"]')?.textContent).toContain("before it can run");
    expect(document.body.textContent).toContain("Attachment contents and Memory are excluded from routing");
    expect(api.authorize).not.toHaveBeenCalled();
  });

  test("keyboard focus exposes exact recipient identities without granting access", async () => {
    const api = operations();
    const exactRecipient = "ai.branespace.provider.ollama.default:gemma4:latest";
    api.review.mockResolvedValue({ ...REVIEW, requirements: [{ ...REVIEW.requirements[1]!, destination: exactRecipient }] });
    mount(() => <RoutingProfileReview operations={api} profile={PROFILE} />);
    await vi.waitFor(() => expect(document.querySelector('.routing-access__recipient')?.textContent).toBe("Ollama (gemma4:latest)"));
    const target = document.querySelector<HTMLElement>('.routing-access__recipient')!;
    target.focus();
    await vi.waitFor(() => {
      const tooltip = document.querySelector('[role="tooltip"][aria-hidden="false"]')!;
      expect(tooltip?.textContent).toBe(exactRecipient);
      expect(target.getAttribute("aria-describedby")).toContain(tooltip.id);
    });
    expect(api.authorize).not.toHaveBeenCalled();
  });

  test.each([
    ["routing_destination_revision_changed", "Writing", "Writing", "New version", "Review the current version"],
    ["routing_destination_unavailable", "Destination 1", "Destination 1", "Unavailable", "Remove or replace it"],
    ["routing_destination_unavailable", "Writing", "Writing", "Unavailable", "Remove or replace it"],
    ["routing_destination_companion_unavailable", "Writing", "Writing", "Unavailable", "compatible Basic Inference profile"],
    ["routing_destination_changed", "profile_1", "Destination 1", "Unavailable", "Check this saved destination"],
    ["routing_destination_revision_changed", "profile_1", "profile_1", "New version", "Review the current version"],
  ])("explains %s for %s without opening or granting a different revision", async (reason, name, label, status, detail) => {
    const api = operations(); const destination = vi.fn();
    const candidate = { ...PROFILE.candidates[0]!, alias: "profile_1" };
    const profile = { ...PROFILE, candidates: [candidate], fallbackAlias: candidate.alias };
    api.review.mockResolvedValue({ ...REVIEW, profile, destinations: [
      { ...REVIEW.destinations[0]!, ...candidate, state: "unavailable", displayName: name, reason },
    ] });
    mount(() => <RoutingProfileReview operations={api} profile={profile} onOpenDestination={destination} />);
    await vi.waitFor(() => expect(document.querySelector(".routing-access__destination strong")?.textContent).toBe(label));
    const row = button(`Review permissions for ${label}`).closest("tr")!;
    expect(row.textContent).toContain(detail); expect(row.textContent).toContain(status);
    expect(document.body.textContent).not.toContain("Allow reviewed access");
    expect(document.querySelector('[aria-label="Routing permission review steps"]')).toBeNull();
    expect(button(`Review permissions for ${label}`).disabled).toBe(true);
    button(`Review permissions for ${label}`).click();
    expect(destination).not.toHaveBeenCalled(); expect(api.authorize).not.toHaveBeenCalled();
  });

  test("the dialog keeps approval in its footer and changes its primary action only after a confirmed read", async () => {
    const api = operations();
    api.review.mockResolvedValueOnce(REVIEW).mockResolvedValue({ ...REVIEW, requirements: REVIEW.requirements.map(item => ({ ...item, grantStatus: "active" })) });
    const request: RoutingProfileNavigationRequest = { id: "permissions", target: { profileId: PROFILE.profileId, expectedRevision: PROFILE.revision } };
    const destination = vi.fn();
    mount(() => { const view = createRoutingProfiles({ operations: api, request, onOpenDestination: destination, onSelectFamily: vi.fn() }); return <>{view.dialogs()}</>; });
    await vi.waitFor(() => expect(document.body.textContent).toContain("Needs permission"));
    const allow = button("Allow reviewed access");
    expect(allow.closest('[role="dialog"]')?.getAttribute("data-size")).toBe("large");
    expect(allow.closest('.profile-access-footer')).not.toBeNull();
    expect(allow.dataset.variant).toBe("primary");
    expect(button("Review permissions for Writing").dataset.variant).toBe("primary");
    expect(document.body.querySelectorAll('.profile-access-footer [data-variant="primary"]')).toHaveLength(1);
    allow.click();
    await vi.waitFor(() => expect(button("Done").dataset.variant).toBe("primary"));
    expect(button("Done").closest('.profile-access-footer')).not.toBeNull();
    expect(button("Refresh routing review").dataset.variant).toBe("quiet");
    expect(document.body.querySelectorAll('.profile-access-footer [data-variant="primary"]')).toHaveLength(1);
    expect(document.activeElement?.textContent).toBe("Router access is allowed");
    expect(destination).not.toHaveBeenCalled();
    button("Review permissions for Writing").click(); expect(destination).toHaveBeenCalledWith(PROFILE.candidates[0], expect.any(Function), undefined);
  });

  test.each(["unknown grant", "failed confirmation"])("%s keeps recovery primary and does not show allowed or retry", async scenario => {
    const api = operations();
    if (scenario === "unknown grant") api.authorize.mockRejectedValue(new Error("private failure"));
    else api.review.mockResolvedValueOnce(REVIEW).mockRejectedValue(new Error("private failure"));
    mount(() => <RoutingProfileReview operations={api} profile={PROFILE} onReturn={vi.fn()} />);
    await vi.waitFor(() => expect(document.body.textContent).toContain("Needs permission"));
    button("Allow reviewed access").click();
    await vi.waitFor(() => expect(button("Refresh routing review").disabled).toBe(false));
    expect(button("Refresh routing review").dataset.variant).toBe("primary");
    expect(button("Close").dataset.variant).toBe("quiet");
    expect(document.body.querySelector('h3')?.textContent).not.toBe("Router access is allowed");
    expect(document.body.textContent).not.toContain("No further routing approval is needed");
    expect(document.body.textContent).not.toContain("private failure");
    expect(api.authorize).toHaveBeenCalledOnce();
    expect(api.review).toHaveBeenCalledTimes(scenario === "unknown grant" ? 1 : 2);
  });

  test("expired allowed evidence is no longer presented as current permission", async () => {
    vi.useFakeTimers(); const api = operations();
    api.review.mockResolvedValue({ ...REVIEW, requirements: REVIEW.requirements.map(item => ({ ...item, grantStatus: "active" })) });
    mount(() => <RoutingProfileReview operations={api} profile={PROFILE} onReturn={vi.fn()} />);
    await vi.advanceTimersByTimeAsync(0);
    expect(button("Done").dataset.variant).toBe("primary");
    await vi.advanceTimersByTimeAsync(60_001);
    expect(button("Refresh routing review").dataset.variant).toBe("primary");
    expect(document.body.querySelector('h3')?.textContent).toBe("Review router access");
    expect(document.body.textContent).toContain("Refresh needed");
    expect(api.authorize).not.toHaveBeenCalled();
  });
  test("navigation rejects stale revision and ignores an earlier delayed inspection", async () => {
    const api = operations(); let release!: (profile: RoutingProfile) => void;
    api.inspectProfile.mockImplementationOnce(() => new Promise(resolve => { release = resolve; })).mockResolvedValueOnce({ ...PROFILE, revision: "changed" });
    const [request, setRequest] = createSignal<RoutingProfileNavigationRequest>({ id: "1", target: { profileId: PROFILE.profileId, expectedRevision: PROFILE.revision } });
    mount(() => { const presentation = createRoutingProfiles({ operations: api, get request() { return request(); }, onOpenDestination: vi.fn(), onSelectFamily: vi.fn() }); return <>{presentation.dialogs()}</>; });
    await vi.waitFor(() => expect(api.inspectProfile).toHaveBeenCalledOnce());
    setRequest({ id: "2", target: { profileId: PROFILE.profileId, expectedRevision: PROFILE.revision } });
    await vi.waitFor(() => expect(document.body.textContent).toContain("This routing profile changed"));
    release(PROFILE); await Promise.resolve(); await Promise.resolve(); expect(api.review).not.toHaveBeenCalled(); expect(api.authorize).not.toHaveBeenCalled();
  });
});
