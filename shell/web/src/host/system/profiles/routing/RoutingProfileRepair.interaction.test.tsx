import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import { ROUTING_PROFILE_FAMILY, type RoutingChoices, type RoutingProfile, type RoutingProfileOperations } from "../../../../contracts/routing/routingProfiles";
import { RoutingProfileEditor } from "./RoutingProfileEditor";

const profile: RoutingProfile = {
  family: ROUTING_PROFILE_FAMILY, profileId: "router", revision: "r1", status: "active", displayName: "Task router",
  routerProviderId: "router-provider", routerPluginId: "router-plugin", routerManifestDigest: "manifest", routerRuntimeArtifactRevision: "runtime", routerSettingsRevision: "s1",
  candidates: [{ alias: "writing", family: "agent.run.composition_preset.model_only.v1", presetId: "writer", presetRevision: "old", description: "Writing and explanations" }],
  fallbackAlias: "writing", createdAt: "2026-10-01", updatedAt: "2026-10-01", deletedAt: null,
};
const choices: RoutingChoices = {
  routers: [{ routerProviderId: "router-provider", routerPluginId: "router-plugin", displayName: "Router", routerManifestDigest: "manifest", routerRuntimeArtifactRevision: "runtime", routerSettingsRevision: "s2", classifier: null }],
  destinations: [{ family: profile.candidates[0]!.family, presetId: "writer", presetRevision: "current", displayName: "Writing", modelId: "writer-model" }],
};
const disposers: (() => void)[] = [];
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); });
function button(name: string) {
  const found = [...document.body.querySelectorAll<HTMLButtonElement>("button")].find(item => (item.getAttribute("aria-label") ?? item.textContent?.trim()) === name);
  if (!found) throw new Error(`Missing ${name}`);
  return found;
}
async function mount(currentChoices = choices) {
  const saved = vi.fn();
  const openSettings = vi.fn();
  const operations = {
    listProfiles: vi.fn(), inspectProfile: vi.fn(), createProfile: vi.fn(), deleteProfile: vi.fn(),
    listChoices: vi.fn(async () => currentChoices), review: vi.fn(), authorize: vi.fn(),
    replaceProfile: vi.fn(async () => ({ profile, changed: true })),
  } satisfies RoutingProfileOperations;
  const host = document.createElement("div"); document.body.append(host);
  disposers.push(render(() => <RoutingProfileEditor operations={operations} profile={profile} onSaved={saved} onCancel={vi.fn()} onInspectSaved={vi.fn()} onBusyChange={vi.fn()} onOpenModuleSettings={openSettings} />, host));
  await vi.waitFor(() => expect(document.body.textContent).toContain(currentChoices.routers.length ? "No classifier selected" : "The saved router is unavailable."));
  if (currentChoices.routers.length) button("Next").click();
  return { operations, saved, openSettings };
}
describe("explicit routing destination repair", () => {
  test("keeps settings and refresh reachable when the saved router fails its configuration checks", async () => {
    const { operations, openSettings } = await mount({ ...choices, routers: [] });
    button("Open router settings").click();
    expect(openSettings).toHaveBeenCalledExactlyOnceWith(profile.routerPluginId);
    expect(operations.replaceProfile).not.toHaveBeenCalled();
    expect(operations.authorize).not.toHaveBeenCalled();
    button("Refresh router choices").click();
    await vi.waitFor(() => expect(operations.listChoices).toHaveBeenCalledTimes(2));
    button("Next").click();
    expect(document.body.textContent).toContain("Choose a router.");
    expect(operations.replaceProfile).not.toHaveBeenCalled();
  });
  test("uses the same destination's current revision only after a click and preserves routing intent", async () => {
    const { operations, saved } = await mount();
    button("Next").click();
    expect(document.body.textContent).toContain("A saved destination changed or is unavailable");
    expect(operations.replaceProfile).not.toHaveBeenCalled();
    expect(operations.authorize).not.toHaveBeenCalled();
    button("Use current version of Writing").focus();
    button("Use current version of Writing").click();
    const purpose = document.querySelector<HTMLInputElement>('input[aria-label="When to use Writing"]')!;
    expect(purpose.value).toBe("Writing and explanations");
    expect(document.activeElement).toBe(purpose);
    expect(button("Next").disabled).toBe(false);
    button("Next").click(); button("Save and review access").click();
    await vi.waitFor(() => expect(saved).toHaveBeenCalledOnce());
    expect(operations.replaceProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      profileId: "router", expectedRevision: "r1", fallbackAlias: "writing",
      candidates: [{ ...profile.candidates[0]!, presetRevision: "current" }],
    }));
    expect(operations.authorize).not.toHaveBeenCalled();
    expect(operations.review).not.toHaveBeenCalled();
  });
  test.each(["missing", "different family"])("does not replace a %s destination", async scenario => {
    const destinations = scenario === "missing" ? [] : [{ ...choices.destinations[0]!, family: "agent.run.composition_preset.sequential_function_tools_trusted_host.v1" as const }];
    const { operations } = await mount({ ...choices, destinations });
    expect(document.body.textContent).not.toContain("Use current version");
    button("Next").click();
    expect(document.body.textContent).toContain("A saved destination changed or is unavailable");
    expect(button("Remove unavailable destination").disabled).toBe(false);
    expect(operations.replaceProfile).not.toHaveBeenCalled();
  });
});
