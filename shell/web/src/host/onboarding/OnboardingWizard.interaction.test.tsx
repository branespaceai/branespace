import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import {
  afterEach,
  beforeEach,
  describe,
  expect,
  test,
  vi,
} from "vitest";

import {
  activeDisposers,
  agenticHost,
  advanceWizard,
  buttonByLabel,
  deferred,
  jsonResponse,
  labeledValue,
  onboardingOperations,
  onboardingSnapshot,
  pluginProjection,
  registryOperations,
  setLabeledInput,
  waitFor,
} from "./onboarding.test.fixture";
import { OnboardingCommandRejectedError } from "../../bridge/onboarding/onboardingClient";
import type { AgenticHostOperations } from "../../contracts/agents/agentic";
import type {
  OnboardingApplyResult,
  OnboardingOperations,
  OnboardingSnapshot,
} from "../../contracts/onboarding/onboarding";
import type {
  PluginRegistryList,
  PluginRegistryOperations,
} from "../../contracts/plugins/pluginRegistry";
import { OnboardingWizard } from "./OnboardingWizard";
import type { ManagedContextOperations } from "../../contracts/onboarding/managedContexts";
import { authority, defaultCatalog, defaultSequentialCatalog } from "../../modules/agentic/interactionFixtures/profiles.test.fixture";
import type { RelevanceAuthorizationOperations } from "../../contracts/relevance/relevanceAuthorizations";
import type { AgenticViewOperations } from "../../contracts/agents/agentic";

