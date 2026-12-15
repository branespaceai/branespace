import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import { ROUTING_PROFILE_FAMILY, type RoutingChoices, type RoutingProfile, type RoutingProfileOperations } from "../../../../contracts/routing/routingProfiles";
import { RoutingProfileEditor } from "./RoutingProfileEditor";
import { profileButton, profileStep } from "../configuration/profileTestControls";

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
const button = (name: string) => profileButton(document.body, name);
async function mount(currentChoices = choices, savedProfile = profile) {
  const saved = vi.fn();
  const cancel = vi.fn();
  const openSettings = vi.fn();
  const operations = {
    listProfiles: vi.fn(), inspectProfile: vi.fn(), createProfile: vi.fn(), deleteProfile: vi.fn(),
    listChoices: vi.fn(async () => currentChoices), review: vi.fn(), authorize: vi.fn(),
    replaceProfile: vi.fn(async () => ({ profile, changed: true })),
  } satisfies RoutingProfileOperations;
  const host = document.createElement("div"); document.body.append(host);
  disposers.push(render(() => <RoutingProfileEditor operations={operations} profile={savedProfile} onSaved={saved} onCancel={cancel} onInspectSaved={vi.fn()} onBusyChange={vi.fn()} onOpenModuleSettings={openSettings} />, host));
  await vi.waitFor(() => expect(document.body.textContent).toContain(currentChoices.routers.length ? "No classifier selected" : "The saved router is unavailable."));
  if (currentChoices.routers.length) button("Next").click();
  return { operations, saved, openSettings, cancel };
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
  test("the main action stages the displayed version, then the final save keeps routing intent", async () => {
    const { operations, saved } = await mount();
    const changes = document.querySelector('[aria-label="Updated destination profiles"]');
    expect(changes?.textContent).toContain("Writing · writer-model");
    const advance = button("Use current version and continue");
    expect(advance.closest("footer")).not.toBeNull();
    expect(advance.type).toBe("submit");
    advance.click();
    await vi.waitFor(() => expect(document.activeElement?.textContent).toBe("Review profile"));
    expect(document.querySelector("table")?.textContent).toContain("Writing · writer-model");
    expect(document.querySelector("table")?.textContent).toContain("Writing and explanations");
    expect(operations.replaceProfile).not.toHaveBeenCalled();
    expect(operations.authorize).not.toHaveBeenCalled();
    button("Previous").click();
    expect(document.querySelector('[aria-label="Updated destination profiles"]')).toBeNull();
    button("Next").click(); button("Save and review access").click();
    await vi.waitFor(() => expect(saved).toHaveBeenCalledOnce());
    expect(operations.replaceProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      profileId: "router", expectedRevision: "r1", fallbackAlias: "writing",
      candidates: [{ ...profile.candidates[0]!, presetRevision: "current" }],
    }));
    expect(operations.authorize).not.toHaveBeenCalled();
    expect(operations.review).not.toHaveBeenCalled();
  });
  test("one footer action updates every selected changed revision and keeps edits, order and fallback", async () => {
    const writer = profile.candidates[0]!;
    const local = { ...writer, alias: "local", presetId: "local", presetRevision: "r2", description: "Local tasks" };
    const basic = { ...writer, alias: "basic", presetId: "basic", presetRevision: "r1", description: "Simple questions" };
    const { operations } = await mount({ ...choices, destinations: [
      { ...choices.destinations[0]!, ...basic, displayName: "Basic" },
      choices.destinations[0]!,
      { ...choices.destinations[0]!, ...local, presetRevision: "r3", displayName: "Local", modelId: "local-model" },
    ] }, { ...profile, candidates: [local, basic, writer], fallbackAlias: "local" });
    const changes = document.querySelector('[aria-label="Updated destination profiles"]')!;
    expect(Array.from(changes.querySelectorAll("li"), row => row.textContent)).toEqual(["Local · local-model", "Writing · writer-model"]);
    const field = document.querySelector<HTMLInputElement>('input[aria-label="When to use Local"]')!;
    field.value = "Private local tasks"; field.dispatchEvent(new Event("input", { bubbles: true }));
    button("Use current versions and continue").click();
    expect(operations.replaceProfile).not.toHaveBeenCalled();
    button("Save and review access").click();
    await vi.waitFor(() => expect(operations.replaceProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      candidates: [{ ...local, description: "Private local tasks", presetRevision: "r3" }, basic, { ...writer, presetRevision: "current" }],
      fallbackAlias: "local",
    })));
    expect(operations.authorize).not.toHaveBeenCalled();
  });
  test("step shortcuts cannot accept updated versions and cancel discards an accepted draft", async () => {
    const { operations, cancel } = await mount();
    button("Previous").click();
    profileStep(document.body, "Review profile").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(document.querySelector("h3")?.textContent).toBe("Destination profiles");
    expect(button("Use current version and continue").disabled).toBe(false);
    document.querySelector("form")!.requestSubmit();
    expect(document.querySelector("h3")?.textContent).toBe("Review profile");
    button("Cancel").click();
    expect(cancel).toHaveBeenCalledOnce();
    expect(operations.replaceProfile).not.toHaveBeenCalled();
    expect(operations.authorize).not.toHaveBeenCalled();
  });
  test("validation keeps the proposed version pending until the missing destination and invalid purpose are resolved", async () => {
    const writer = profile.candidates[0]!;
    const retired = { ...writer, alias: "retired", presetId: "retired" };
    const { operations } = await mount(choices, { ...profile, candidates: [writer, retired], fallbackAlias: retired.alias });
    const remove = button("Remove Destination 2");
    const notice = remove.closest('[role="group"]')!;
    expect(notice.textContent).toContain("Destination 2 is unavailable");
    expect(notice.textContent).toContain(retired.description);
    expect(notice.textContent).toContain("fallback");
    expect(remove.type).toBe("button");
    expect(remove.compareDocumentPosition(document.querySelector('[aria-label="Updated destination profiles"]')!))
      .toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    button("Use current version and continue").click();
    expect(document.body.textContent).toContain("Remove unavailable destinations to continue.");
    button("Remove Destination 2").click();
    const purpose = document.querySelector<HTMLInputElement>('input[aria-label="When to use Writing"]')!;
    purpose.value = " Writing"; purpose.dispatchEvent(new Event("input", { bubbles: true }));
    button("Use current version and continue").click();
    expect(document.body.textContent).toContain("Each purpose description must be valid text");
    expect(operations.replaceProfile).not.toHaveBeenCalled();
    purpose.value = "Writing"; purpose.dispatchEvent(new Event("input", { bubbles: true }));
    button("Use current version and continue").click();
    button("Save and review access").click();
    await vi.waitFor(() => expect(operations.replaceProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      candidates: [{ ...writer, description: "Writing", presetRevision: "current" }], fallbackAlias: null,
    })));
  });
  test("keeps each removal with its own destination and an available profile beside its purpose", async () => {
    const writer = { ...profile.candidates[0]!, presetRevision: "current" };
    const retired = { ...writer, alias: "retired", presetId: "retired", description: "" };
    const second = { ...retired, alias: "second", presetId: "second", description: "Summaries" };
    const { operations } = await mount(choices, { ...profile, candidates: [retired, writer, second] });
    const checkbox = document.querySelector<HTMLInputElement>('[aria-label="Writing · writer-model"]')!;
    const purpose = document.querySelector('[aria-label="When to use Writing"]')!;
    expect(checkbox.closest("li")?.contains(purpose)).toBe(true);
    expect(button("Remove Destination 3").closest('[role="group"]')?.textContent).toContain(second.description);
    profileStep(document.body, "Review profile").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(document.querySelector("h3")?.textContent).toBe("Destination profiles");
    button("Remove Destination 3").click();
    expect(document.activeElement).toBe(checkbox.closest("section"));
    expect(document.body.textContent).not.toContain(second.description);
    expect(purpose.isConnected).toBe(true);
    button("Remove Destination 1").click();
    expect(checkbox.checked).toBe(true);
    expect(operations.replaceProfile).not.toHaveBeenCalled();
    button("Next").click();
    button("Save and review access").click();
    await vi.waitFor(() => expect(operations.replaceProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      candidates: [writer], fallbackAlias: writer.alias,
    })));
  });
  test.each(["missing", "different family"])("does not replace a %s destination", async scenario => {
    const destinations = scenario === "missing" ? [] : [{ ...choices.destinations[0]!, family: "agent.run.composition_preset.sequential_function_tools_trusted_host.v1" as const }];
    const { operations } = await mount({ ...choices, destinations });
    expect(document.body.textContent).not.toContain("Use current version");
    if (scenario === "different family") {
      expect(document.querySelector<HTMLInputElement>('input[aria-label="Writing · writer-model"]')?.checked).toBe(false);
    }
    button("Next").click();
    expect(document.body.textContent).toContain("Remove unavailable destinations to continue.");
    button("Remove Destination 1").click();
    button("Next").click();
    expect(document.body.textContent).toContain("Choose at least one destination profile.");
    expect(operations.replaceProfile).not.toHaveBeenCalled();
  });
});
