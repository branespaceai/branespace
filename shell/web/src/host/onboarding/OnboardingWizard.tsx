import {
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
  onMount,
  untrack,
} from "solid-js";

import type {
  AgenticHostOperations,
} from "../../contracts/agents/agentic";
import type {
  OnboardingApplyResult,
  OnboardingRoleInput,
  OnboardingOperations,
  OnboardingSnapshot,
} from "../../contracts/onboarding/onboarding";
import type { PluginRegistryOperations } from "../../contracts/plugins/pluginRegistry";
import type { ManagedContextOperations } from "../../contracts/onboarding/managedContexts";
import type { RelevanceAuthorizationFocus, RelevanceAuthorizationOperations } from "../../contracts/relevance/relevanceAuthorizations";
import type { RegistryContinueAction } from "../system/plugins/registryManagerController";
import { OnboardingCommandRejectedError } from "../../bridge/onboarding/onboardingClient";
import { OnboardingStatusNotice } from "./OnboardingStatus";
import {
  OnboardingWizardView,
  type DiscoveryRole,
  type OnboardingActivity,
  type OnboardingStepIndex,
  type OnboardingWizardViewModel,
} from "./OnboardingWizardView";

import { createProviderSelection, type ProviderSelection } from "./providerSelection";
import { applyProviderSetup, ProviderPreparationNeedsRestart } from "./applyProviderSetup";
import { createOnboardingProfileAuthorization, discoveryRoleForStep, modelDiscoveryActivity, validateApiKey, message, messageWithoutSecrets } from "./onboardingHelpers";

interface OnboardingWizardProps {
  managedContexts?: ManagedContextOperations;
  operations: OnboardingOperations | undefined;
  agenticHost: AgenticHostOperations | undefined;
  registryOperations: PluginRegistryOperations | undefined;
  relevanceAuthorizations?: RelevanceAuthorizationOperations;
  relevanceFocus?: RelevanceAuthorizationFocus;
  moduleName?: (pluginId: string) => string | undefined;
  onAuthorizationChanged?: () => void;
  openRequest?: number;
  onConfigured?: (result: OnboardingApplyResult) => void;
  onOpenPluginRepair?: (pluginId: string) => void;
}