describe("OnboardingWizard mixed-provider composition", () => {
  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
    document.body.replaceChildren();
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input) =>
        jsonResponse(pluginProjection(String(input))),
      ),
    );
  });

  afterEach(() => {
    for (const dispose of activeDisposers.splice(0)) dispose();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    document.body.replaceChildren();
  });

  test("keeps personal mode independent of engine and explicitly opens managed join", async () => {
    const list = vi.fn(async () => []);
    const managed = { list } as unknown as ManagedContextOperations;
    const host = document.createElement("div"); document.body.append(host);
    activeDisposers.push(render(() => <OnboardingWizard openRequest={1}
      operations={onboardingOperations({ inspectOnboarding: vi.fn().mockResolvedValue(onboardingSnapshot()) })}
      agenticHost={agenticHost({})} registryOperations={registryOperations()} managedContexts={managed} />, host));
    await waitFor(() => document.body.textContent?.includes("Choose your workspace"));
    expect(document.querySelector<HTMLInputElement>('input[type="radio"][aria-label="Personal"]')?.checked).toBe(true);
    expect(document.body.textContent).toContain("No braneID account is needed.");
    expect(document.body.textContent).toContain("Personal uses this Core’s selected database.");
    expect(document.body.textContent).not.toContain("local SQLite"); expect(list).not.toHaveBeenCalled();
    document.querySelector<HTMLInputElement>('input[type="radio"][aria-label="Join managed workspace"]')!.click();
    await waitFor(() => document.body.textContent?.includes("Choose configuration file…"));
    expect(list).toHaveBeenCalledOnce(); expect(document.body.textContent).toContain("Joining does not upload Personal conversations.");
    buttonByLabel(document.body, "Connection requirements").click();
    expect(document.body.textContent).toContain("ask your administrator to enroll it before sending messages");
    buttonByLabel(document.body, "Continue personal Core setup").click();
    expect(document.querySelector<HTMLInputElement>('input[type="radio"][aria-label="Personal"]')?.checked).toBe(true);
    expect(document.body.textContent).not.toContain("Choose configuration file…");
  });

  const primary = () => document.querySelector<HTMLButtonElement>(".permission-review__footer .ui-async-button");
  async function action(label: string) {
    await waitFor(() => primary()?.textContent?.trim() === label && !primary()!.disabled);
    primary()!.click();
  }
  function openDecision(label: string) {
    const control = Array.from(document.querySelectorAll<HTMLButtonElement>(".permission-review__row"))
      .find(button => button.querySelector("strong")?.textContent === label);
    expect(control).toBeDefined();
    control!.click();
  }

  async function permissionsWizard(options: {
    grantFails?: boolean;
    inspected?: AgenticViewOperations["inspectModelOnlyRunAuthority"];
    profileUnavailable?: boolean;
    savedSetup?: boolean;
    initiallyAuthorized?: boolean;
    profiles?: NonNullable<AgenticViewOperations["listSequentialCompositionPresets"]>;
  } = {}) {
    let profileActive = options.initiallyAuthorized ?? false;
    let queryActive = options.initiallyAuthorized ?? false;
    let modelActive = options.initiallyAuthorized ?? false;
    let indexingActive = options.initiallyAuthorized ?? false;
    const scope = `sha256:${"a".repeat(64)}`;
    const query = () => ({ routes: [{ sourcePluginId: "ai.example.records", state: queryActive ? "authorized" as const : "permission_needed" as const,
      authorityScopeDigest: scope, disclosureClass: "query_content" as const, destinationId: "example.local", dataEgressClass: "local_process" }] });
    const maintenance = () => ({ routes: [{ sourcePluginId: "ai.example.records", state: indexingActive ? "authorized" as const : modelActive ? "permission_needed" as const : "unavailable" as const,
      ...(modelActive ? { authorityScopeDigest: scope, destinationId: "example.local", dataEgressClass: "local_process",
        embeddingRecipientId: "ai.branespace.provider.ollama.embedding", embeddingDataEgressClass: "local_process", embeddingBindingDigest: scope, embeddingTargetDigest: scope }
        : { embeddingPermission: { callerPluginId: "example.vector", providerId: "ai.branespace.provider.ollama.embedding", modelId: "embed-model", dataEgressClass: "local_process", authorityScopeDigest: scope, bindingDigest: scope } }),
    }] });
    const relevance: RelevanceAuthorizationOperations = {
      inspectRelevanceAuthorizations: vi.fn(async () => query()),
      inspectRelevanceMaintenanceAuthorizations: vi.fn(async () => maintenance()),
      grantRelevanceAuthorization: vi.fn(async () => { queryActive = true; return query(); }),
      grantRelevanceEmbeddingAuthorization: vi.fn(async () => { modelActive = true; return maintenance(); }),
      grantRelevanceMaintenanceAuthorization: vi.fn(async () => { indexingActive = true; return maintenance(); }),
      revokeRelevanceAuthorization: vi.fn(), revokeRelevanceMaintenanceAuthorization: vi.fn(),
    };
    const inspect = vi.fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>(options.inspected ?? (async ({ selection }) => authority("inspect", profileActive ? "active" : "missing", selection.modelId, selection.executionProfile)));
    const grant = vi.fn<AgenticViewOperations["grantModelOnlyRunAuthority"]>(async ({ selection }) => {
      profileActive = true;
      if (options.grantFails) throw new Error("response lost");
      return authority("grant", "active", selection.modelId, selection.executionProfile);
    });
    const operations = onboardingOperations({
      inspectOnboarding: vi.fn().mockResolvedValue(options.savedSetup ? {
        ...onboardingSnapshot(), state: "configured", readinessState: "ready",
        hasDefaultPreset: true, hasDefaultEmbeddingPreset: true,
      } : onboardingSnapshot()),
      applyOnboarding: vi.fn().mockResolvedValue({ state: "configured", completedSteps: [], inferencePresetId: "preset", embeddingPresetId: "embedding", restartRequired: false }),
    });
    const changed = vi.fn();
    const [openRequest, setOpenRequest] = createSignal<number | undefined>(options.savedSetup ? 1 : undefined);
    const [focus, setFocus] = createSignal({ sessionId: "11111111-1111-4111-8111-111111111111" });
    const host = document.createElement("div"); document.body.append(host);
    const dispose = render(() => <OnboardingWizard operations={operations} registryOperations={registryOperations()}
      relevanceAuthorizations={relevance} relevanceFocus={focus()} moduleName={id => id === "ai.example.records" ? "Example Records" : id}
      onAuthorizationChanged={changed}
      openRequest={openRequest()}
      agenticHost={agenticHost({ listModelOnlyCompositionPresets: async () => defaultCatalog(),
        listSequentialCompositionPresets: options.profiles ?? (async () => options.profileUnavailable ? {
          ...defaultSequentialCatalog(), presets: defaultSequentialCatalog().presets.map(preset => ({
            ...preset, availability: "unavailable", availabilityReason: "The selected Memory binding is unavailable.",
          })),
        } : defaultSequentialCatalog()),
        inspectModelOnlyRunAuthority: inspect, grantModelOnlyRunAuthority: grant })} />, host);
    activeDisposers.push(dispose);
    if (options.savedSetup) {
      await waitFor(() => document.body.textContent?.includes("Review setup permissions"));
      buttonByLabel(document.body, "Review setup permissions").click();
    } else {
      await waitFor(() => document.body.textContent?.includes("Embedding provider"));
      for (const label of ["Next: Inference", "Next: Embeddings", "Next: Review"]) {
        await waitFor(() => !buttonByLabel(document.body, label).disabled);
        buttonByLabel(document.body, label).click();
      }
      buttonByLabel(document.body, "Save and review permissions").click();
    }
    await waitFor(() => document.body.textContent?.includes("Review permissions"));
    return { grant, inspect, relevance, changed, dispose, scope, operations, setFocus,
      reopen: () => setOpenRequest(value => (value ?? 0) + 1), revokeQuery: () => { queryActive = false; } };
  }

  test("guides four separate decisions, handles the model prerequisite, and verifies again at Finish", async () => {
    const fixture = await permissionsWizard();
    await waitFor(() => document.body.textContent?.includes("0 of 4 decisions complete") && !primary()?.disabled);
    expect(document.querySelectorAll('.permission-review__row[aria-expanded="true"]')).toHaveLength(1);
    expect(document.querySelector(".permission-review [role=tablist], .permission-review table")).toBeNull();
    openDecision("Index Example Records");
    await action("Review embedding access");
    expect(document.querySelector('.permission-review__row[aria-expanded="true"]')?.textContent).toContain("Use Ollama");
    expect(fixture.relevance.grantRelevanceEmbeddingAuthorization).not.toHaveBeenCalled();
    expect(fixture.relevance.grantRelevanceMaintenanceAuthorization).not.toHaveBeenCalled();
    openDecision("Chat with OpenAI");
    expect(fixture.grant).not.toHaveBeenCalled();
    await action("Allow conversation profile");
    await waitFor(() => document.body.textContent?.includes("1 of 4 decisions complete"));
    expect(fixture.grant).toHaveBeenCalledWith(expect.objectContaining({ selection: expect.objectContaining({
      modelId: "gpt-5.6", executionProfile: "agent.run.sequential.conversation_tools_trusted_host.v4",
    }) }));
    openDecision("Chat with OpenAI");
    await action("Review next permission");
    await action("Allow related-item search");
    await action("Allow Ollama to process text");
    expect(fixture.relevance.grantRelevanceMaintenanceAuthorization).not.toHaveBeenCalled();
    await action("Allow background indexing");
    await waitFor(() => document.body.textContent?.includes("4 of 4 decisions complete"));
    expect(document.querySelectorAll('.permission-review__row[aria-expanded="true"]')).toHaveLength(0);
    expect(fixture.relevance.grantRelevanceEmbeddingAuthorization).toHaveBeenCalledWith(expect.objectContaining({
      sourcePluginId: "ai.example.records", authorityScopeDigest: fixture.scope, embeddingBindingDigest: fixture.scope, authorizeExactScope: true,
    }));
    expect(fixture.relevance.grantRelevanceAuthorization).toHaveBeenCalledWith(expect.objectContaining({
      focus: { sessionId: "11111111-1111-4111-8111-111111111111" }, sourcePluginId: "ai.example.records", authorityScopeDigest: fixture.scope,
    }));
    fixture.revokeQuery();
    await action("Finish setup");
    await waitFor(() => document.body.textContent?.includes("Permissions changed while setup was open"));
    expect(document.body.textContent).toContain("3 of 4 decisions complete");
    expect(fixture.operations.applyOnboarding).toHaveBeenCalledOnce();
    expect(fixture.relevance.grantRelevanceAuthorization).toHaveBeenCalledTimes(1);
    await action("Allow related-item search");
    await action("Finish setup");
    await waitFor(() => document.querySelector(".onboarding") === null);
    expect(fixture.grant).toHaveBeenCalledOnce();
    expect(fixture.relevance.grantRelevanceAuthorization).toHaveBeenCalledTimes(2);
    expect(fixture.relevance.grantRelevanceEmbeddingAuthorization).toHaveBeenCalledOnce();
    expect(fixture.relevance.grantRelevanceMaintenanceAuthorization).toHaveBeenCalledOnce();
  });

  test("an uncertain profile grant requires read-only reconciliation and is never repeated", async () => {
    const fixture = await permissionsWizard({ grantFails: true });
    await action("Allow conversation profile");
    await waitFor(() => document.body.textContent?.includes("command was not repeated"));
    expect(primary()?.textContent?.trim()).not.toBe("Finish setup");
    buttonByLabel(document.body, "Refresh profile permissions").click();
    await waitFor(() => document.body.textContent?.includes("1 of 4 decisions complete"));
    expect(fixture.grant).toHaveBeenCalledTimes(1);
    expect(fixture.relevance.grantRelevanceAuthorization).not.toHaveBeenCalled();
  });

  test("Finish later preserves only granted decisions and reopening reads them from Core", async () => {
    const fixture = await permissionsWizard({ savedSetup: true });
    await action("Allow conversation profile");
    await waitFor(() => primary()?.textContent?.trim() === "Allow related-item search");
    openDecision("Index Example Records");
    await action("Review embedding access");
    buttonByLabel(document.body, "View exact permission").click();
    await waitFor(() => document.querySelector(".permission-review table")?.textContent?.includes("embed-model"));
    buttonByLabel(document.body, "Finish later").click();
    await waitFor(() => document.querySelector(".onboarding") === null);
    expect(fixture.relevance.grantRelevanceEmbeddingAuthorization).not.toHaveBeenCalled();
    expect(fixture.relevance.grantRelevanceMaintenanceAuthorization).not.toHaveBeenCalled();
    const reads = vi.mocked(fixture.relevance.inspectRelevanceAuthorizations).mock.calls.length;
    fixture.reopen();
    await waitFor(() => document.body.textContent?.includes("Review setup permissions"));
    buttonByLabel(document.body, "Review setup permissions").click();
    await waitFor(() => document.body.textContent?.includes("1 of 4 decisions complete") && !primary()?.disabled);
    expect(fixture.relevance.inspectRelevanceAuthorizations).toHaveBeenCalledTimes(reads + 1);
    expect(primary()?.textContent).toBe("Allow related-item search");
    expect(fixture.grant).toHaveBeenCalledOnce();
    expect(fixture.relevance.grantRelevanceAuthorization).not.toHaveBeenCalled();
    expect(fixture.operations.applyOnboarding).not.toHaveBeenCalled();
  });

  test("a lost relevance grant response requires an explicit read and never repeats the grant", async () => {
    const fixture = await permissionsWizard({ savedSetup: true });
    const grant = vi.mocked(fixture.relevance.grantRelevanceAuthorization);
    const save = grant.getMockImplementation()!;
    grant.mockImplementationOnce(async options => { await save(options); throw new Error("response lost"); });
    await waitFor(() => primary()?.textContent?.trim() === "Allow conversation profile" && !primary()?.disabled);
    openDecision("Find related items while chatting");
    await action("Allow related-item search");
    await waitFor(() => document.body.textContent?.includes("change could not be confirmed"));
    expect(document.body.textContent).toContain("Refresh to check progress");
    await action("Refresh permissions");
    await waitFor(() => document.body.textContent?.includes("1 of 4 decisions complete"));
    expect(grant).toHaveBeenCalledOnce();
    expect(fixture.grant).not.toHaveBeenCalled();
    expect(fixture.changed).not.toHaveBeenCalled();
  });

  test("groups a shared model scope once, keeps sources separate, and discloses image egress", async () => {
    const fixture = await permissionsWizard({ savedSetup: true });
    const sources = ["ai.example.art", "ai.example.records"];
    const permission = { callerPluginId: "example.vector", providerId: "example.remote", modelId: "image-model",
      dataEgressClass: "external_provider", includesImages: true, authorityScopeDigest: fixture.scope, bindingDigest: fixture.scope };
    vi.mocked(fixture.relevance.inspectRelevanceMaintenanceAuthorizations).mockResolvedValue({ routes: sources.map(sourcePluginId => ({
      sourcePluginId, state: "unavailable", embeddingPermission: permission,
    })) });
    vi.mocked(fixture.relevance.inspectRelevanceAuthorizations).mockResolvedValue({ routes: [
      { sourcePluginId: "ai.example.art", state: "not_participating" },
      { sourcePluginId: "ai.example.records", state: "not_declared" },
    ] });
    fixture.setFocus({ sessionId: "22222222-2222-4222-8222-222222222222" });
    await waitFor(() => document.body.textContent?.includes("Index ai.example.art") && !primary()?.disabled);
    expect(document.body.textContent).toContain("0 of 4 decisions complete");
    expect(document.body.textContent).not.toContain("Find related items while chatting");
    openDecision("Index Example Records");
    await action("Review embedding access");
    expect(primary()?.textContent).toBe("Allow example.remote to process text and images");
    const body = document.querySelector('.permission-review__body:not([hidden])')!;
    expect(body.textContent).toContain("image-model");
    expect(body.textContent).toContain("External provider");
    expect(body.textContent).toContain("text and generated images");
    buttonByLabel(body, "View exact permission").click();
    await waitFor(() => body.querySelector("table")?.textContent?.includes(sources.join(", ")));
    expect(fixture.relevance.grantRelevanceEmbeddingAuthorization).not.toHaveBeenCalled();
  });

  test("late results for the previous conversation cannot advance the new review", async () => {
    const fixture = await permissionsWizard({ savedSetup: true });
    const result = deferred<Awaited<ReturnType<RelevanceAuthorizationOperations["grantRelevanceAuthorization"]>>>();
    vi.mocked(fixture.relevance.grantRelevanceAuthorization).mockReturnValueOnce(result.promise);
    await waitFor(() => primary()?.textContent?.trim() === "Allow conversation profile" && !primary()?.disabled);
    openDecision("Find related items while chatting");
    await action("Allow related-item search");
    primary()!.click();
    const [{ signal }] = vi.mocked(fixture.relevance.grantRelevanceAuthorization).mock.calls[0]!;
    fixture.setFocus({ sessionId: "33333333-3333-4333-8333-333333333333" });
    expect(signal?.aborted).toBe(true);
    result.resolve({ routes: [{ sourcePluginId: "ai.example.records", state: "authorized" }] });
    await waitFor(() => primary()?.textContent?.trim() === "Allow conversation profile" && !primary()?.disabled);
    expect(document.body.textContent).toContain("0 of 4 decisions complete");
    expect(fixture.relevance.grantRelevanceAuthorization).toHaveBeenCalledOnce();
    expect(fixture.changed).not.toHaveBeenCalled();
  });

  test("an empty indexing inspection keeps Finish unavailable and can be recovered by a read", async () => {
    const fixture = await permissionsWizard({ savedSetup: true, initiallyAuthorized: true });
    vi.mocked(fixture.relevance.inspectRelevanceMaintenanceAuthorizations).mockResolvedValueOnce({ routes: [] });
    await action("Finish setup");
    await waitFor(() => primary()?.textContent?.trim() === "Refresh permissions");
    expect(document.body.textContent).toContain("no conversation or indexing routes available to verify");
    await action("Refresh permissions");
    await waitFor(() => primary()?.textContent?.trim() === "Finish setup");
    expect(fixture.relevance.grantRelevanceMaintenanceAuthorization).not.toHaveBeenCalled();
  });

  test("a different conversation needs its own Finish even if both conversations have all permissions", async () => {
    const gate = deferred<void>();
    let waitForProfile = false;
    const fixture = await permissionsWizard({ savedSetup: true, initiallyAuthorized: true,
      inspected: async ({ selection }) => {
        if (waitForProfile) await gate.promise;
        return authority("inspect", "active", selection.modelId, selection.executionProfile);
      },
    });
    await waitFor(() => primary()?.textContent?.trim() === "Finish setup" && !primary()?.disabled);
    waitForProfile = true;
    await action("Finish setup");
    await waitFor(() => fixture.inspect.mock.calls.length === 2);
    fixture.setFocus({ sessionId: "44444444-4444-4444-8444-444444444444" });
    gate.resolve();
    await waitFor(() => document.body.textContent?.includes("permission review changed"));
    expect(document.querySelector(".onboarding")).not.toBeNull();
    await action("Finish setup");
    await waitFor(() => document.querySelector(".onboarding") === null);
    expect(fixture.grant).not.toHaveBeenCalled();
  });

  test("finishes when discovery and authority reads each fit their budget but together exceed eight seconds", async () => {
    let slow = false;
    const fixture = await permissionsWizard({ savedSetup: true, initiallyAuthorized: true,
      profiles: async () => {
        if (slow) await new Promise(resolve => window.setTimeout(resolve, 5_300));
        return defaultSequentialCatalog();
      },
      inspected: async ({ selection, signal }) => {
        if (slow) await new Promise(resolve => window.setTimeout(resolve, 3_900));
        if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
        return authority("inspect", "active", selection.modelId, selection.executionProfile);
      },
    });
    await waitFor(() => primary()?.textContent?.trim() === "Finish setup" && !primary()?.disabled);
    slow = true; vi.useFakeTimers();
    buttonByLabel(document.body, "Finish setup").click();
    await vi.advanceTimersByTimeAsync(8_100);
    expect(document.body.textContent).toContain("Checking current profile permissions");
    await vi.advanceTimersByTimeAsync(1_100);
    expect(document.querySelector(".onboarding")).toBeNull();
    expect(fixture.grant).not.toHaveBeenCalled();
    expect(fixture.operations.applyOnboarding).not.toHaveBeenCalled();
    expect(fixture.relevance.grantRelevanceAuthorization).not.toHaveBeenCalled();
  });

  test.each(["discovery", "inspection"] as const)("a timed-out %s read remains bounded and can be refreshed without a grant", async stage => {
    let stall = false;
    let rejectedSignal: AbortSignal | undefined;
    const waitUntilAborted = (signal?: AbortSignal) => new Promise<never>((_, reject) => {
      rejectedSignal = signal;
      signal!.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
    });
    const fixture = await permissionsWizard({ savedSetup: true, initiallyAuthorized: true,
      profiles: async ({ signal } = {}) => stall && stage === "discovery" ? waitUntilAborted(signal) : defaultSequentialCatalog(),
      inspected: async ({ selection, signal }) => stall && stage === "inspection" ? waitUntilAborted(signal)
        : authority("inspect", "active", selection.modelId, selection.executionProfile),
    });
    await waitFor(() => primary()?.textContent?.trim() === "Finish setup" && !primary()?.disabled);
    stall = true; vi.useFakeTimers();
    buttonByLabel(document.body, "Finish setup").click();
    await vi.advanceTimersByTimeAsync(8_000);
    expect(rejectedSignal?.aborted).toBe(true);
    expect(document.body.textContent).toContain("The profile permission check timed out");
    expect(primary()?.textContent?.trim()).not.toBe("Finish setup");
    stall = false;
    buttonByLabel(document.body, "Refresh profile permissions").click();
    await vi.advanceTimersByTimeAsync(0);
    expect(document.body.textContent).toContain("4 of 4 decisions complete");
    expect(document.body.textContent).not.toContain("timed out");
    expect(fixture.grant).not.toHaveBeenCalled();
  });

  test("finishing still aborts stalled relevance reads and keeps setup open", async () => {
    const fixture = await permissionsWizard({ savedSetup: true, initiallyAuthorized: true });
    await waitFor(() => primary()?.textContent?.trim() === "Finish setup" && !primary()?.disabled);
    let readSignal: AbortSignal | undefined;
    vi.mocked(fixture.relevance.inspectRelevanceAuthorizations).mockImplementationOnce(({ signal }) => new Promise((_, reject) => {
      readSignal = signal;
      signal!.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
    }));
    vi.useFakeTimers();
    buttonByLabel(document.body, "Finish setup").click();
    await vi.advanceTimersByTimeAsync(8_000);
    expect(readSignal?.aborted).toBe(true);
    expect(document.querySelector(".onboarding")).not.toBeNull();
    expect(document.body.textContent).toContain("Setup permissions could not be verified");
    expect(fixture.grant).not.toHaveBeenCalled();
  });

  test("late profile inspection cannot publish authorization after the wizard is disposed", async () => {
    const response = deferred<Awaited<ReturnType<AgenticViewOperations["inspectModelOnlyRunAuthority"]>>>();
    const fixture = await permissionsWizard({ inspected: () => response.promise });
    await waitFor(() => fixture.inspect.mock.calls.length === 1);
    fixture.dispose();
    response.resolve(authority("inspect", "active"));
    await Promise.resolve();
    expect(fixture.changed).not.toHaveBeenCalled();
    expect(fixture.grant).not.toHaveBeenCalled();
    expect(document.querySelector(".onboarding")).toBeNull();
  });

  test("changed exact profile bindings require a new review before any grant", async () => {
    let inspections = 0;
    const fixture = await permissionsWizard({ inspected: async ({ selection }) => ({
      ...authority("inspect", "missing", selection.modelId, selection.executionProfile),
      bindingDigest: `sha256:${++inspections === 1 ? "1".repeat(64) : "4".repeat(64)}`,
    }) });
    await action("Allow conversation profile");
    await waitFor(() => document.body.textContent?.includes("exact profile permissions changed"));
    expect(fixture.grant).not.toHaveBeenCalled();
    expect(primary()?.textContent?.trim()).not.toBe("Finish setup");
  });

  test("an unavailable profile shows its owner-defined reason and cannot be authorized", async () => {
    const fixture = await permissionsWizard({ profileUnavailable: true });
    await waitFor(() => document.body.textContent?.includes("The selected Memory binding is unavailable."));
    expect(document.body.textContent).toContain("Review its bindings in Settings → Profiles");
    expect(fixture.inspect).not.toHaveBeenCalled();
    expect(fixture.grant).not.toHaveBeenCalled();
    expect(document.body.textContent).not.toContain("Allow conversation profile");
    expect(primary()?.textContent?.trim()).not.toBe("Finish setup");
  });

  test("reopened setup reviews saved permissions without reapplying defaults or granting access", async () => {
    const fixture = await permissionsWizard({ savedSetup: true });
    await waitFor(() => document.body.textContent?.includes("Allow conversation profile"));
    await waitFor(() => !buttonByLabel(document.body, "Allow conversation profile").disabled);
    expect(fixture.operations.applyOnboarding).not.toHaveBeenCalled();
    expect(fixture.grant).not.toHaveBeenCalled();
    expect(fixture.relevance.grantRelevanceAuthorization).not.toHaveBeenCalled();
    expect(primary()?.textContent?.trim()).not.toBe("Finish setup");
  });

  test.each(["configured", "repair_required", "indeterminate", "restart_required", "needs_setup", "unavailable"] as const)(
    "waits for a confirmed setup decision before opening for %s",
    async (state) => {
      const inspection = deferred<OnboardingSnapshot>();
      const configured: OnboardingSnapshot = {
        ...onboardingSnapshot(), state: "configured", readinessState: "ready",
        hasDefaultPreset: true, hasDefaultEmbeddingPreset: true,
      };
      const inspectOnboarding = vi.fn<OnboardingOperations["inspectOnboarding"]>()
        .mockReturnValueOnce(inspection.promise)
        .mockResolvedValue(configured);
      const host = document.createElement("div");
      document.body.append(host);
      activeDisposers.push(render(() => (
        <OnboardingWizard
          operations={onboardingOperations({ inspectOnboarding })}
          agenticHost={undefined}
          registryOperations={registryOperations()}
        />
      ), host));

      await waitFor(() => inspectOnboarding.mock.calls.length === 1);
      expect(document.querySelector(".onboarding")).toBeNull();

      if (state === "unavailable") {
        inspection.reject(new Error("Setup status is unavailable."));
        await waitFor(() => document.body.querySelector("[data-onboarding-status-unavailable]") !== null);
        expect(document.querySelector(".onboarding")).toBeNull();
        buttonByLabel(document.body, "Retry setup check").click();
        await waitFor(() => inspectOnboarding.mock.calls.length === 2);
        await waitFor(() => document.body.querySelector("[data-onboarding-status-unavailable]") === null);
        expect(document.querySelector(".onboarding")).toBeNull();
      } else {
        inspection.resolve(state === "needs_setup" ? onboardingSnapshot() : {
          ...configured,
          readinessState: state === "indeterminate" ? "indeterminate" :
            state === "configured" ? "ready" : "repair_required",
          restartRequired: state === "restart_required",
        });
        await inspection.promise;
        await waitFor(() => document.body.querySelector(".onboarding__activity") === null);
        expect(document.querySelector(".onboarding") !== null).toBe(state === "needs_setup");
      }
    },
  );

  test.each(["configured", "needs_setup"] as const)("an explicit setup request stays open after loading %s", async (state) => {
    const inspection = deferred<OnboardingSnapshot>();
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding: vi.fn(() => inspection.promise),
          })}
          agenticHost={undefined}
          registryOperations={registryOperations()}
          openRequest={1}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(
      () =>
        document.body.querySelector<HTMLElement>(".onboarding__activity")?.textContent ===
        "Loading onboarding state from Core…",
    );
    expect(
      document.body
        .querySelector<HTMLElement>(".onboarding__activity")
        ?.classList.contains("ui-loading-indicator--linear"),
    ).toBe(true);
    expect(
      document.body.querySelector<HTMLElement>(".onboarding__viewport")?.getAttribute(
        "aria-busy",
      ),
    ).toBe("true");

    inspection.resolve({ ...onboardingSnapshot(), state, readinessState: "ready" });
    await waitFor(() => document.body.textContent?.includes("Next: Inference"));
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    expect(
      document.body.querySelector<HTMLElement>(".onboarding__viewport")?.getAttribute(
        "aria-busy",
      ),
    ).toBe("false");
    expect(document.body.querySelector<HTMLDivElement>(".onboarding")?.hasAttribute("data-expanded") ?? false).toBe(true);
  });

  test("gates provider setup, then permits an explicit session-only local-source path", async () => {
    const operations = onboardingOperations({
      inspectOnboarding: vi.fn().mockResolvedValue(onboardingSnapshot()),
    });
    let resolveRegistryList: ((value: PluginRegistryList) => void) | undefined;
    const pendingRegistryList = new Promise<PluginRegistryList>((resolve) => {
      resolveRegistryList = resolve;
    });
    const registries = {
      ...registryOperations(),
      listPluginRegistries: vi.fn().mockReturnValue(pendingRegistryList),
      probePluginRegistry: vi.fn(),
    } satisfies PluginRegistryOperations;
    const emptyRegistryList: PluginRegistryList = {
        recommended: {
          kind: "official",
          displayName: "Official Branespace Registry",
          baseUrl: "https://registry.branespace.ai",
          allowInsecureHttp: false,
        },
        acquisitionAvailable: false,
        acquisitionUnavailableReason: "Browsing only.",
        sources: [],
      };
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={operations}
          agenticHost={undefined}
          registryOperations={registries}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => document.body.textContent?.includes("Choose a plugin registry"));
    await waitFor(() => registries.listPluginRegistries.mock.calls.length === 1);
    expect(document.body.textContent).not.toContain("Add or enable at least one checked");
    expect(document.body.textContent).not.toContain("Inference provider");
    expect(registries.probePluginRegistry).not.toHaveBeenCalled();

    buttonByLabel(document.body, "Continue with local plugin sources only").click();
    await waitFor(() => document.body.textContent?.includes("Inference provider"));
    expect(document.body.textContent).toContain("choose an initial default");
    expect(document.body.textContent).toContain("switch providers later");
    expect(document.body.textContent).toContain("does not contact a registry");
    expect(document.body.textContent).toContain("never acquires a plugin");
    expect(registries.probePluginRegistry).not.toHaveBeenCalled();

    resolveRegistryList?.(emptyRegistryList);
    await waitFor(() => document.body.textContent?.includes("https://registry.branespace.ai"));
    expect(document.body.textContent).toContain("Inference provider");
    expect(registries.probePluginRegistry).not.toHaveBeenCalled();
  });

  test("compiles OpenAI inference and Ollama embeddings as independent defaults", async () => {
    const reinspection = deferred<OnboardingSnapshot>();
    const inspectOnboarding = vi
      .fn<OnboardingOperations["inspectOnboarding"]>()
      .mockResolvedValueOnce(onboardingSnapshot())
      .mockReturnValueOnce(reinspection.promise);
    const applyResult: OnboardingApplyResult = {
      state: "configured",
      completedSteps: [
        "connection:ai.branespace.provider.openai.connection.account",
        "inference_preset:preset_00000000000000000000000000000001",
        "embedding_preset:embed_preset_00000000000000000000000000000001",
      ],
      inferencePresetId: "preset_00000000000000000000000000000001",
      embeddingPresetId:
        "embed_preset_00000000000000000000000000000001",
      restartRequired: false,
    };
    const application = deferred<OnboardingApplyResult>();
    const applyOnboarding = vi
      .fn<OnboardingOperations["applyOnboarding"]>()
      .mockReturnValue(application.promise);
    const operations = onboardingOperations({
      inspectOnboarding,
      applyOnboarding,
    });
    const onConfigured = vi.fn();
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={operations}
          agenticHost={undefined as AgenticHostOperations | undefined}
          registryOperations={registryOperations()}
          onConfigured={onConfigured}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => document.body.textContent?.includes("Embedding provider"));
    setLabeledInput(document.body, "Embedding model ID", "pplx-embed-context-v1-4B");
    advanceWizard(document.body);
    const finishButton = buttonByLabel(document.body, "Save and review permissions");
    finishButton.click();

    await waitFor(() => applyOnboarding.mock.calls.length === 1);
    expect(finishButton.textContent?.trim()).toBe("Save and review permissions");
    expect(finishButton.getAttribute("aria-busy")).toBe("true");
    expect(finishButton.disabled).toBe(true);
    expect(finishButton.querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(false);
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    expect(document.body.querySelector(".onboarding__viewport")?.getAttribute("aria-busy")).toBe("true");
    expect(buttonByLabel(document.body, "Close").disabled).toBe(true);
    finishButton.click();
    expect(applyOnboarding).toHaveBeenCalledOnce();
    expect(applyOnboarding).toHaveBeenCalledWith({
      inference: {
        providerKey: "openai",
        modelId: "gpt-5.6",
        settings: {},
        secretValues: {},
      },
      embedding: {
        providerKey: "ollama",
        modelId: "pplx-embed-context-v1-4B",
        settings: {},
        secretValues: {},
      },
      signal: expect.any(AbortSignal),
    });
    application.resolve(applyResult);
    await waitFor(() => inspectOnboarding.mock.calls.length === 2);
    expect(finishButton.getAttribute("aria-busy")).toBe("true");
    expect(finishButton.disabled).toBe(true);
    expect(finishButton.querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(false);
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    reinspection.resolve(onboardingSnapshot());
    await waitFor(() => document.querySelector("#onboarding-step-permissions")?.textContent === "Review permissions");
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    await waitFor(() => onConfigured.mock.calls.length === 1);
    expect(finishButton.isConnected).toBe(false);
    expect(primary()?.textContent?.trim()).not.toBe("Finish setup");
    expect(document.body.querySelector(".onboarding__viewport")?.getAttribute("aria-busy")).toBe("false");
    expect(onConfigured).toHaveBeenCalledOnce();
    expect(onConfigured).toHaveBeenCalledWith(applyResult);
  });

  test.each([
    ["runtime_composition_unavailable", "Core could not assemble the default Agent profile"],
    ["runtime_restart_required", "load its activated release"],
  ])("keeps %s visible after authoritative state becomes configured", async (failureCode, explanation) => {
    const configured: OnboardingSnapshot = {
      ...onboardingSnapshot(),
      state: "configured",
      hasDefaultPreset: true,
      hasDefaultEmbeddingPreset: true,
      readinessState: "ready",
    };
    const inspectOnboarding = vi
      .fn<OnboardingOperations["inspectOnboarding"]>()
      .mockResolvedValueOnce(onboardingSnapshot())
      .mockResolvedValueOnce(configured);
    const application = deferred<OnboardingApplyResult>();
    const applyOnboarding = vi
      .fn<OnboardingOperations["applyOnboarding"]>()
      .mockReturnValue(application.promise);
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding,
            applyOnboarding,
          })}
          agenticHost={undefined}
          registryOperations={registryOperations()}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => document.body.textContent?.includes("Embedding provider"));
    const onboardingDialog = document.body.querySelector<HTMLDivElement>(
      '[role="dialog"].onboarding',
    );
    if (onboardingDialog === null) throw new Error("Missing onboarding dialog.");
    setLabeledInput(document.body, "Embedding model ID", "pplx-embed-context-v1-4B");
    advanceWizard(document.body);
    const finishButton = buttonByLabel(document.body, "Save and review permissions");
    finishButton.click();
    await waitFor(() => applyOnboarding.mock.calls.length === 1);
    expect(finishButton.getAttribute("aria-busy")).toBe("true");
    expect(finishButton.querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(false);
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    application.reject(new OnboardingCommandRejectedError(failureCode, [
      "inference_preset:preset_00000000000000000000000000000001",
    ]));

    await waitFor(() => inspectOnboarding.mock.calls.length === 2);
    await waitFor(() =>
      document.body.textContent?.includes(
        explanation,
      ),
    );
    await Promise.resolve();
    await waitFor(() => finishButton.getAttribute("aria-busy") === "false");
    expect(finishButton.disabled).toBe(false);
    expect(finishButton.querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(true);
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    expect(document.body.querySelector(".onboarding__viewport")?.getAttribute("aria-busy")).toBe("false");
    expect(applyOnboarding).toHaveBeenCalledOnce();
    expect(onboardingDialog.isConnected).toBe(true);
    expect(onboardingDialog.isConnected).toBe(true);
    expect(document.body.textContent).not.toContain("inference_preset:preset_");
  });

  test("presents a discovered agentic engine as included in setup, not as an unresolved prerequisite", async () => {
    const snapshot = onboardingSnapshot();
    const foundations = snapshot.foundations.map((foundation) =>
      foundation.pluginId === "ai.branespace.core.agentic_engine"
        ? {
            ...foundation,
            installed: false,
            enabled: false,
            activated: false,
            runtimeLoaded: false,
          }
        : foundation,
    );
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding: vi.fn().mockResolvedValue({
              ...snapshot,
              foundations,
            }),
          })}
          agenticHost={undefined}
          registryOperations={registryOperations()}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => document.body.textContent?.includes("Embedding provider"));
    setLabeledInput(document.body, "Embedding model ID", "pplx-embed-context-v1-4B");
    advanceWizard(document.body);

    const status = Array.from(
      document.body.querySelectorAll<HTMLElement>(".onboarding__status"),
    ).find((candidate) => candidate.textContent?.includes("Agentic engine"));
    expect(status?.textContent).toBe("Agentic engine");
    const tooltip = document.getElementById(status!.getAttribute("aria-describedby")!);
    expect(tooltip?.textContent).toBe("Agentic engine: included in setup");
    expect(tooltip?.dataset.glass).toBe("true");
    await waitFor(() => document.activeElement?.id === "onboarding-title");
    status!.focus();
    await waitFor(() => tooltip?.getAttribute("aria-hidden") === "false");
    expect(status?.classList.contains("is-planned")).toBe(true);
    expect(status?.classList.contains("is-ready")).toBe(false);
    expect(document.body.textContent).not.toContain("Agentic engine: setup required");
    expect(buttonByLabel(document.body, "Save and review permissions").disabled).toBe(false);
  });

  test("keeps a genuinely missing agentic engine source visually distinct", async () => {
    const snapshot = onboardingSnapshot();
    const foundations = snapshot.foundations.map((foundation) =>
      foundation.pluginId === "ai.branespace.core.agentic_engine"
        ? {
            ...foundation,
            sourceDiscovered: false,
            installed: false,
            enabled: false,
            activated: false,
            runtimeLoaded: false,
          }
        : foundation,
    );
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding: vi.fn().mockResolvedValue({
              ...snapshot,
              foundations,
            }),
          })}
          agenticHost={undefined}
          registryOperations={registryOperations()}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => document.body.textContent?.includes("Embedding provider"));
    setLabeledInput(document.body, "Embedding model ID", "pplx-embed-context-v1-4B");
    advanceWizard(document.body, 2);

    await waitFor(() =>
      document.body.textContent?.includes(
        "Add the missing plugin source before continuing: ai.branespace.core.agentic_engine.",
      ),
    );

    const status = Array.from(
      document.body.querySelectorAll<HTMLElement>(".onboarding__status"),
    ).find((candidate) => candidate.textContent?.includes("Agentic engine"));
    expect(status?.textContent).toBe("Agentic engine");
    expect(document.getElementById(status!.getAttribute("aria-describedby")!)?.textContent)
      .toBe("Agentic engine: source missing");
    expect(status?.classList.contains("is-missing")).toBe(true);
    expect(status?.classList.contains("is-planned")).toBe(false);
  });

  test("restores both durable default model selections after a fresh mount", async () => {
    const configured: OnboardingSnapshot = {
      ...onboardingSnapshot(),
      state: "configured",
      hasDefaultPreset: true,
      hasDefaultEmbeddingPreset: true,
      readinessState: "ready",
      defaultInference: {
        presetId: "preset_00000000000000000000000000000001",
        providerKey: "openai",
        providerId: "ai.branespace.provider.openai.default",
        providerPluginId: "ai.branespace.provider.openai",
        modelId: "gpt-5.5",
      },
      defaultEmbedding: {
        presetId: "embed_preset_00000000000000000000000000000001",
        providerKey: "ollama",
        providerId: "ai.branespace.provider.ollama.embedding",
        providerPluginId: "ai.branespace.provider.ollama",
        modelId: "pplx-embed-context-v1-4B",
      },
    };
    const host = document.createElement("div");
    document.body.append(host);
    const [openRequest, setOpenRequest] = createSignal<number>();
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding: vi.fn().mockResolvedValue(configured),
          })}
          agenticHost={undefined}
          registryOperations={registryOperations()}
          openRequest={openRequest()}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => document.body.querySelector(".onboarding") === null);
    setOpenRequest(1);
    await waitFor(() => document.body.textContent?.includes("Embedding model ID"));
    expect(document.body.querySelector(".onboarding")).not.toBeNull();
    expect(document.body.textContent).toContain("branespace.ai setup - onboarding Wizard");

    expect(labeledValue(document.body, "Inference model ID")).toBe("gpt-5.5");
    expect(labeledValue(document.body, "Embedding model ID")).toBe(
      "pplx-embed-context-v1-4B",
    );
  });

  test("explicit setup still explains immutable plugin drift that requires repair", async () => {
    const configured: OnboardingSnapshot = {
      ...onboardingSnapshot(),
      state: "configured",
      hasDefaultPreset: true,
      hasDefaultEmbeddingPreset: true,
      readinessState: "repair_required",
      readinessBlockers: [
        {
          pluginId: "ai.branespace.core.agentic_engine",
          phase: "activation",
          code: "activation_runtime_artifact_drift",
        },
      ],
      restartRequired: false,
    };
    const host = document.createElement("div");
    document.body.append(host);
    const repair = vi.fn();
    const inspect = vi.fn().mockResolvedValueOnce(configured).mockResolvedValue({
      ...configured, readinessState: "ready", readinessBlockers: [],
    });
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding: inspect,
          })}
          agenticHost={undefined}
          registryOperations={registryOperations()}
          openRequest={1}
          onOpenPluginRepair={repair}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => document.body.textContent?.includes("new plugin release"));
    expect(document.body.querySelector(".onboarding")).not.toBeNull();
    expect(document.body.textContent).toContain("restarting or reauthorizing cannot repair");
    buttonByLabel(document.body, "Review Agentic engine").click();
    expect(repair).toHaveBeenCalledWith("ai.branespace.core.agentic_engine");
    expect(document.body.querySelector(".onboarding")).not.toBeNull();
    buttonByLabel(document.body, "Check setup again").click();
    await waitFor(() => !document.body.textContent?.includes("Setup needs attention"));
    expect(inspect).toHaveBeenCalledTimes(2);
    expect(document.body.querySelector(".onboarding")).not.toBeNull();
  });

  test("reopening reads current defaults and ignores an older inspection response", async () => {
    const pending = deferred<OnboardingSnapshot>();
    const current: OnboardingSnapshot = {
      ...onboardingSnapshot(), state: "configured", readinessState: "ready",
      defaultInference: { presetId: "preset", providerKey: "openai",
        providerId: "ai.branespace.provider.openai.default",
        providerPluginId: "ai.branespace.provider.openai", modelId: "account-selected-model" },
    };
    const inspect = vi.fn().mockReturnValueOnce(pending.promise).mockResolvedValue(current);
    const [open, setOpen] = createSignal<number>();
    const host = document.createElement("div"); document.body.append(host);
    activeDisposers.push(render(() => <OnboardingWizard
      operations={onboardingOperations({ inspectOnboarding: inspect })}
      agenticHost={undefined} registryOperations={registryOperations()} openRequest={open()} />, host));
    await waitFor(() => inspect.mock.calls.length === 1);
    setOpen(1);
    await waitFor(() => inspect.mock.calls.length === 2 && document.body.textContent?.includes("Inference model ID"));
    expect(labeledValue(document.body, "Inference model ID")).toBe("account-selected-model");
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    pending.resolve(onboardingSnapshot());
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(labeledValue(document.body, "Inference model ID")).toBe("account-selected-model");
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    expect(document.body.querySelector(".onboarding")).not.toBeNull();
  });
});
