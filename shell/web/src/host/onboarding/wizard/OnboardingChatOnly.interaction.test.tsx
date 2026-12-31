import { render } from "solid-js/web";
import { describe, expect, test, vi } from "vitest";
import type { ModelOnlyRunAuthority } from "../../../contracts/agents/agentic";
import type { OnboardingSnapshot } from "../../../contracts/onboarding/onboarding";
import type { RelevanceAuthorizationOperations } from "../../../contracts/relevance/relevanceAuthorizations";
import { authority, preset } from "../../../modules/agentic/interactionFixtures/profiles.test.fixture";
import { basicProfileAuthoritySelection } from "../../../modules/agentic/profiles/basicAuthority";
import { OnboardingWizard } from "./OnboardingWizard";
import { activeDisposers, agenticHost, buttonByLabel, onboardingOperations, onboardingSnapshot,
  permissionReviewAction, registryOperations, setLabeledInput, useOnboardingWizardTestSetup, waitFor } from "./onboarding.test.fixture";

const basic = preset({ compactionProviderId: "ai.branespace.context.compaction.default",
  compactionProviderPluginId: "ai.branespace.context.compaction" });

function setup(options: { saved?: boolean; fullSetup?: boolean; permitted?: boolean; otherDefault?: boolean; incompleteGrants?: boolean; genericFailure?: boolean; lost?: "saved" | "uncertain"; changedBeforeGrant?: boolean; partialStandard?: boolean } = {}) {
  let saved = !!options.saved, granted = !!options.permitted;
  const snapshot = (): OnboardingSnapshot => {
    const original = onboardingSnapshot({ openAiDefaultConnectionAvailable: saved });
    return { ...original, windowsSetupChoice: options.fullSetup, state: options.partialStandard ? "configured" : "needs_setup", chatOnlyState: options.genericFailure ? "unavailable" : saved ? "profile_configured" : "available",
      hasDefaultPreset: saved, defaultInference: saved ? { presetId: basic.presetId, providerId: basic.modelProviderId,
        providerPluginId: basic.modelProviderPluginId, modelId: basic.modelId, providerKey: "openai" } : null,
      readinessBlockers: [{ pluginId: "computer", phase: "runtime", code: "runtime_unavailable" }],
      providers: original.providers.map(provider => ({ ...provider, embeddingProviderId: null })) };
  };
  const prepare = vi.fn(async () => ({ state: "prepared" as const, providerKey: "openai", completedSteps: [], restartRequired: false }));
  const apply = vi.fn(async () => {
    saved = options.lost !== "uncertain";
    if (options.lost) throw new Error("Onboarding outcome is unknown.");
    return { state: "profile_configured" as const, inferencePresetId: basic.presetId };
  });
  const standard = vi.fn(), unrelated = vi.fn(), changed = vi.fn();
  const ops = onboardingOperations({ inspectOnboarding: vi.fn(async () => snapshot()), prepareProvider: prepare,
    applyChatOnlyOnboarding: apply, applyOnboarding: standard });
  const read = (): ModelOnlyRunAuthority => {
    const state = granted ? "active" : "missing";
    const value = authority("inspect", state, basic.modelId);
    return options.incompleteGrants ? value : { ...value, requiredGrants: [...value.requiredGrants,
      { kind: "context_compaction", state, authorityScopeSchemaId: "context.compact.authority_scope.v1", authorityScopeDigest: "sha256:" + "c".repeat(64) },
      { kind: "compaction_summary", state, authorityScopeSchemaId: "model.infer.authority_scope.v1", authorityScopeDigest: "sha256:" + "d".repeat(64) }] };
  };
  const inspect = vi.fn(async () => read());
  const grant = vi.fn(async () => { granted = true; return read(); });
  const view = agenticHost({ readChatOnlyPresetId: vi.fn(async () => options.changedBeforeGrant ? null : basic.presetId),
    listModelOnlyCompositionPresets: vi.fn(async () => ({
    defaultPresetId: options.otherDefault ? "another-preset" : basic.presetId, presets: [basic] })),
    inspectModelOnlyRunAuthority: inspect, grantModelOnlyRunAuthority: grant, listSequentialCompositionPresets: unrelated,
    listEmbeddingModelOptions: unrelated, submitModelOnlyRun: unrelated });
  const relevance: RelevanceAuthorizationOperations = {
    inspectRelevanceAuthorizations: unrelated, inspectRelevanceMaintenanceAuthorizations: unrelated, grantRelevanceAuthorization: unrelated,
    grantRelevanceMaintenanceAuthorization: unrelated, grantRelevanceEmbeddingAuthorization: unrelated,
    revokeRelevanceAuthorization: unrelated, revokeRelevanceMaintenanceAuthorization: unrelated };
  const reviewPlugin = vi.fn();
  function mount() {
    const root = document.createElement("div"); document.body.append(root);
    const dispose = render(() => <OnboardingWizard operations={ops} agenticHost={view}
      registryOperations={registryOperations()} relevanceAuthorizations={relevance} onAuthorizationChanged={changed} onOpenPluginRepair={reviewPlugin} />, root);
    activeDisposers.push(dispose);
    return () => { dispose(); root.remove(); };
  }
  return { mount, prepare, apply, standard, inspect, grant, unrelated, changed, reviewPlugin };
}