export function OnboardingWizard(props: OnboardingWizardProps) {
  const [snapshot, setSnapshot] = createSignal<OnboardingSnapshot>();
  const inference = createProviderSelection(snapshot, "inference");
  const embedding = createProviderSelection(snapshot, "embedding", inference);
  const [busy, setBusy] = createSignal(false);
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
  const [relevanceReadiness, setRelevanceReadiness] = createSignal({ ready: false, busy: false });
  const profileAuthorization = createOnboardingProfileAuthorization({
    active: () => expanded() && activeStep() === 4,
    host: () => props.agenticHost,
    changed: () => props.onAuthorizationChanged?.(),
  });
  const permissionsReady = () => profileAuthorization.ready() && relevanceReadiness().ready;
  let controller: AbortController | undefined;
  let inspectionController: AbortController | undefined;
  let discoveryController: AbortController | undefined;
  const automaticDiscoveryKeys: Record<string, string | undefined> = {};

  const registryStepReady = createMemo(
    () => registryReady() || localSourcesOnly(),
  );
  const missingSource = createMemo(() => {
    const candidates = [
      ...(snapshot()?.foundations ?? []),
      ...inference.providers(),
      ...embedding.providers(),
    ];
    return candidates.filter(
      (plugin, index) =>
        !plugin.sourceDiscovered &&
        candidates.findIndex((candidate) => candidate.pluginId === plugin.pluginId) ===
          index,
    );
  });

  onMount(() => { if (props.openRequest === undefined) void refresh(); });
  onCleanup(() => {
    controller?.abort();
    inspectionController?.abort();
    discoveryController?.abort();
    clearSecretDrafts();
  });

  createEffect(() => {
    if (props.openRequest !== undefined) {
      untrack(clearSecretDrafts);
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
      busy() ||
      props.agenticHost === undefined
    ) {
      return;
    }
    const selection = role === "inference" ? inference : embedding;
    const provider = selection.providers().find((item) =>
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
    const operations = props.operations;
    if (operations === undefined) return;
    inspectionController?.abort();
    const current = new AbortController();
    inspectionController = current;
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
      if (
        !options.preserveExpanded &&
        !(snapshot() === undefined && props.openRequest !== undefined)
      ) {
        // Runtime repair and available upgrades do not erase saved setup.
        // Only missing configuration opens setup automatically; explicit opens stay open.
        setExpanded(next.state === "needs_setup");
      }
      if (!options.preserveSelections) hydrateSelections(next);
      setSnapshot(next);
      setRepairPluginIds([]);
      return next;
    } catch (caught) {
      if (current.signal.aborted || inspectionController !== current) return undefined;
      setError(message(caught));
      return undefined;
    } finally {
      if (inspectionController === current && activity() === inspectionActivity) setActivity(undefined);
    }
  }

  function hydrateSelections(next: OnboardingSnapshot): void {
    inference.hydrate(next);
    embedding.hydrate(next);
  }

  async function discoverAvailableModels(roles: readonly DiscoveryRole[], selectedKey: string) {
    const host = props.agenticHost;
    if (host === undefined || busy()) return;
    discoveryController?.abort();
    discoveryController = new AbortController();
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
            await loadInferenceModels(
              view,
              provider,
              discoveryController.signal,
            );
          } catch (caught) {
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
                  ? `${provider.label} embedding model discovery is unavailable. Ensure its local service is running.`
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
    if (provider.kind === "cloud") {
      let accountFailure: string | undefined;
      try {
        const catalog = await view.listProviderAccountModels(
          provider.modelProviderId,
          { signal },
        );
        if (catalog.state === "ready") {
          if (inference.selected(provider.providerKey)) {
            inference.applyOptions(provider.providerKey,
              catalog.models.map((option) => ({
                modelId: option.modelId,
                availability: option.classification,
              })),
            );
          }
          return;
        }
        accountFailure =
          catalog.reason ?? "Provider account model discovery is unavailable.";
      } catch (caught) {
        if (signal.aborted) throw caught;
        accountFailure = message(caught);
      }
      const fallback = await view.listModelOptions(provider.modelProviderId, {
        signal,
      });
      if (fallback.state !== "ready") {
        throw new Error(accountFailure);
      }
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
      }
      throw new Error(
        `${accountFailure} Showing adapter-supported models; account availability is unconfirmed.`,
      );
    }
    const catalog = await view.listModelOptions(provider.modelProviderId, { signal });
    if (catalog.state !== "ready") {
      throw new Error(
        `${provider.label} model discovery is unavailable. Ensure its local service is running.`,
      );
    }
    if (catalog.options.length === 0) {
      throw new Error(
        `${provider.label} reported no installed models with inference capability.`,
      );
    }
    if (inference.selected(provider.providerKey)) {
      inference.applyOptions(provider.providerKey, catalog.options);
    }
  }

  async function configureAndDiscover(role: DiscoveryRole, selectedKey: string): Promise<void> {
    const selection = role === "inference" ? inference : embedding;
    const provider = selection.provider(selectedKey);
    const operations = props.operations;
    if (provider === undefined || operations === undefined || busy()) return;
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
      const validation = validateApiKey(
        role === "inference" ? "Inference" : "Embedding",
        provider,
        draft.settings,
        draft.apiKey,
      );
      if (validation !== undefined) {
        setError(validation);
        return;
      }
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
          secretValues: draft.apiKey ? { api_key: draft.apiKey } : {},
        });
        clearConnectionDraft(role, provider);
        automaticDiscoveryKeys[`${role}:${provider.providerKey}`] = "explicit";
        await refresh({ preserveExpanded: true, preserveSelections: true });
        shouldDiscover = !result.restartRequired;
        if (result.restartRequired) {
          setProgress(
            `${provider.label} is saved, but Core could not safely expand this runtime generation. Restart branespace serve as a recovery step.`,
          );
        }
      } catch (caught) {
        const failure = messageWithoutSecrets(caught, [draft.apiKey]);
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
    settings: Readonly<Record<string, string>>;
    apiKey: string;
    hasChanges: boolean;
  } {
    const owner = connectionOwner(role, provider.providerKey);
    const key = owner.draft(provider.providerKey).apiKey;
    const settings = owner.settings(provider.providerKey);
    return {
      settings,
      apiKey: key,
      hasChanges: Boolean(key) || Object.keys(settings).length > 0,
    };
  }

  function connectionOwner(role: DiscoveryRole, key: string): ProviderSelection {
    return role === "inference" || embedding.sharesConnection(key) ? inference : embedding;
  }

  function clearConnectionDraft(role: DiscoveryRole, provider: OnboardingSnapshot["providers"][number]): void {
    connectionOwner(role, provider.providerKey).clearConnection(provider.providerKey);
  }

  function clearSecretDrafts(): void {
    inference.clearSecrets();
    embedding.clearSecrets();
  }

  function stepIssue(step: OnboardingStepIndex): string | undefined {
    if (step === 0) {
      return registryStepReady()
        ? undefined
        : "Choose and enable a checked registry, or explicitly continue with local plugin sources only.";
    }
    if (snapshot() === undefined) {
      return "Core onboarding state is still loading.";
    }
    if (missingSource().length > 0) {
      return `Add the missing plugin source before continuing: ${missingSource()
        .map((plugin) => plugin.pluginId)
        .join(", ")}.`;
    }
    if (step === 1) return inference.issue();
    if (step === 2) {
      const inferenceIssue = inference.issue();
      return inferenceIssue ? `Review the Inference step before continuing. ${inferenceIssue}` : embedding.issue();
    }
    return inference.issue() ?? embedding.issue();
  }

  function goBack(): void {
    const previous = Math.max(0, activeStep() - 1) as OnboardingStepIndex;
    setError(undefined);
    setActiveStep(previous);
  }

  async function goNext(): Promise<void> {
    if (busy() || registryAction()?.busy) return;
    const current = activeStep();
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
    const next = Math.min(3, current + 1) as OnboardingStepIndex;
    setError(undefined);
    setActiveStep(next);
  }

  function closeWizard(): void {
    if (busy() || registryAction()?.busy) return;
    setCloseRequested(true);
  }

  function confirmCloseWizard(): void {
    if (busy() || registryAction()?.busy) return;
    clearSecretDrafts();
    setCloseRequested(false);
    setExpanded(false);
  }

  async function finish() {
    const operations = props.operations;
    const current = snapshot();
    const provider = inference.provider(inference.defaultKey());
    const embeddingProvider = embedding.provider(embedding.defaultKey());
    if (
      operations === undefined ||
      current === undefined ||
      provider === undefined ||
      embeddingProvider === undefined ||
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
      settings: selection.sharesConnection(item.providerKey) ? {} : selection.settings(item.providerKey),
      secretValues: !selection.sharesConnection(item.providerKey) && selection.draft(item.providerKey).apiKey
        ? { api_key: selection.draft(item.providerKey).apiKey } : {},
    }));
    const inferenceInputs = roleInputs(inference);
    const embeddingInputs = roleInputs(embedding);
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
    try {
      const result = await applyProviderSetup({
        operations, snapshot: current, inference: inferenceInputs, embedding: embeddingInputs,
        inferenceDefault: inference.defaultKey(), embeddingDefault: embedding.defaultKey(),
        signal: controller.signal, prepared: (key) => {
          inference.clearConnection(key);
          embedding.clearConnection(key);
        },
        defaultsApplied: () => { defaultsApplied = true; },
      });
      setProgress(
        result.restartRequired
          ? "Setup is saved, but Core could not safely expand this runtime generation. Restart branespace serve as a recovery step."
          : "Defaults are saved. Review and authorize their permissions before finishing setup.",
      );
      await refresh({ preserveExpanded: true });
      if (!result.restartRequired) setActiveStep(4);
      props.onConfigured?.(result);
    } catch (caught) {
      const failure = caught instanceof ProviderPreparationNeedsRestart ? caught.message : messageWithoutSecrets(caught, [
        ...[...inferenceInputs, ...embeddingInputs].map((row) => row.secretValues.api_key ?? ""),
      ]);
      setProgress(undefined);
      await refresh({ preserveExpanded: true, preserveSelections: true });
      setExpanded(true);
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
    const operations = props.relevanceAuthorizations;
    const focus = props.relevanceFocus;
    if (!permissionsReady() || busy() || !operations || !focus) return;
    setBusy(true); setError(undefined); setProgress(undefined);
    controller?.abort();
    const current = new AbortController();
    controller = current;
    const timeout = window.setTimeout(() => current.abort(), 8_000);
    try {
      // This deadline bounds relevance reads only. The profile check owns
      // its separate discovery and authority-read deadlines.
      const relevance = Promise.all([
        operations.inspectRelevanceAuthorizations({ focus, signal: current.signal }),
        operations.inspectRelevanceMaintenanceAuthorizations({ signal: current.signal }),
      ]).finally(() => window.clearTimeout(timeout));
      const [profileReady, [query, maintenance]] = await Promise.all([
        profileAuthorization.refresh(),
        relevance,
      ]);
      if (current.signal.aborted) throw new Error();
      if (!profileReady || !query.routes.length || !maintenance.routes.length ||
          !query.routes.every(route => ["authorized", "not_declared", "not_participating"].includes(route.state)) ||
          !maintenance.routes.every(route => route.state === "authorized")) {
        setRelevanceReadiness({ ready: false, busy: false });
        setError("Permissions changed while setup was open. Review and refresh them before finishing.");
        return;
      }
      props.onAuthorizationChanged?.();
      setExpanded(false);
    } catch {
      setError("Setup permissions could not be verified. Refresh them after reconnecting, or close setup and finish later.");
    } finally {
      window.clearTimeout(timeout);
      setBusy(false);
    }
  }

  const viewModel = {
    snapshot,
    operationsAvailable: () => props.operations !== undefined,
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
    busy: () => busy() || registryAction()?.busy === true || profileAuthorization.busy() || (activeStep() === 4 && relevanceReadiness().busy),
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
    permissionsReady,
    relevanceAuthorizations: () => props.relevanceAuthorizations,
    relevanceFocus: () => props.relevanceFocus,
    moduleName: props.moduleName,
    onRelevanceReadinessChanged: setRelevanceReadiness,
    onAuthorizationChanged: () => props.onAuthorizationChanged?.(),
  } satisfies OnboardingWizardViewModel;

  return (
    <>
      <OnboardingStatusNotice
        visible={!expanded() && snapshot() === undefined && error() !== undefined}
        retryAvailable={props.operations !== undefined}
        retry={() => void refresh()}
      />
      <OnboardingWizardView
        model={viewModel}
        managedContexts={props.managedContexts}
      />
    </>
  );
}
