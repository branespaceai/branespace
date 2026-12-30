import {
  batch,
  createEffect,
  createMemo,
  createSignal,
  on,
  Show,
  onCleanup,
  onMount,
  untrack,
} from "solid-js";

import { Button } from "@brane-uikit";
import type {
  AgenticHostOperations,
} from "../../../contracts/agents/agentic";
import type {
  ChatOnlyApplyResult,
  OnboardingApplyResult,
  OnboardingRoleInput,
  OnboardingOperations,
  OnboardingSnapshot,
} from "../../../contracts/onboarding/onboarding";
import type { PluginRegistryOperations } from "../../../contracts/plugins/pluginRegistry";
import type { ManagedContextOperations } from "../../../contracts/onboarding/managedContexts";
import type { RelevanceAuthorizationFocus, RelevanceAuthorizationOperations } from "../../../contracts/relevance/relevanceAuthorizations";
import type { RegistryContinueAction } from "../../system/plugins/registries/registryManagerController";
import { OnboardingCommandRejectedError } from "../../../bridge/onboarding/onboardingClient";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import { OnboardingStatusNotice } from "./OnboardingStatus";
import {
  OnboardingWizardView,
  type DiscoveryRole,
  type OnboardingActivity,
  type OnboardingStepIndex,
  type OnboardingWizardViewModel,
} from "./OnboardingWizardView";

import { createProviderSelection, ollamaSetupHint, type ProviderSelection } from "../providers/providerSelection";
import { applyProviderSetup, ProviderPreparationNeedsRestart } from "../providers/applyProviderSetup";
import { createOnboardingProfileAuthorization, discoveryRoleForStep, modelDiscoveryActivity, message, messageWithoutSecrets, type PendingDefaults, savedDefaultsMatch } from "./onboardingHelpers";
import { createOnboardingPermissionReview } from "./onboardingPermissionReview";

interface OnboardingWizardProps {
  managedContexts?: ManagedContextOperations;
  operations: OnboardingOperations | undefined;
  agenticHost: AgenticHostOperations | undefined;
  registryOperations: PluginRegistryOperations | undefined;
  relevanceAuthorizations?: RelevanceAuthorizationOperations;
  relevanceFocus?: RelevanceAuthorizationFocus;
  moduleName?: (pluginId: string) => string | undefined;
  onAuthorizationChanged?: (scope: "chat" | "standard") => void;
  openRequest?: number;
  onConfigured?: (result: OnboardingApplyResult | ChatOnlyApplyResult) => void;
  onOpenPluginRepair?: (pluginId: string) => void;
}

const LOADING_ONBOARDING_MESSAGE = "Core onboarding state is still loading.";