describe("Windows chat-only setup", () => {
  useOnboardingWizardTestSetup();

  test.each([false, true])("full setup can be selected without rewriting the existing profile (saved chat=%s)", async saved => {
    const s = setup({ saved, fullSetup: true }); s.mount();
    const page = document.body;
    if (saved) {
      await waitFor(() => page.textContent?.includes("Set up computer access"));
      buttonByLabel(page, "Set up computer access").click();
    }
    await waitFor(() => page.textContent?.includes("Full setup"));
    expect(page.textContent).not.toContain("Computer access needs attention");
    expect(buttonByLabel(page, "Full setup").getAttribute("aria-pressed")).toBe("true");
    await waitFor(() => !buttonByLabel(page, "Next: Inference").disabled);
    buttonByLabel(page, "Next: Inference").click();
    await waitFor(() => page.textContent?.includes("Next: Embeddings"));
    expect(s.prepare).not.toHaveBeenCalled(); expect(s.apply).not.toHaveBeenCalled();
    expect(s.standard).not.toHaveBeenCalled(); expect(s.grant).not.toHaveBeenCalled();
  });

  test("keeps a small Ollama chat model free of Agent guidance", async () => {
    const s = setup();
    s.mount();
    const page = document.body;
    await waitFor(() => page.textContent?.includes("Chat only"));
    buttonByLabel(page, "Chat only").click();
    buttonByLabel(page, "Next: Inference").click();
    const ollama = [...page.querySelectorAll("label")].find(label => label.textContent?.trim() === "Ollama")!;
    ollama.querySelector("input")!.click();
    buttonByLabel(page, "Enter model ID manually").click();
    setLabeledInput(page, "Inference model ID", "qwen3:0.6b");
    expect(page.textContent).not.toContain("This small model");
    expect(s.apply).not.toHaveBeenCalled();
  });

  test("requires a deliberate choice, saves one inference connection and verifies the Basic grants on reopen", async () => {
    const s = setup();
    const close = s.mount();
    const page = document.body;
    await waitFor(() => page.textContent?.includes("Computer access needs attention"));
    buttonByLabel(page, "Review Windows Computer plugin").click();
    expect(s.reviewPlugin).toHaveBeenCalledExactlyOnceWith("ai.branespace.provider.computer.local_windows");
    expect(s.apply).not.toHaveBeenCalled(); expect(s.grant).not.toHaveBeenCalled();
    const choice = buttonByLabel(page, "Chat only");
    expect(choice.getAttribute("aria-pressed")).toBe("false");
    buttonByLabel(page, "Next: Inference").click();
    expect(page.textContent).toContain("Choose Chat only to continue");
    choice.click();
    expect(choice.getAttribute("aria-pressed")).toBe("true");
    buttonByLabel(page, "Next: Inference").click();
    expect(page.querySelector("input[name='chat-provider']:checked")).toBeTruthy();
    expect(page.querySelector("#onboarding-step-embedding")).toBeNull();
    setLabeledInput(page, "Inference API key", "test-token");
    buttonByLabel(page, "Next: Review").click();
    expect(page.querySelector("#onboarding-step-review")?.closest("section")?.hidden).toBe(false);
    expect(page.textContent).not.toContain("Default embedding model");
    buttonByLabel(page, "Back").click();
    expect(page.querySelector("#onboarding-step-inference")?.closest("section")?.hidden).toBe(false);
    buttonByLabel(page, "Next: Review").click();
    buttonByLabel(page, "Save and review permissions").click();
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Allow conversation profile");
    expect(page.textContent).toContain("Computer commands are off for this profile");
    expect(s.prepare).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ providerKey: "openai", secretValues: { api_key: "test-token" } }));
    expect(s.apply).toHaveBeenCalledExactlyOnceWith({ providerKey: "openai", modelId: basic.modelId, signal: expect.any(AbortSignal) });
    expect(s.inspect).toHaveBeenCalledWith({ selection: basicProfileAuthoritySelection(basic), signal: expect.any(AbortSignal) });
    expect(page.querySelectorAll(".permission-review__row")).toHaveLength(1);
    expect(s.grant).not.toHaveBeenCalled();
    close();
    const closeAgain = s.mount();
    await waitFor(() => page.textContent?.includes("Review chat permissions"));
    buttonByLabel(page, "Review chat permissions").click();
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Allow conversation profile" && !permissionReviewAction()?.disabled);
    permissionReviewAction()!.click();
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Finish setup");
    expect(page.textContent).toContain("Ready for chat");
    permissionReviewAction()!.click();
    await waitFor(() => !page.querySelector(".onboarding"));
    closeAgain();
    s.mount();
    await waitFor(() => page.textContent?.includes("Ready for chat"));
    expect(page.querySelector(".onboarding")).toBeNull();
    expect(s.grant).toHaveBeenCalledTimes(1); expect(s.apply).toHaveBeenCalledTimes(1);
    expect(s.changed).toHaveBeenCalledWith("chat"); expect(s.changed).not.toHaveBeenCalledWith("standard");
    expect(s.standard).not.toHaveBeenCalled(); expect(s.unrelated).not.toHaveBeenCalled();
  });

  test.each(["saved", "uncertain"] as const)("reconciles an unacknowledged Save with a read when %s", async lost => {
    const s = setup({ lost });
    s.mount();
    const page = document.body;
    await waitFor(() => page.textContent?.includes("Chat only"));
    buttonByLabel(page, "Chat only").click();
    buttonByLabel(page, "Next: Inference").click();
    setLabeledInput(page, "Inference API key", "test-token");
    buttonByLabel(page, "Next: Review").click();
    buttonByLabel(page, "Save and review permissions").click();
    if (lost === "saved") {
      await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Allow conversation profile");
    } else {
      await waitFor(() => page.textContent?.includes("Check saved chat profile"));
      buttonByLabel(page, "Check saved chat profile").click();
      await waitFor(() => page.textContent?.includes("Core has no current chat-only default."));
      expect(buttonByLabel(page, "Chat only").getAttribute("aria-pressed")).toBe("false");
    }
    expect(s.apply).toHaveBeenCalledTimes(1); expect(s.prepare).toHaveBeenCalledTimes(1);
    expect(s.grant).not.toHaveBeenCalled(); expect(s.unrelated).not.toHaveBeenCalled();
  });

  test("a changed durable chat default prevents an already displayed grant", async () => {
    const s = setup({ saved: true, changedBeforeGrant: true });
    s.mount();
    await waitFor(() => document.body.textContent?.includes("Review chat permissions"));
    buttonByLabel(document.body, "Review chat permissions").click();
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Allow conversation profile" && !permissionReviewAction()?.disabled);
    permissionReviewAction()!.click();
    await waitFor(() => document.body.textContent?.includes("The saved chat profile changed."));
    expect(s.grant).not.toHaveBeenCalled(); expect(s.apply).not.toHaveBeenCalled();
  });

  test.each(["otherDefault", "incompleteGrants"] as const)("refuses to finish a saved chat profile with %s", async issue => {
    const s = setup({ saved: true, permitted: true, [issue]: true });
    s.mount();
    await waitFor(() => document.body.textContent?.includes("Review chat permissions"));
    buttonByLabel(document.body, "Review chat permissions").click();
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Refresh profile permissions");
    expect(document.body.textContent).not.toContain("Ready for chat");
    expect(s.grant).not.toHaveBeenCalled(); expect(s.apply).not.toHaveBeenCalled(); expect(s.unrelated).not.toHaveBeenCalled();
  });

  test("a prior incomplete standard setup offers the explicit choice without changing the saved defaults", async () => {
    const s = setup({ partialStandard: true });
    s.mount();
    await waitFor(() => document.body.textContent?.includes("Chat only"));
    expect(buttonByLabel(document.body, "Chat only").getAttribute("aria-pressed")).toBe("false");
    expect(s.prepare).not.toHaveBeenCalled(); expect(s.apply).not.toHaveBeenCalled(); expect(s.grant).not.toHaveBeenCalled();
  });

  test("a generic computer failure leaves normal setup and its embedding step available", async () => {
    const s = setup({ genericFailure: true });
    s.mount();
    await waitFor(() => document.body.textContent?.includes("Choose your workspace"));
    expect(document.body.textContent).not.toContain("Chat only");
    buttonByLabel(document.body, "Next: Inference").click();
    expect(buttonByLabel(document.body, "Next: Embeddings")).toBeTruthy();
    expect(s.apply).not.toHaveBeenCalled();
  });
});
