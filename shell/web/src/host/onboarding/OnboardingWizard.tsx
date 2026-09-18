import {
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
  onMount,
} from "solid-js";

import type {
  AgenticHostOperations,
  EmbeddingModelOption,
  ModelOption,
} from "../../contracts/agents/agentic";
import type {
  OnboardingApplyResult,
  OnboardingOperations,
  OnboardingProviderStatus,
  OnboardingSnapshot,
} from "../../contracts/onboarding/onboarding";
import type { PluginRegistryOperations } from "../../contracts/plugins/pluginRegistry";
import { OnboardingStatusNotice } from "./OnboardingStatus";
import {
  OnboardingWizardView,
  isSelectableModel,
  type DiscoveryRole,
  type EmbeddingSelectionOption,
  type OnboardingActivity,
  type OnboardingStepIndex,
  type OnboardingWizardViewModel,
} from "./OnboardingWizardView";

interface OnboardingWizardProps {
  operations: OnboardingOperations | undefined;
  agenticHost: AgenticHostOperations | undefined;
  registryOperations: PluginRegistryOperations | undefined;
  openRequest?: number;
  onConfigured?: (result: OnboardingApplyResult) => void;
}

export function OnboardingWizard(props: OnboardingWizardProps) {
  const [snapshot, setSnapshot] = createSignal<OnboardingSnapshot>();
  const [providerKey, setProviderKey] = createSignal("openai");
  const [embeddingProviderKey, setEmbeddingProviderKey] = createSignal("ollama");
  const [apiKey, setApiKey] = createSignal("");
  const [embeddingApiKey, setEmbeddingApiKey] = createSignal("");
  const [organizationId, setOrganizationId] = createSignal("");
  const [embeddingOrganizationId, setEmbeddingOrganizationId] = createSignal("");
  const [baseUrl, setBaseUrl] = createSignal("");
  const [embeddingBaseUrl, setEmbeddingBaseUrl] = createSignal("");
  const [modelId, setModelId] = createSignal("");
  const [embeddingModelId, setEmbeddingModelId] = createSignal("");
  const [modelOptions, setModelOptions] = createSignal<readonly ModelOption[]>([]);
  const [embeddingModelOptions, setEmbeddingModelOptions] = createSignal<
    readonly EmbeddingSelectionOption[]
  >([]);
  const [busy, setBusy] = createSignal(false);
  const [registryReady, setRegistryReady] = createSignal(false);
  const [localSourcesOnly, setLocalSourcesOnly] = createSignal(false);
  const [expanded, setExpanded] = createSignal(false);
  const [activeStep, setActiveStep] = createSignal<OnboardingStepIndex>(0);
  const [furthestStep, setFurthestStep] = createSignal<OnboardingStepIndex>(0);
  const [error, setError] = createSignal<string>();
  const [progress, setProgress] = createSignal<string>();
  const [activity, setActivity] = createSignal<OnboardingActivity>();
  let controller: AbortController | undefined;
  let discoveryController: AbortController | undefined;
  const automaticDiscoveryKeys: Partial<Record<DiscoveryRole, string>> = {};
  let dialog: HTMLDialogElement | undefined;

  const selectedProvider = createMemo(() =>
    snapshot()?.providers.find((provider) => provider.providerKey === providerKey()),
  );
  const selectedEmbeddingProvider = createMemo(() =>
    snapshot()?.providers.find(
      (provider) => provider.providerKey === embeddingProviderKey(),
    ),
  );
  const registryStepReady = createMemo(
    () => registryReady() || localSourcesOnly(),
  );
  const missingSource = createMemo(() => {
    const candidates = [
      ...(snapshot()?.foundations ?? []),
      ...(selectedProvider() === undefined ? [] : [selectedProvider()!]),
      ...(selectedEmbeddingProvider() === undefined
        ? []
        : [selectedEmbeddingProvider()!]),
    ];
    return candidates.filter(
      (plugin, index) =>
        !plugin.sourceDiscovered &&
        candidates.findIndex((candidate) => candidate.pluginId === plugin.pluginId) ===
          index,
    );
  });

  onMount(() => void refresh());
  onCleanup(() => {
    controller?.abort();
    discoveryController?.abort();
    clearSecretDrafts();
  });

  createEffect(() => {
    if (props.openRequest !== undefined) {
      clearSecretDrafts();
      setActiveStep(0);
      setFurthestStep(0);
      setError(undefined);
      setProgress(undefined);
      setExpanded(true);
    }
  });

  createEffect(() => {
    const current = dialog;
    if (current === undefined) return;
    if (expanded()) {
      if (!current.open) {
        if (typeof current.showModal === "function") {
          current.showModal();
        } else {
          current.setAttribute("open", "");
        }
      }
      window.setTimeout(() => {
        current
          .querySelector<HTMLElement>('[aria-current="step"]')
          ?.focus();
      }, 0);
      return;
    }
    if (current.open) {
      if (typeof current.close === "function") {
        current.close();
      } else {
        current.removeAttribute("open");
      }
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
    const provider =
      role === "inference" ? selectedProvider() : selectedEmbeddingProvider();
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
    if (automaticDiscoveryKeys[role] === key) return;
    automaticDiscoveryKeys[role] = key;
    void discoverAvailableModels([role]);
  });

  async function refresh(
    options: {
      preserveExpanded?: boolean;
      preserveSelections?: boolean;
    } = {},
  ): Promise<OnboardingSnapshot | undefined> {
    const operations = props.operations;
    if (operations === undefined) return;
    controller?.abort();
    controller = new AbortController();
    setError(undefined);
    const inspectionActivity: OnboardingActivity | undefined =
      snapshot() === undefined && activity() === undefined
        ? {
            kind: "inspecting_onboarding",
            label: "Loading onboarding state from Core…",
          }
        : undefined;
    if (inspectionActivity !== undefined) setActivity(inspectionActivity);
    try {
      const next = await operations.inspectOnboarding({ signal: controller.signal });
      if (
        !options.preserveExpanded &&
        !(snapshot() === undefined && props.openRequest !== undefined)
      ) {
        // Command authority is not evidence that setup is missing. Only the
        // inspected state may open setup automatically; explicit opens stay open.
        setExpanded(
          next.state !== "configured" ||
          next.readinessState !== "ready" ||
          next.restartRequired,
        );
      }
      if (!options.preserveSelections) hydrateSelections(next);
      setSnapshot(next);
      return next;
    } catch (caught) {
      setError(message(caught));
      return undefined;
    } finally {
      if (activity() === inspectionActivity) setActivity(undefined);
    }
  }

  function hydrateSelections(next: OnboardingSnapshot): void {
    const inferenceDefault = next.defaultInference;
    if (
      inferenceDefault?.providerKey !== null &&
      inferenceDefault?.providerKey !== undefined &&
      next.providers.some(
        (provider) =>
          provider.providerKey === inferenceDefault.providerKey &&
          provider.modelProviderId === inferenceDefault.providerId &&
          provider.pluginId === inferenceDefault.providerPluginId,
      )
    ) {
      setProviderKey(inferenceDefault.providerKey);
      setModelId(inferenceDefault.modelId);
    } else if (!modelId()) {
      setModelId(
        next.providers.find((provider) => provider.providerKey === providerKey())
          ?.suggestedModelIds[0] ?? "",
      );
    }
    const embeddingDefault = next.defaultEmbedding;
    if (
      embeddingDefault?.providerKey !== null &&
      embeddingDefault?.providerKey !== undefined &&
      next.providers.some(
        (provider) =>
          provider.providerKey === embeddingDefault.providerKey &&
          provider.embeddingProviderId === embeddingDefault.providerId &&
          provider.pluginId === embeddingDefault.providerPluginId,
      )
    ) {
      setEmbeddingProviderKey(embeddingDefault.providerKey);
      setEmbeddingModelId(embeddingDefault.modelId);
    } else if (!embeddingModelId()) {
      setEmbeddingModelId(
        next.providers.find(
          (provider) => provider.providerKey === embeddingProviderKey(),
        )?.suggestedEmbeddingModelIds[0] ?? "",
      );
    }
    setBaseUrl(
      initialBaseUrl(
        next.providers.find((provider) => provider.providerKey === providerKey()),
      ),
    );
    setEmbeddingBaseUrl(
      initialBaseUrl(
        next.providers.find(
          (provider) => provider.providerKey === embeddingProviderKey(),
        ),
      ),
    );
  }

  function chooseProvider(key: string) {
    clearSecretDrafts();
    setProviderKey(key);
    setModelOptions([]);
    const provider = snapshot()?.providers.find((item) => item.providerKey === key);
    setModelId(provider?.suggestedModelIds[0] ?? "");
    setOrganizationId("");
    setBaseUrl(initialBaseUrl(provider));
  }

  function chooseEmbeddingProvider(key: string) {
    clearSecretDrafts();
    setEmbeddingProviderKey(key);
    setEmbeddingModelOptions([]);
    const provider = snapshot()?.providers.find((item) => item.providerKey === key);
    setEmbeddingModelId(provider?.suggestedEmbeddingModelIds[0] ?? "");
    setEmbeddingOrganizationId("");
    setEmbeddingBaseUrl(initialBaseUrl(provider));
  }

  async function discoverAvailableModels(roles: readonly DiscoveryRole[]) {
    const host = props.agenticHost;
    if (host === undefined || busy()) return;
    discoveryController?.abort();
    discoveryController = new AbortController();
    setBusy(true);
    setError(undefined);
    setProgress(undefined);
    const discoveryActivity = modelDiscoveryActivity(
      roles,
      selectedProvider(),
      selectedEmbeddingProvider(),
    );
    setActivity(discoveryActivity);
    const failures: string[] = [];
    try {
      const view = host.bindAgenticView({
        moduleId: "ai.branespace.shell.onboarding",
        viewId: "provider-model-selection",
      });
      if (roles.includes("inference")) {
        const provider = selectedProvider();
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
        const provider = selectedEmbeddingProvider();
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
            if (provider.kind === "local" && catalog.options.length === 0) {
              throw new Error(
                `${provider.label} reported no installed models with embedding capability.`,
              );
            }
            if (selectedEmbeddingProvider()?.providerKey === provider.providerKey) {
              applyEmbeddingOptions(catalog.options);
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
          if (selectedProvider()?.providerKey === provider.providerKey) {
            applyInferenceOptions(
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
      if (selectedProvider()?.providerKey === provider.providerKey) {
        applyInferenceOptions(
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
    if (selectedProvider()?.providerKey === provider.providerKey) {
      applyInferenceOptions(catalog.options);
    }
  }

  function applyInferenceOptions(options: readonly ModelOption[]): void {
    const current = modelId().trim();
    const exact = options.some((option) => option.modelId === current);
    const next =
      current && !exact
        ? [{ modelId: current, availability: "saved_unavailable" }, ...options]
        : [...options];
    setModelOptions(next);
    if (!current) setModelId(next.find(isSelectableModel)?.modelId ?? "");
  }

  function applyEmbeddingOptions(options: readonly EmbeddingModelOption[]): void {
    const current = embeddingModelId().trim();
    const exact = options.some((option) => option.modelId === current);
    const next: EmbeddingSelectionOption[] =
      exact || !current
        ? [...options]
        : [
            {
              modelId: current,
              availability: "saved_unavailable",
              vectorSpaceDigest: null,
              dimensions: null,
            },
            ...options,
          ];
    setEmbeddingModelOptions(next);
    if (!current) {
      setEmbeddingModelId(next.find(isSelectableModel)?.modelId ?? "");
    }
  }

  async function configureAndDiscover(role: DiscoveryRole): Promise<void> {
    const provider =
      role === "inference" ? selectedProvider() : selectedEmbeddingProvider();
    const operations = props.operations;
    if (provider === undefined || operations === undefined || busy()) return;
    const draft = connectionDraft(role, provider);
    if (requiresProviderPreparation(provider, draft)) {
      // Keep the exact request value in this stack frame only. The reactive
      // password field is cleared before validation can return or any command
      // can settle ambiguously.
      clearSecretDrafts();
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
        automaticDiscoveryKeys[role] = undefined;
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
        setError(failure);
      } finally {
        if (activity() === preparationActivity) setActivity(undefined);
        setBusy(false);
      }
      if (shouldDiscover) await discoverAvailableModels([role]);
      return;
    }
    await discoverAvailableModels([role]);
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
    const sharesInferenceConnection =
      role === "embedding" &&
      selectedProvider()?.connectionTypeId === provider.connectionTypeId;
    const useInferenceFields = role === "inference" || sharesInferenceConnection;
    const key = useInferenceFields ? apiKey() : embeddingApiKey();
    const settings = providerSettings(
      provider.providerKey,
      useInferenceFields ? organizationId() : embeddingOrganizationId(),
      useInferenceFields ? baseUrl() : embeddingBaseUrl(),
    );
    return {
      settings,
      apiKey: key,
      hasChanges: Boolean(key) || Object.keys(settings).length > 0,
    };
  }

  function clearConnectionDraft(
    role: DiscoveryRole,
    provider: OnboardingSnapshot["providers"][number],
  ): void {
    const sharesInferenceConnection =
      role === "embedding" &&
      selectedProvider()?.connectionTypeId === provider.connectionTypeId;
    if (role === "inference" || sharesInferenceConnection) {
      setApiKey("");
      setOrganizationId("");
      setBaseUrl("");
      return;
    }
    setEmbeddingApiKey("");
    setEmbeddingOrganizationId("");
    setEmbeddingBaseUrl("");
  }

  function clearSecretDrafts(): void {
    setApiKey("");
    setEmbeddingApiKey("");
  }

  function discoveryButtonLabel(
    _role: DiscoveryRole,
    _provider: OnboardingSnapshot["providers"][number],
  ): string {
    return "Fetch models from the selected provider";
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
    if (step === 1) return inferenceStepIssue();
    if (step === 2) return embeddingStepIssue();
    return inferenceStepIssue() ?? embeddingStepIssue();
  }

  function inferenceStepIssue(): string | undefined {
    const provider = selectedProvider();
    if (provider === undefined || provider.modelProviderId === null) {
      return "Choose a shipped inference provider.";
    }
    if (!modelId().trim()) {
      return "Choose an exact inference model before continuing.";
    }
    const option = modelOptions().find(
      (candidate) => candidate.modelId === modelId().trim(),
    );
    if (option !== undefined && !isSelectableModel(option)) {
      return "Choose an inference model confirmed compatible with this provider.";
    }
    return validateApiKey(
      "Inference",
      provider,
      providerSettings(provider.providerKey, organizationId(), baseUrl()),
      apiKey(),
    );
  }

  function embeddingStepIssue(): string | undefined {
    const provider = selectedEmbeddingProvider();
    if (provider === undefined || provider.embeddingProviderId === null) {
      return "Choose a shipped embedding provider.";
    }
    if (!embeddingModelId().trim()) {
      return "Choose an exact embedding model before continuing.";
    }
    const option = embeddingModelOptions().find(
      (candidate) => candidate.modelId === embeddingModelId().trim(),
    );
    if (option !== undefined && !isSelectableModel(option)) {
      return "Choose an available embedding model from this provider.";
    }
    const sharesConnection =
      provider.connectionTypeId === selectedProvider()?.connectionTypeId;
    if (sharesConnection) return undefined;
    return validateApiKey(
      "Embedding",
      provider,
      providerSettings(
        provider.providerKey,
        embeddingOrganizationId(),
        embeddingBaseUrl(),
      ),
      embeddingApiKey(),
    );
  }

  function goToStep(step: OnboardingStepIndex): void {
    if (busy() || step > furthestStep()) return;
    setError(undefined);
    setActiveStep(step);
  }

  function goBack(): void {
    const previous = Math.max(0, activeStep() - 1) as OnboardingStepIndex;
    setError(undefined);
    setActiveStep(previous);
  }

  function goNext(): void {
    const current = activeStep();
    const issue = stepIssue(current);
    if (issue !== undefined) {
      setError(issue);
      return;
    }
    const next = Math.min(3, current + 1) as OnboardingStepIndex;
    setError(undefined);
    setActiveStep(next);
    if (next > furthestStep()) setFurthestStep(next);
  }

  function closeWizard(): void {
    clearSecretDrafts();
    setExpanded(false);
  }

  async function finish() {
    const operations = props.operations;
    const current = snapshot();
    const provider = selectedProvider();
    const embeddingProvider = selectedEmbeddingProvider();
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
    if (!modelId().trim()) {
      setError("Choose an exact inference model ID before compiling the presets.");
      return;
    }
    if (!embeddingModelId().trim()) {
      setError("Choose an exact embedding model ID before compiling the presets.");
      return;
    }
    const selectedInferenceOption = modelOptions().find(
      (option) => option.modelId === modelId().trim(),
    );
    if (
      selectedInferenceOption !== undefined &&
      !isSelectableModel(selectedInferenceOption)
    ) {
      setError("Choose an inference model confirmed compatible with this provider.");
      return;
    }
    const selectedEmbeddingOption = embeddingModelOptions().find(
      (option) => option.modelId === embeddingModelId().trim(),
    );
    if (
      selectedEmbeddingOption !== undefined &&
      !isSelectableModel(selectedEmbeddingOption)
    ) {
      setError("Choose an available embedding model from this provider.");
      return;
    }
    if (provider.modelProviderId === null || embeddingProvider.embeddingProviderId === null) {
      setError("Both selections require shipped inference and embedding runtimes.");
      return;
    }
    const inferenceSettings = providerSettings(
      provider.providerKey,
      organizationId(),
      baseUrl(),
    );
    const sharesConnection =
      embeddingProvider.connectionTypeId === provider.connectionTypeId;
    const embeddingSettings = sharesConnection
      ? {}
      : providerSettings(
          embeddingProvider.providerKey,
          embeddingOrganizationId(),
          embeddingBaseUrl(),
        );
    const inferenceSecret = apiKey();
    const embeddingSecret = embeddingApiKey();
    // No awaited operation may leave a secret value attached to the view.
    clearSecretDrafts();
    const inferenceApiKeyError = validateApiKey(
      "Inference",
      provider,
      inferenceSettings,
      inferenceSecret,
    );
    if (inferenceApiKeyError !== undefined) {
      setError(inferenceApiKeyError);
      return;
    }
    const embeddingApiKeyError = sharesConnection
      ? undefined
      : validateApiKey(
          "Embedding",
          embeddingProvider,
          embeddingSettings,
          embeddingSecret,
        );
    if (embeddingApiKeyError !== undefined) {
      setError(embeddingApiKeyError);
      return;
    }
    setBusy(true);
    setError(undefined);
    const applyActivity: OnboardingActivity = {
      kind: "applying_onboarding",
      label: "Core is validating and applying the onboarding plan…",
    };
    setActivity(applyActivity);
    controller?.abort();
    controller = new AbortController();
    try {
      const result = await operations.applyOnboarding({
        inference: {
          providerKey: provider.providerKey,
          modelId: modelId().trim(),
          settings: inferenceSettings,
          secretValues: inferenceSecret ? { api_key: inferenceSecret } : {},
        },
        embedding: {
          providerKey: embeddingProvider.providerKey,
          modelId: embeddingModelId().trim(),
          settings: embeddingSettings,
          secretValues:
            sharesConnection || !embeddingSecret
              ? {}
              : { api_key: embeddingSecret },
        },
        signal: controller.signal,
      });
      setProgress(
        result.restartRequired
          ? "Setup is saved, but Core could not safely expand this runtime generation. Restart branespace serve as a recovery step."
          : "Inference and embedding defaults are compiled and ready.",
      );
      await refresh();
      props.onConfigured?.(result);
    } catch (caught) {
      const failure = messageWithoutSecrets(caught, [
        inferenceSecret,
        embeddingSecret,
      ]);
      setProgress(undefined);
      await refresh({ preserveExpanded: true, preserveSelections: true });
      setExpanded(true);
      setError(failure);
    } finally {
      if (activity() === applyActivity) setActivity(undefined);
      setBusy(false);
    }
  }

  const viewModel = {
    snapshot,
    operationsAvailable: () => props.operations !== undefined,
    registryOperations: props.registryOperations,
    expanded,
    activeStep,
    furthestStep,
    busy,
    registryStepReady,
    missingSource,
    error,
    progress,
    activity,
    inference: {
      providerKey,
      provider: selectedProvider,
      apiKey,
      organizationId,
      baseUrl,
      modelId,
      modelOptions,
      chooseProvider,
      setApiKey,
      setOrganizationId,
      setBaseUrl,
      setModelId,
    },
    embedding: {
      providerKey: embeddingProviderKey,
      provider: selectedEmbeddingProvider,
      apiKey: embeddingApiKey,
      organizationId: embeddingOrganizationId,
      baseUrl: embeddingBaseUrl,
      modelId: embeddingModelId,
      modelOptions: embeddingModelOptions,
      chooseProvider: chooseEmbeddingProvider,
      setApiKey: setEmbeddingApiKey,
      setOrganizationId: setEmbeddingOrganizationId,
      setBaseUrl: setEmbeddingBaseUrl,
      setModelId: setEmbeddingModelId,
    },
    setRegistryReady,
    setLocalSourcesOnly,
    close: closeWizard,
    goToStep,
    goBack,
    goNext,
    stepIssue,
    discoveryButtonDisabled,
    discoveryButtonLabel,
    configureAndDiscover,
    finish,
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
        dialogRef={(element) => {
          dialog = element;
        }}
      />
    </>
  );
}

function providerSettings(
  providerKey: string,
  organizationId: string,
  baseUrl: string,
): Readonly<Record<string, string>> {
  const settings: Record<string, string> = {};
  if (providerKey === "openai" && organizationId.trim()) {
    settings.organization_id = organizationId.trim();
  }
  if (providerKey === "ollama" && baseUrl.trim()) {
    settings.base_url = baseUrl.trim();
  }
  return settings;
}

function discoveryRoleForStep(
  step: OnboardingStepIndex,
): DiscoveryRole | undefined {
  if (step === 1) return "inference";
  if (step === 2) return "embedding";
  return undefined;
}

function modelDiscoveryActivity(
  roles: readonly DiscoveryRole[],
  inferenceProvider: OnboardingProviderStatus | undefined,
  embeddingProvider: OnboardingProviderStatus | undefined,
): OnboardingActivity {
  if (roles.length !== 1) {
    return {
      kind: "discovering_models",
      label: "Fetching available models from the selected providers…",
    };
  }
  const role = roles[0]!;
  const provider =
    role === "inference" ? inferenceProvider : embeddingProvider;
  return {
    kind: "discovering_models",
    label: `Fetching ${role} models${provider === undefined ? "" : ` from ${provider.label}`}…`,
  };
}

function initialBaseUrl(
  provider: OnboardingProviderStatus | undefined,
): string {
  if (provider === undefined || provider.defaultConnectionAvailable) return "";
  return provider.suggestedBaseUrl ?? "";
}

function validateApiKey(
  role: "Inference" | "Embedding",
  provider: OnboardingSnapshot["providers"][number],
  settings: Readonly<Record<string, string>>,
  value: string,
): string | undefined {
  if (!provider.requiredSecretNames.includes("api_key")) return undefined;
  if (value && value !== value.trim()) {
    return `${role} API key must not begin or end with whitespace.`;
  }
  if (value) return undefined;
  if (provider.defaultConnectionAvailable && Object.keys(settings).length === 0) {
    return undefined;
  }
  return `${role} API key is required for ${provider.label}.`;
}

function message(caught: unknown): string {
  return caught instanceof Error
    ? caught.message
    : "Onboarding could not continue.";
}

function messageWithoutSecrets(
  caught: unknown,
  secrets: readonly string[],
): string {
  if (secrets.some((secret) => secret.length > 0)) {
    if (message(caught) === "Onboarding outcome is unknown.") {
      return "Onboarding outcome is unknown.";
    }
    return "Onboarding operation failed without disclosing provider details.";
  }
  return message(caught);
}