export function OnboardingWizard(props: OnboardingWizardProps) {
  const inspectionOperations = createMemo(() => props.operations);
  const [snapshot, setSnapshot] = createSignal<OnboardingSnapshot>();
  const [inspecting, setInspecting] = createSignal(false);
  const [snapshotFresh, setSnapshotFresh] = createSignal(false);
  const freshSnapshotReady = () => !inspecting() && snapshotFresh() && snapshot() !== undefined;
  const inference = createProviderSelection(snapshot, "inference");
  const embedding = createProviderSelection(snapshot, "embedding", inference);
  createEffect(() => {
    for (const key of inference.selectedKeys()) {
      if (!embedding.selected(key)) continue;
      const orphanSecrets = embedding.secretValues(key);
      if (Object.keys(orphanSecrets).length > 0 && !Object.keys(inference.secretValues(key)).length) {
        inference.patch(key, {
          secrets: { ...orphanSecrets },
          ...(!inference.draft(key).settingsEdited && embedding.draft(key).settingsEdited
            ? { settings: { ...embedding.settings(key) }, settingsEdited: true }
            : {}),
        });
        embedding.clearSecret(key);
      }
    }
  });
  const [setupChoice, setSetupChoice] = createSignal<"standard" | "chat">();
  const [pendingCheck, setPendingCheck] = createSignal<"chat" | PendingDefaults>();
  const savedChat = () => snapshot()?.chatOnlyState === "profile_configured";
  const chatOnly = createMemo(() => savedChat()
    ? !(setupChoice() === "standard" && snapshot()?.windowsSetupChoice)
    : setupChoice() === "chat" && snapshot()?.chatOnlyState === "available");
  createEffect(on(chatOnly, inference.refreshLocalSuggestions));
  const needsChatChoice = () => snapshot()?.chatOnlyState === "available" && !snapshot()?.windowsSetupChoice && !chatOnly();
  function chooseStandard() {
    if (!snapshot()?.windowsSetupChoice || busy()) return;
    setSetupChoice("standard"); setActiveStep(0); setExpanded(true);
    setError(undefined); setProgress(undefined);
  }
  function chooseChatOnly() {
    if (busy() || !(savedChat() || snapshot()?.chatOnlyState === "available")) return;
    if (inference.defaultKey()) inference.chooseOne(inference.defaultKey());
    embedding.clearSecrets();
    setSetupChoice("chat");
    if (savedChat()) setActiveStep(4);
    setError(undefined); setProgress(undefined);
  }
  const [wizardBusy, setBusy] = createSignal(false);
  const [shellSaving, setShellSaving] = createSignal(false);
  const busy = () => wizardBusy() || shellSaving();
  const [registryReady, setRegistryReady] = createSignal(false);
  const [localSourcesOnly, setLocalSourcesOnly] = createSignal(false);
  const [expanded, setExpanded] = createSignal(false);
  const [closeRequested, setCloseRequested] = createSignal(false);
  const [activeStep, setActiveStep] = createSignal<OnboardingStepIndex>(0);
  const [registryAction, setRegistryAction] = createSignal<RegistryContinueAction>();
  const [error, setError] = createSignal<string>();
  const [repairPluginIds, setRepairPluginIds] = createSignal<readonly string[]>([]);
  const [progress, setProgress] = createSignal<string>();
  const [activity, setActivity] = createSignal<OnboardingActivity>();
  const reviewingPermissions = () => expanded() && activeStep() === 4;
  const profileHost = createMemo(() => props.agenticHost);
  const relevanceOperations = createMemo(() => props.relevanceAuthorizations);
  const profileAuthorization = createOnboardingProfileAuthorization({
    active: () => reviewingPermissions() || (savedChat() && chatOnly()),
    chatDefault: () => chatOnly() ? savedChat() ? snapshot()?.defaultInference ?? null : null : undefined,
    host: profileHost,
    changed: () => props.onAuthorizationChanged?.(chatOnly() ? "chat" : "standard"),
  });
  const permissionReview = createOnboardingPermissionReview({
    active: reviewingPermissions, profileOnly: chatOnly, profile: profileAuthorization, focus: () => props.relevanceFocus,
    operations: relevanceOperations, changed: () => props.onAuthorizationChanged?.(chatOnly() ? "chat" : "standard"),
  });
  let controller: AbortController | undefined;
  let inspectionController: AbortController | undefined;
  let discoveryController: AbortController | undefined;
  const automaticDiscoveryKeys: Record<string, string | undefined> = {};

  const registryStepReady = createMemo(
    () => registryReady() || localSourcesOnly(),
  );
  const missingSource = createMemo(() => {
    const candidates = [
      ...(chatOnly() ? [] : snapshot()?.foundations ?? []),
      ...inference.providers(),
      ...(chatOnly() ? [] : embedding.providers()),
    ];
    return candidates.filter(
      (plugin, index) =>
        !plugin.sourceDiscovered &&
        candidates.findIndex((candidate) => candidate.pluginId === plugin.pluginId) ===
          index,
    );
  });

  function clearAutomaticDiscoveryKeys(): void {
    for (const key of Object.keys(automaticDiscoveryKeys)) {
      delete automaticDiscoveryKeys[key];
    }
  }

  function resetVisitState(): void {
    setSnapshotFresh(false);
    controller?.abort();
    inspectionController?.abort();
    discoveryController?.abort();
    clearAutomaticDiscoveryKeys();
    inference.reset();
    embedding.reset();
    setSnapshot(undefined);
    setInspecting(false);
    setRepairPluginIds([]);
    setPendingCheck(undefined);
  }

  onMount(() => { if (props.openRequest === undefined) void refresh(); });
  createEffect(() => {
    if (pendingCheck() && inspecting() && !inspectionOperations()) {
      inspectionController?.abort();
      setError("The connection was interrupted. Check the saved setup after reconnecting.");
    }
  });
  onCleanup(() => {
    controller?.abort();
    inspectionController?.abort();
    discoveryController?.abort();
    clearSecretDrafts();
  });

  createEffect(() => {
    if (props.openRequest !== undefined) {
      untrack(resetVisitState);
      setSetupChoice(undefined);
      setCloseRequested(false);
      setActiveStep(0);
      setError(undefined);
      setProgress(undefined);
      setExpanded(true);
      untrack(() => void refresh({ preserveExpanded: true }));
    }
  });

  createEffect(() => {
    const role = discoveryRoleForStep(activeStep());
    if (
      role === undefined ||
      !expanded() ||
      !registryStepReady() ||
      !freshSnapshotReady() ||
      busy() ||
      props.agenticHost === undefined
    ) {
      return;
    }
    const selection = role === "inference" ? inference : embedding;
    const provider = selection.providers().find((item) =>
      selection.mayAutoDiscover(item.providerKey) &&
      !(role === "inference" && item.kind === "local" && inference.requiresConnection(item.providerKey)) &&
      selection.draft(item.providerKey).expanded && item.defaultConnectionAvailable && item.runtimeLoaded &&
      !automaticDiscoveryKeys[`${role}:${item.providerKey}`]);
    const providerId =
      role === "inference"
        ? provider?.modelProviderId
        : provider?.embeddingProviderId;
    if (
      !provider?.defaultConnectionAvailable ||
      !provider.runtimeLoaded ||
      providerId === null ||
      providerId === undefined
    ) {
      return;
    }
    const key = [
      role,
      provider.providerKey,
      providerId,
      provider.defaultConnectionAvailable,
    ].join(":");
    const discoveryKey = `${role}:${provider.providerKey}`;
    if (automaticDiscoveryKeys[discoveryKey] === key) return;
    automaticDiscoveryKeys[discoveryKey] = key;
    void discoverAvailableModels([role], provider.providerKey);
  });

  async function refresh(
    options: {
      preserveExpanded?: boolean;
      preserveSelections?: boolean;
    } = {},
  ): Promise<OnboardingSnapshot | undefined> {
    const operations = inspectionOperations();
    if (operations === undefined) return;
    inspectionController?.abort();
    const current = new AbortController();
    inspectionController = current;
    setInspecting(true);
    if (!options.preserveSelections) setSnapshotFresh(false);
    setError(undefined);
    const inspectionActivity: OnboardingActivity | undefined =
      (snapshot() === undefined && activity() === undefined) || activity()?.kind === "inspecting_onboarding"
        ? {
            kind: "inspecting_onboarding",
            label: "Loading onboarding state from Core…",
          }
        : undefined;
    if (inspectionActivity !== undefined) setActivity(inspectionActivity);
    try {
      const next = await operations.inspectOnboarding({ signal: current.signal });
      if (current.signal.aborted || inspectionController !== current) return undefined;
      if (pendingCheck() && operations !== inspectionOperations()) {
        setError("The connection changed. Check the saved setup again.");
        return;
      }
      batch(() => {
        if (
          !options.preserveExpanded &&
          !(snapshot() === undefined && props.openRequest !== undefined)
        ) {
          // Runtime repair and available upgrades do not erase saved setup.
          // Offer the account-specific alternative after a partial standard setup, too.
          setExpanded(next.chatOnlyState !== "profile_configured" && (next.state === "needs_setup" ||
            (next.chatOnlyState === "available" && next.readinessState !== "ready")));
        }
        if (next.chatOnlyState === "profile_configured" && !(setupChoice() === "standard" && next.windowsSetupChoice)) {
          setSetupChoice(undefined);
          if (!options.preserveSelections) setActiveStep(4);
        } else if ((savedChat() && next.chatOnlyState !== "profile_configured") ||
          (next.chatOnlyState === "unavailable" && setupChoice() === "chat")) {
          setActiveStep(0);
          setSetupChoice(undefined);
        }
        if (!options.preserveSelections) {
          clearAutomaticDiscoveryKeys();
          hydrateSelections(next);
          if (pendingCheck() === "chat") {
            setPendingCheck(undefined);
            if (next.chatOnlyState !== "profile_configured") { setSetupChoice(undefined); setActiveStep(0); }
          }
        } else {
          inference.reconcileSnapshot(next);
          embedding.reconcileSnapshot(next);
          for (const key of Object.keys(automaticDiscoveryKeys)) {
            const [role, providerKey] = key.split(":", 2);
            const stillSelected =
              role === "inference"
                ? inference.selected(providerKey ?? "")
                : embedding.selected(providerKey ?? "");
            if (!stillSelected) delete automaticDiscoveryKeys[key];
          }
        }
        if (error() === LOADING_ONBOARDING_MESSAGE) setError(undefined);
        setSnapshot(next);
        setSnapshotFresh(true);
        setInspecting(false);
        setRepairPluginIds([]);
      });
      return next;
    } catch (caught) {
      if (current.signal.aborted || inspectionController !== current) return undefined;
      batch(() => {
        setSnapshotFresh(false);
        setInspecting(false);
        if (!options.preserveSelections) {
          clearAutomaticDiscoveryKeys();
          inference.reset();
          embedding.reset();
          setSnapshot(undefined);
        }
        setError(pendingCheck() ? "Could not read the saved setup. Check again after reconnecting." : message(caught));
      });
      return undefined;
    } finally {
      if (inspectionController === current) {
        setInspecting(false);
        if (activity() === inspectionActivity) setActivity(undefined);
      }
    }
  }

  function hydrateSelections(next: OnboardingSnapshot): void {
    inference.hydrate(next);
    embedding.hydrate(next);
  }

  async function discoverAvailableModels(roles: readonly DiscoveryRole[], selectedKey: string) {
    const host = props.agenticHost;
    if (
      host === undefined ||
      busy() ||
      !freshSnapshotReady() ||
      !roles.every((role) => (role === "inference" ? inference : embedding).selected(selectedKey))
    ) {
      return;
    }
    discoveryController?.abort();
    discoveryController = new AbortController();
    const { signal } = discoveryController;
    setBusy(true);
    setError(undefined);
    setProgress(undefined);
    const discoveryActivity = modelDiscoveryActivity(
      roles,
      inference.provider(selectedKey),
      embedding.provider(selectedKey),
    );
    setActivity(discoveryActivity);
    const failures: string[] = [];
    try {
      const view = host.bindAgenticView({
        moduleId: "ai.branespace.shell.onboarding",
        viewId: "provider-model-selection",
      });
      if (roles.includes("inference")) {
        const provider = inference.provider(selectedKey);
        if (provider?.modelProviderId !== null && provider !== undefined) {
          try {
            await loadInferenceModels(view, provider, signal);
          } catch (caught) {
            if (signal.aborted) return;
            // Chat and Full setup share the catalog. A failed refresh invalidates both.
            if (provider.kind === "local") inference.clearDiscovery(selectedKey);
            failures.push(message(caught));
          }
        }
      }
      if (roles.includes("embedding")) {
        const provider = embedding.provider(selectedKey);
        if (provider?.embeddingProviderId !== null && provider !== undefined) {
          try {
            const catalog = await view.listEmbeddingModelOptions(
              provider.embeddingProviderId,
              { signal: discoveryController.signal },
            );
            if (catalog.state !== "ready") {
              throw new Error(
                provider.kind === "local"
                  ? `${provider.label} embedding model discovery is unavailable. Start the service at the configured address, then choose Fetch models and select a model that supports embeddings.`
                  : catalog.reason ?? "Embedding model discovery is unavailable.",
              );
            }
            if (embedding.selected(provider.providerKey)) {
              embedding.applyOptions(provider.providerKey, catalog.options);
            }
            if (provider.kind === "local" && catalog.options.length === 0) {
              throw new Error(
                `${provider.label} reported no installed models with embedding capability. Install an embedding model, then fetch models again.`,
              );
            }
          } catch (caught) {
            failures.push(message(caught));
          }
        }
      }
    } finally {
      if (failures.length > 0) setError(failures.join(" "));
      if (activity() === discoveryActivity) setActivity(undefined);
      setBusy(false);
    }
  }

  async function loadInferenceModels(
    view: ReturnType<AgenticHostOperations["bindAgenticView"]>,
    provider: OnboardingSnapshot["providers"][number],
    signal: AbortSignal,
  ): Promise<void> {
    if (provider.modelProviderId === null) return;
    const setupHint = provider.providerKey === "ollama" && provider.supportState === "supported" &&
      !chatOnly() && props.operations?.runtimeSetup ? ollamaSetupHint : undefined;
    const emptyLocalCatalog = `${provider.label} reported no installed models with inference capability. ${setupHint ?? "Install a model and choose Fetch models again."}`;
    let accountFailure: string | undefined;
    try {
      // Local runtimes can also expose an authenticated catalog. Credentials
      // remain in Core's scoped catalog operation, never in model options.
      const catalog = await view.listProviderAccountModels(
        provider.modelProviderId,
        { signal },
      );
      signal.throwIfAborted();
      if (catalog.state === "ready") {
        if (inference.selected(provider.providerKey)) {
          inference.applyOptions(provider.providerKey,
            catalog.models.map((option) => ({
              modelId: option.modelId,
              availability: option.classification,
            })),
            chatOnly(),
          );
          if (catalog.models.length === 0) {
            if (provider.kind === "local") setError(emptyLocalCatalog);
            else setProgress(`${provider.label} returned no models for this account. Check model access with your provider, or choose “Enter model ID manually” if you know the ID.`);
          }
        }
        return;
      }
      accountFailure = catalog.reason ?? "Provider account model discovery is unavailable.";
    } catch (caught) {
      if (signal.aborted) throw caught;
      accountFailure = message(caught);
    }
    const fallback = await view.listModelOptions(provider.modelProviderId, { signal });
    signal.throwIfAborted();
    if (provider.kind === "cloud") {
      const retry = `Check your connection settings and credentials for ${provider.label}, or try fetching models again later.`;
      if (fallback.state !== "ready") throw new Error(`${accountFailure} ${retry}`);
      if (inference.selected(provider.providerKey)) {
        inference.applyOptions(provider.providerKey,
          fallback.options.map((option) => ({
            modelId: option.modelId,
            availability:
              option.availability === "available"
                ? "adapter_supported_unconfirmed"
                : option.availability,
          })),
        );
        const guidance = fallback.options.length || inference.suggestions(provider).length
          ? "Account access to the suggested models is unconfirmed."
          : "If you know your model ID, choose “Enter model ID manually”.";
        setProgress(`Branespace couldn't fetch your account's model list. ${retry} ${guidance}`);
      }
      return;
    }
    if (fallback.state !== "ready") {
      throw new Error(
        `${provider.label} model discovery is unavailable. ${setupHint ?? "Ensure its local service is running."}`,
      );
    }
    if (inference.selected(provider.providerKey)) {
      inference.applyOptions(provider.providerKey, fallback.options, chatOnly());
    }
    if (fallback.options.length === 0) throw new Error(emptyLocalCatalog);
  }

  async function configureAndDiscover(role: DiscoveryRole, selectedKey: string): Promise<void> {
    if (!freshSnapshotReady()) return;
    const selection = role === "inference" ? inference : embedding;
    const provider = selection.provider(selectedKey);
    const operations = props.operations;
    if (provider === undefined || operations === undefined || busy()) return;
    selection.keepProvider(selectedKey);
    const artifactDrift = snapshot()?.readinessBlockers.some((blocker) =>
      blocker.pluginId === provider.pluginId && blocker.code === "activation_runtime_artifact_drift");
    if (artifactDrift) {
      setProgress(undefined);
      setRepairPluginIds([provider.pluginId]);
      setError(`${provider.label} plugin needs repair before models can be fetched. Install and activate a new version of the plugin, or restore its original files. Your API key has not been submitted.`);
      return;
    }
    const draft = connectionDraft(role, provider);
    const owner = connectionOwner(role, provider.providerKey);
    const connectionIssue = owner.validate(provider.providerKey, true);
    if (connectionIssue) {
      setError(owner === selection ? undefined : `Review the Inference step before continuing. ${connectionIssue}`);
      return;
    }
    if (requiresProviderPreparation(provider, draft)) {
      // Keep the exact request value in this stack frame only. The reactive
      // password field is cleared before validation can return or any command
      // can settle ambiguously.
      owner.clearSecret(provider.providerKey);
      setBusy(true);
      setError(undefined);
      setProgress(undefined);
      const preparationActivity: OnboardingActivity = {
        kind: "preparing_provider",
        label: `Preparing ${provider.label} for ${role}…`,
        role, providerKey: provider.providerKey,
      };
      setActivity(preparationActivity);
      let shouldDiscover = false;
      try {
        const result = await operations.prepareProvider({
          providerKey: provider.providerKey,
          settings: draft.settings,
          secretValues: draft.secrets,
        });
        acknowledgeConnection(provider.providerKey, draft.settings, draft.hasChanges);
        automaticDiscoveryKeys[`${role}:${provider.providerKey}`] = "explicit";
        const refreshed = await refresh({ preserveExpanded: true, preserveSelections: true });
        shouldDiscover = refreshed !== undefined && !result.restartRequired;
        if (result.restartRequired) {
          setProgress(
            `${provider.label} is saved, but could not be loaded. Restart Branespace, then review setup before continuing.`,
          );
        }
      } catch (caught) {
        const failure = messageWithoutSecrets(caught, Object.values(draft.secrets), "prepare");
        await refresh({ preserveExpanded: true, preserveSelections: true });
        if (caught instanceof OnboardingCommandRejectedError) setRepairPluginIds(caught.repairPluginIds);
        setError(failure);
      } finally {
        if (activity() === preparationActivity) setActivity(undefined);
        setBusy(false);
      }
      if (shouldDiscover) await discoverAvailableModels([role], selectedKey);
      return;
    }
    await discoverAvailableModels([role], selectedKey);
  }

  function requiresProviderPreparation(
    provider: OnboardingSnapshot["providers"][number],
    draft: ReturnType<typeof connectionDraft>,
  ): boolean {
    return (
      !provider.defaultConnectionAvailable ||
      draft.hasChanges ||
      !provider.runtimeLoaded
    );
  }

  function discoveryButtonDisabled(
    role: DiscoveryRole,
    provider: OnboardingSnapshot["providers"][number],
  ): boolean {
    const requiresPreparation = requiresProviderPreparation(
      provider,
      connectionDraft(role, provider),
    );
    return (
      busy() ||
      !provider.sourceDiscovered ||
      missingSource().length > 0 ||
      (!requiresPreparation && props.agenticHost === undefined)
    );
  }

  function connectionDraft(
    role: DiscoveryRole,
    provider: OnboardingSnapshot["providers"][number],
  ): {
    settings: Readonly<Record<string, import("../../../contracts/plugins/pluginSettings").JsonValue>>;
    secrets: Readonly<Record<string, string>>;
    hasChanges: boolean;
  } {
    const owner = connectionOwner(role, provider.providerKey);
    const secrets = owner.secretValues(provider.providerKey);
    const settings = owner.pendingSettings(provider.providerKey);
    return {
      settings,
      secrets,
      hasChanges: Object.keys(secrets).length > 0 || Object.keys(settings).length > 0,
    };
  }

  function connectionOwner(role: DiscoveryRole, key: string): ProviderSelection {
    return role === "inference" || embedding.sharesConnection(key) ? inference : embedding;
  }

  function acknowledgeConnection(key: string, settings: ReturnType<ProviderSelection["settings"]>, changed: boolean): void {
    if (!changed) return; // An empty request reuses the existing connection.
    // Both roles use one durable connection. Update its baseline without
    // overwriting either role's visible draft or acknowledging its other edits.
    inference.acknowledgeSettings(key, settings);
    embedding.acknowledgeSettings(key, settings);
  }

  function clearSecretDrafts(): void {
    inference.clearSecrets();
    embedding.clearSecrets();
  }

  function stepIssue(step: OnboardingStepIndex): string | undefined {
    if (step === 0) {
      if (needsChatChoice()) return "Choose Chat only to continue with the current setup.";
      if (!registryStepReady()) {
        return "Choose and enable a checked registry, or explicitly continue with local plugin sources only.";
      }
      if (!freshSnapshotReady()) {
        return error() ?? LOADING_ONBOARDING_MESSAGE;
      }
      return undefined;
    }
    if (!freshSnapshotReady()) {
      return error() ?? LOADING_ONBOARDING_MESSAGE;
    }
    if (missingSource().length > 0) {
      return `Add the missing plugin source before continuing: ${missingSource()
        .map((plugin) => plugin.pluginId)
        .join(", ")}.`;
    }
    if (step === 1 || chatOnly()) return inference.issue();
    if (step === 2) {
      const inferenceIssue = inference.issue();
      return inferenceIssue ? `Review the Inference step before continuing. ${inferenceIssue}` : embedding.issue();
    }
    return inference.issue() ?? embedding.issue();
  }

  function goBack(): void {
    const previous = (chatOnly() && activeStep() === 3 ? 1 : Math.max(0, activeStep() - 1)) as OnboardingStepIndex;
    setError(undefined);
    setProgress(undefined);
    setActiveStep(previous);
  }

  async function goNext(): Promise<void> {
    if (busy() || registryAction()?.busy) return;
    if (!freshSnapshotReady()) {
      setError(error() ?? LOADING_ONBOARDING_MESSAGE);
      return;
    }
    const current = activeStep();
    if (current === 0 && needsChatChoice()) {
      setError(stepIssue(0)); return;
    }
    if (current === 0 && !registryStepReady()) {
      setError(undefined);
      if (!(await registryAction()?.advance())) return;
    }
    const selection = current === 1 ? inference : current === 2 ? embedding : undefined;
    if (selection) for (const provider of selection.providers()) selection.validate(provider.providerKey);
    const issue = stepIssue(current);
    if (issue !== undefined) {
      setError(selection && selection.providers().length && selection.issue() === issue ? undefined : issue);
      return;
    }
    const next = (chatOnly() && current === 1 ? 3 : Math.min(3, current + 1)) as OnboardingStepIndex;
    setError(undefined);
    setProgress(undefined);
    setActiveStep(next);
  }

  function closeWizard(): void {
    if (busy() || registryAction()?.busy) return;
    setCloseRequested(true);
  }

  function confirmCloseWizard(): void {
    if (busy() || registryAction()?.busy) return;
    resetVisitState();
    setSetupChoice(undefined);
    setCloseRequested(false);
    setExpanded(false);
  }

  async function checkSavedDefaults(pending: PendingDefaults) {
    const saved = await refresh({ preserveExpanded: true, preserveSelections: true });
    if (pendingCheck() !== pending) return;
    if (!saved) {
      if (typeof pending !== "string") setError("Setup was saved. Check the saved setup after reconnecting to review permissions.");
      return;
    }
    setPendingCheck(undefined);
    if (!chatOnly() && savedDefaultsMatch(saved, pending, inference, embedding)) {
      setProgress("Both saved models match. Review their current permissions.");
      setActiveStep(4);
    } else if (saved.state !== "configured" || saved.readinessState === "ready") {
      setError("Core could not confirm all your changes. Review the saved providers and defaults before saving again.");
    }
  }

  async function checkSavedSetup() {
    const pending = pendingCheck();
    if (busy() || !pending || !props.operations) return;
    setBusy(true);
    try {
      if (pending !== "chat") return await checkSavedDefaults(pending);
      const current = await refresh({ preserveExpanded: true });
      if (!current) return;
      if (current.chatOnlyState === "profile_configured" && current.defaultInference) {
        setActiveStep(4);
        props.onConfigured?.({ state: "profile_configured", inferencePresetId: current.defaultInference.presetId });
      } else {
        setActiveStep(0); setSetupChoice(undefined);
        setProgress("Core has no current chat-only default. Review setup before choosing again.");
      }
    } finally { setBusy(false); }
  }

  async function finish() {
    const operations = props.operations;
    const current = snapshot();
    const provider = inference.provider(inference.defaultKey());
    const embeddingProvider = embedding.provider(embedding.defaultKey());
    if (
      !freshSnapshotReady() ||
      operations === undefined ||
      current === undefined ||
      provider === undefined ||
      (!chatOnly() && embeddingProvider === undefined) || pendingCheck() ||
      busy()
    ) {
      return;
    }
    setProgress(undefined);
    const validation = stepIssue(3);
    if (validation) { setError(validation); return; }
    const roleInputs = (selection: ProviderSelection) => selection.providers().map((item): OnboardingRoleInput => ({
      providerKey: item.providerKey,
      modelId: selection.draft(item.providerKey).modelId.trim(),
      settings: selection.sharesConnection(item.providerKey) ? {} : selection.pendingSettings(item.providerKey),
      secretValues: selection.sharesConnection(item.providerKey) ? {} : selection.secretValues(item.providerKey),
    }));
    const inferenceInputs = roleInputs(inference);
    const embeddingInputs = chatOnly() ? [] : roleInputs(embedding);
    // Saving confirms even a suggested model. Keep it through a failed readback.
    if (!chatOnly()) for (const role of [inference, embedding]) role.patch(role.defaultKey(), { modelEdited: true });
    clearSecretDrafts();
    setBusy(true);
    setError(undefined);
    const applyActivity: OnboardingActivity = {
      kind: "applying_onboarding",
      label: "Core is validating and applying the onboarding plan…",
    };
    setActivity(applyActivity);
    controller?.abort();
    controller = new AbortController();
    let defaultsApplied = false;
    let chatSubmitted = false;
    let acknowledgedChatId: string | undefined;
    try {
      if (chatOnly()) {
        const selected = inferenceInputs[0];
        if (!selected || inferenceInputs.length !== 1 || current.chatOnlyState !== "available") {
          throw new Error("Refresh setup to check the selected chat profile.");
        }
        const { providerKey, modelId, settings, secretValues } = selected;
        const hasChanges = Object.keys(settings).length > 0 || Object.keys(secretValues).length > 0;
        if (!provider.runtimeLoaded || !provider.defaultConnectionAvailable || hasChanges) {
          const prepared = await operations.prepareProvider({ providerKey, settings, secretValues, signal: controller.signal });
          acknowledgeConnection(providerKey, settings, hasChanges);
          if (prepared.restartRequired) throw new Error("Restart Branespace to load the saved provider, then review chat setup.");
        }
        chatSubmitted = true;
        const result = await operations.applyChatOnlyOnboarding({ providerKey, modelId, signal: controller.signal });
        acknowledgedChatId = result.inferencePresetId;
        const observed = await refresh({ preserveExpanded: true });
        if (observed?.chatOnlyState !== "profile_configured" || observed.defaultInference?.presetId !== result.inferencePresetId) {
          throw new Error("The saved chat profile could not be verified. Reopen setup to check its current state.");
        }
        setActiveStep(4);
        props.onConfigured?.(result);
        return;
      }
      const result = await applyProviderSetup({
        operations, snapshot: current, inference: inferenceInputs, embedding: embeddingInputs,
        inferenceDefault: inference.defaultKey(), embeddingDefault: embedding.defaultKey(),
        signal: controller.signal, prepared: (key) => {
          const inferenceInput = inferenceInputs.find((row) => row.providerKey === key);
          const submitted = inferenceInput ?? embeddingInputs.find((row) => row.providerKey === key)!;
          acknowledgeConnection(key, submitted.settings,
            Object.keys(submitted.settings).length > 0 || Object.keys(submitted.secretValues).length > 0);
        },
        defaultsApplied: () => { defaultsApplied = true; },
      });
      setProgress(
        result.restartRequired
          ? "Setup is saved, but the selected providers could not be loaded. Restart Branespace, then review setup before continuing."
          : undefined,
      );
      if (result.restartRequired) {
        await refresh({ preserveExpanded: true, preserveSelections: true });
      } else {
        setPendingCheck(result);
        await checkSavedDefaults(result);
      }
      props.onConfigured?.(result);
    } catch (caught) {
      if (!chatOnly() && caught instanceof OnboardingCommandRejectedError) {
        const committedConnections = caught.completedSteps.filter((step) => step.startsWith("connection:")).length;
        const primaryKeys = [...new Set([inference.defaultKey(), embedding.defaultKey()])];
        for (const key of primaryKeys.slice(0, committedConnections)) {
          const submitted = inferenceInputs.find((row) => row.providerKey === key)
            ?? embeddingInputs.find((row) => row.providerKey === key);
          if (submitted) {
            acknowledgeConnection(
              key,
              submitted.settings,
              Object.keys(submitted.settings).length > 0 || Object.keys(submitted.secretValues).length > 0,
            );
          }
        }
      }
      const failure = caught instanceof ProviderPreparationNeedsRestart ? caught.message : messageWithoutSecrets(caught, [
        ...[...inferenceInputs, ...embeddingInputs].flatMap((row) => Object.values(row.secretValues)),
      ], "apply");
      setProgress(undefined);
      if (!chatOnly() && caught instanceof ApiClientError && (caught.status === 502 || caught.kind === "network")) {
        // The connection or additional profiles cannot be verified from the two defaults.
        const defaultsOnly = provider.defaultConnectionAvailable && embeddingProvider?.defaultConnectionAvailable &&
          inferenceInputs.length === 1 && embeddingInputs.length === 1 &&
          [...inferenceInputs, ...embeddingInputs].every(row => !Object.keys(row.settings).length && !Object.keys(row.secretValues).length);
        setPendingCheck(defaultsOnly ? "defaults" : "review");
        setError(defaultsApplied
          ? "Initial defaults were saved. The connection was interrupted while saving additional profiles. Check the saved setup."
          : "The connection was interrupted. Check the saved setup before making another change.");
        return;
      }
      const observed = await refresh({ preserveExpanded: true, preserveSelections: true });
      setExpanded(true);
      if (chatSubmitted && !(caught instanceof OnboardingCommandRejectedError)) {
        const actual = observed?.defaultInference, intended = inferenceInputs[0]!;
        if (observed?.chatOnlyState === "profile_configured" && actual?.providerKey === intended.providerKey &&
          actual.modelId === intended.modelId && (!acknowledgedChatId || acknowledgedChatId === actual.presetId)) {
          setActiveStep(4);
          props.onConfigured?.({ state: "profile_configured", inferencePresetId: actual.presetId });
          return;
        }
        setPendingCheck("chat");
        setActiveStep(3);
        setError("The chat setup change could not be confirmed. Check the saved profile before continuing.");
        return;
      }
      if (!observed && !chatOnly()) setPendingCheck("review");
      if (caught instanceof OnboardingCommandRejectedError) setRepairPluginIds(caught.repairPluginIds);
      setError(defaultsApplied
        ? `Initial defaults were saved, but an additional provider profile could not be saved. ${failure} Review the selected providers before trying again.`
        : failure);
    } finally {
      if (activity() === applyActivity) setActivity(undefined);
      setBusy(false);
    }
  }

  async function complete(): Promise<void> {
    if (!permissionReview.ready() || busy() || !reviewingPermissions()) return;
    const focus = permissionReview.focus(), operations = relevanceOperations(), host = profileHost();
    setBusy(true); setError(undefined); setProgress(undefined);
    try {
      const [profileReady, routesRead] = await Promise.all([profileAuthorization.refresh(), permissionReview.refresh()]);
      if (!reviewingPermissions()) return;
      if (host !== profileHost() || (!chatOnly() && (focus !== permissionReview.focus() || operations !== relevanceOperations()))) {
        setError("The permission review changed. Check the current decisions before finishing.");
        return;
      }
      if (!routesRead) throw new Error();
      if (!profileReady || !permissionReview.ready()) {
        permissionReview.select(undefined);
        setError("Permissions changed while setup was open. Review the remaining permissions before finishing.");
        return;
      }
      props.onAuthorizationChanged?.(chatOnly() ? "chat" : "standard");
      setExpanded(false);
    } catch {
      setError("Setup permissions could not be verified. Refresh them after reconnecting, or close setup and finish later.");
    } finally {
      setBusy(false);
    }
  }

  const viewModel = {
    snapshot, snapshotFresh: () => snapshotFresh() && snapshot() !== undefined, chatOnly, chooseChatOnly, chooseStandard,
    checkLabel: () => pendingCheck() === "chat" ? "Check saved chat profile" : pendingCheck() ? "Check saved setup" : undefined,
    checkSavedSetup,
    operationsAvailable: () => props.operations !== undefined,
    get runtimeSetup() { return chatOnly() ? undefined : props.operations?.runtimeSetup; },
    prepareOllamaSetup: async (signal: AbortSignal) => {
      if (!props.operations) throw new Error("Onboarding is unavailable.");
      const provider = inference.provider("ollama");
      if (provider && repairPluginIds().includes(provider.pluginId)) {
        setRepairPluginIds([]);
        setError(undefined);
      }
      try {
        const result = await props.operations.prepareProvider({ providerKey: "ollama",
          settings: provider?.defaultConnectionAvailable ? {} : { base_url: "http://127.0.0.1:11434" }, secretValues: {} });
        if (result.restartRequired) throw new Error("Restart Branespace to use the activated Ollama provider.");
        return true;
      } catch (caught) {
        if (signal.aborted) return false;
        if (!(caught instanceof OnboardingCommandRejectedError) || caught.failureCode !== "plugin_release_review_required"
          || !provider || !caught.repairPluginIds.includes(provider.pluginId)) throw caught;
        setRepairPluginIds([provider.pluginId]);
        setError(messageWithoutSecrets(caught, [], "prepare"));
        return false;
      }
    },
    useOllamaModels: (inferenceModel: string, embeddingModel: string) => {
      inference.patch("ollama", { settings: { ...inference.settings("ollama"), base_url: "http://127.0.0.1:11434" } });
      inference.useVerifiedModel("ollama", inferenceModel);
      embedding.useVerifiedModel("ollama", embeddingModel);
      delete automaticDiscoveryKeys["embedding:ollama"];
      void configureAndDiscover("inference", "ollama");
    },
    registryOperations: props.registryOperations,
    expanded,
    activeStep,
    registryAction,
    setRegistryAction,
    refreshSources: async () => {
      setBusy(true);
      try { await refresh({ preserveExpanded: true, preserveSelections: true }); }
      finally { setBusy(false); }
    },
    busy: () => busy() || registryAction()?.busy === true || profileAuthorization.busy() || permissionReview.busy(),
    registryStepReady,
    missingSource,
    error,
    repairPluginIds: () => repairPluginIds().length ? repairPluginIds() :
      snapshot()?.state === "configured" && snapshot()?.readinessState !== "ready"
        ? [...new Set(snapshot()?.readinessBlockers.map(blocker => blocker.pluginId))] : [],
    openPluginRepair: (pluginId: string) => props.onOpenPluginRepair?.(pluginId),
    pluginRepairAvailable: () => props.onOpenPluginRepair !== undefined,
    progress,
    activity,
    inference,
    embedding,
    setRegistryReady,
    setLocalSourcesOnly,
    close: closeWizard,
    closeRequested,
    cancelClose: () => setCloseRequested(false),
    confirmClose: confirmCloseWizard,
    goBack,
    goNext,
    stepIssue,
    discoveryButtonDisabled,
    configureAndDiscover,
    finish,
    complete,
    reviewPermissions: () => { setError(undefined); setProgress(undefined); setActiveStep(4); },
    profileAuthorization,
    permissionReview,
    clearPermissionNotice: () => setError(undefined),
    moduleName: props.moduleName,
  } satisfies OnboardingWizardViewModel;

  return (
    <>
      <OnboardingStatusNotice
        visible={!expanded() && snapshot() === undefined && error() !== undefined}
        retryAvailable={props.operations !== undefined}
        retry={() => void refresh()}
      />
      <Show when={!expanded() && savedChat() && !profileAuthorization.busy()}>
        <div class="status-message" role="status">
          <Show when={profileAuthorization.ready()} fallback={<>
            Chat profile saved. <Button variant="quiet" onClick={() => { setActiveStep(4); setExpanded(true); }}>Review chat permissions</Button>
          </>}>Ready for chat</Show>
          <Show when={snapshot()?.windowsSetupChoice}><Button variant="quiet" onClick={chooseStandard}>Set up computer access</Button></Show>
        </div>
      </Show>
      <OnboardingWizardView
        model={viewModel}
        windowsPowerShell={props.operations?.windowsPowerShell}
        shellSaved={() => props.onAuthorizationChanged?.("standard")}
        shellSaving={setShellSaving}
        managedContexts={props.managedContexts}
      />
    </>
  );
}
