import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import {
  describe,
  expect,
  test,
  vi,
} from "vitest";

import {
  permissionReviewAction,
  useOnboardingWizardTestSetup,
  activeDisposers,
  agenticHost,
  appliedOnboardingSnapshot,
  buttonByLabel,
  deferred,
  onboardingOperations,
  onboardingSnapshot,
  registryOperations,
  waitFor,
} from "./onboarding.test.fixture";
import { OnboardingWizard } from "./OnboardingWizard";
import { authority, defaultCatalog, defaultSequentialCatalog } from "../../../modules/agentic/interactionFixtures/profiles.test.fixture";
import type { RelevanceAuthorizationDisclosureClass, RelevanceAuthorizationOperations } from "../../../contracts/relevance/relevanceAuthorizations";
import type { AgenticViewOperations } from "../../../contracts/agents/agentic";

describe("OnboardingWizard permission review", () => {
  useOnboardingWizardTestSetup();

  async function action(label: string) {
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === label && !permissionReviewAction()!.disabled);
    permissionReviewAction()!.click();
  }
  function openDecision(label: string) {
    const control = Array.from(document.querySelectorAll<HTMLButtonElement>(".permission-review__row"))
      .find(button => button.querySelector("strong")?.textContent === label);
    expect(control).toBeDefined();
    control!.click();
  }

  async function permissionsWizard(options: {
    grantFails?: boolean;
    disclosureClass?: RelevanceAuthorizationDisclosureClass;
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
      authorityScopeDigest: scope, disclosureClass: options.disclosureClass ?? "query_content" as const, destinationId: "example.local", dataEgressClass: "local_process" }] });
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
    const inspectOnboarding = vi.fn().mockResolvedValue(appliedOnboardingSnapshot());
    if (!options.savedSetup) inspectOnboarding.mockResolvedValueOnce(onboardingSnapshot());
    const operations = onboardingOperations({
      inspectOnboarding,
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

  test.each([
    ["Ollama · qwen3:0.6b · This device", {
      modelProviderId: "ai.branespace.provider.ollama.local", modelProviderPluginId: "ai.branespace.provider.ollama",
      modelId: "qwen3:0.6b", providerClass: "local_runtime", dataEgressClass: "local_process",
      connectionTypeId: "ai.branespace.provider.ollama.connection.runtime",
    }],
    ["OpenAI · gpt-5.6 · External provider", {}],
  ] as const)("explains summary calls without assuming billing for %s", async (label, provider) => {
    await permissionsWizard({ inspected: async ({ selection }) => {
      const current = authority("inspect", "missing", selection.modelId, selection.executionProfile);
      return { ...current, ...provider, requiredGrants: [...current.requiredGrants,
        { kind: "context_compaction", state: "missing", authorityScopeSchemaId: "context.compact.authority_scope.v1", authorityScopeDigest: "sha256:" + "c".repeat(64) },
        { kind: "compaction_summary", state: "missing", authorityScopeSchemaId: "model.infer.authority_scope.v1", authorityScopeDigest: "sha256:" + "d".repeat(64) },
      ] };
    } });
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Allow conversation profile");
    const recipient = document.querySelector(".permission-review__body:not([hidden]) p")!;
    expect(recipient.querySelector("strong")?.textContent).toBe(label);
    expect(recipient.textContent).toContain("Summaries use separate calls to this model.");
    if (label.includes("This device")) expect(recipient.textContent).not.toMatch(/charg|cost|bill/i);
    else expect(recipient.textContent).toContain("Providers with usage-based pricing may charge");
  });

  test("guides four separate decisions, handles the model prerequisite, and verifies again at Finish", async () => {
    const fixture = await permissionsWizard();
    await waitFor(() => document.body.textContent?.includes("0 of 4 decisions complete") && !permissionReviewAction()?.disabled);
    expect(document.querySelectorAll('.permission-review__row[aria-expanded="true"]')).toHaveLength(1);
    expect(document.querySelector(".permission-review [role=tablist], .permission-review table")).toBeNull();
    expect(document.querySelector(".permission-review")?.textContent).not.toContain("Summaries use separate calls");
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
    expect(permissionReviewAction()?.textContent?.trim()).not.toBe("Finish setup");
    buttonByLabel(document.body, "Refresh profile permissions").click();
    await waitFor(() => document.body.textContent?.includes("1 of 4 decisions complete"));
    expect(fixture.grant).toHaveBeenCalledTimes(1);
    expect(fixture.relevance.grantRelevanceAuthorization).not.toHaveBeenCalled();
  });

  test("Finish later preserves only granted decisions and reopening reads them from Core", async () => {
    const fixture = await permissionsWizard({ savedSetup: true });
    await action("Allow conversation profile");
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Allow related-item search");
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
    await waitFor(() => document.body.textContent?.includes("1 of 4 decisions complete") && !permissionReviewAction()?.disabled);
    expect(fixture.relevance.inspectRelevanceAuthorizations).toHaveBeenCalledTimes(reads + 1);
    expect(permissionReviewAction()?.textContent).toBe("Allow related-item search");
    expect(fixture.grant).toHaveBeenCalledOnce();
    expect(fixture.relevance.grantRelevanceAuthorization).not.toHaveBeenCalled();
    expect(fixture.operations.applyOnboarding).not.toHaveBeenCalled();
  });

  test("a lost relevance grant response requires an explicit read and never repeats the grant", async () => {
    const fixture = await permissionsWizard({ savedSetup: true });
    const grant = vi.mocked(fixture.relevance.grantRelevanceAuthorization);
    const save = grant.getMockImplementation()!;
    grant.mockImplementationOnce(async options => { await save(options); throw new Error("response lost"); });
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Allow conversation profile" && !permissionReviewAction()?.disabled);
    openDecision("Find related items while chatting");
    expect(document.body.textContent).toContain("Related-item search · This device");
    expect(document.body.textContent).toContain("Sends selected conversation content to example.local to rank records from Example Records.");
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
    await waitFor(() => document.body.textContent?.includes("Index ai.example.art") && !permissionReviewAction()?.disabled);
    expect(document.body.textContent).toContain("0 of 4 decisions complete");
    expect(document.body.textContent).not.toContain("Find related items while chatting");
    openDecision("Index Example Records");
    await action("Review embedding access");
    expect(permissionReviewAction()?.textContent).toBe("Allow example.remote to process text and images");
    const body = document.querySelector('.permission-review__body:not([hidden])')!;
    expect(body.textContent).toContain("image-model");
    expect(body.textContent).toContain("External provider");
    expect(body.textContent).toContain("text and generated images");
    buttonByLabel(body, "View exact permission").click();
    await waitFor(() => body.querySelector("table")?.textContent?.includes(sources.join(", ")));
    expect(fixture.relevance.grantRelevanceEmbeddingAuthorization).not.toHaveBeenCalled();
  });

  test("late results for the previous conversation cannot advance the new review", async () => {
    const fixture = await permissionsWizard({ savedSetup: true, disclosureClass: "query_vector" });
    const result = deferred<Awaited<ReturnType<RelevanceAuthorizationOperations["grantRelevanceAuthorization"]>>>();
    vi.mocked(fixture.relevance.grantRelevanceAuthorization).mockReturnValueOnce(result.promise);
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Allow conversation profile" && !permissionReviewAction()?.disabled);
    openDecision("Find related items while chatting");
    expect(document.body.textContent).toContain("Sends a derived query vector to example.local to rank records from Example Records.");
    await action("Allow related-item search");
    permissionReviewAction()!.click();
    const [{ signal }] = vi.mocked(fixture.relevance.grantRelevanceAuthorization).mock.calls[0]!;
    fixture.setFocus({ sessionId: "33333333-3333-4333-8333-333333333333" });
    expect(signal?.aborted).toBe(true);
    result.resolve({ routes: [{ sourcePluginId: "ai.example.records", state: "authorized" }] });
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Allow conversation profile" && !permissionReviewAction()?.disabled);
    expect(document.body.textContent).toContain("0 of 4 decisions complete");
    expect(fixture.relevance.grantRelevanceAuthorization).toHaveBeenCalledOnce();
    expect(fixture.changed).not.toHaveBeenCalled();
  });

  test("an empty indexing inspection keeps Finish unavailable and can be recovered by a read", async () => {
    const fixture = await permissionsWizard({ savedSetup: true, initiallyAuthorized: true });
    vi.mocked(fixture.relevance.inspectRelevanceMaintenanceAuthorizations).mockResolvedValueOnce({ routes: [] });
    await action("Finish setup");
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Refresh permissions");
    expect(document.body.textContent).toContain("no conversation or indexing routes available to verify");
    await action("Refresh permissions");
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Finish setup");
    expect(fixture.relevance.grantRelevanceMaintenanceAuthorization).not.toHaveBeenCalled();
  });

  test("unavailable indexing offers a way back to Ollama setup without granting access", async () => {
    const fixture = await permissionsWizard({ savedSetup: true, initiallyAuthorized: true });
    vi.mocked(fixture.relevance.inspectRelevanceMaintenanceAuthorizations).mockResolvedValueOnce({
      routes: [{ sourcePluginId: "ai.example.records", state: "unavailable" }],
    });
    await action("Finish setup");
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Refresh permissions");
    expect(document.querySelector(".permission-review")?.textContent).toContain("If Ollama is unavailable");
    expect(document.querySelector(".permission-review")?.textContent).toContain("Finish later");
    await action("Refresh permissions");
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Finish setup");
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
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Finish setup" && !permissionReviewAction()?.disabled);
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
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Finish setup" && !permissionReviewAction()?.disabled);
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
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Finish setup" && !permissionReviewAction()?.disabled);
    stall = true; vi.useFakeTimers();
    buttonByLabel(document.body, "Finish setup").click();
    await vi.advanceTimersByTimeAsync(8_000);
    expect(rejectedSignal?.aborted).toBe(true);
    expect(document.body.textContent).toContain("The profile permission check timed out");
    expect(permissionReviewAction()?.textContent?.trim()).not.toBe("Finish setup");
    stall = false;
    buttonByLabel(document.body, "Refresh profile permissions").click();
    await vi.advanceTimersByTimeAsync(0);
    expect(document.body.textContent).toContain("4 of 4 decisions complete");
    expect(document.body.textContent).not.toContain("timed out");
    expect(fixture.grant).not.toHaveBeenCalled();
  });

  test("finishing still aborts stalled relevance reads and keeps setup open", async () => {
    const fixture = await permissionsWizard({ savedSetup: true, initiallyAuthorized: true });
    await waitFor(() => permissionReviewAction()?.textContent?.trim() === "Finish setup" && !permissionReviewAction()?.disabled);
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
    expect(permissionReviewAction()?.textContent?.trim()).not.toBe("Finish setup");
  });

  test("an unavailable profile shows its owner-defined reason and cannot be authorized", async () => {
    const fixture = await permissionsWizard({ profileUnavailable: true });
    await waitFor(() => document.body.textContent?.includes("The selected Memory binding is unavailable."));
    expect(document.body.textContent).toContain("Review its bindings in Settings → Profiles");
    expect(fixture.inspect).not.toHaveBeenCalled();
    expect(fixture.grant).not.toHaveBeenCalled();
    expect(document.body.textContent).not.toContain("Allow conversation profile");
    expect(permissionReviewAction()?.textContent?.trim()).not.toBe("Finish setup");
  });

  test("reopened setup reviews saved permissions without reapplying defaults or granting access", async () => {
    const fixture = await permissionsWizard({ savedSetup: true });
    await waitFor(() => document.body.textContent?.includes("Allow conversation profile"));
    await waitFor(() => !buttonByLabel(document.body, "Allow conversation profile").disabled);
    expect(fixture.operations.applyOnboarding).not.toHaveBeenCalled();
    expect(fixture.grant).not.toHaveBeenCalled();
    expect(fixture.relevance.grantRelevanceAuthorization).not.toHaveBeenCalled();
    expect(permissionReviewAction()?.textContent?.trim()).not.toBe("Finish setup");
  });
});
