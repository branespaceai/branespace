import { ProfileFetchButton, ProfileModelCombobox, ProfileSelect } from "../configuration/ProfileControls";
import { Button } from "@brane-uikit";
import {
  Show,
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
  untrack,
} from "solid-js";
import type { AgenticProviderCatalog } from "../../../../contracts/agents/agentic";
import type { RemoteTarget } from "../../../../contracts/connections/remoteTools";
import {
  OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  TEXT_FUNCTION_TOOLS,
  FunctionToolProfileMutationError,
  FunctionToolOptionsReadError,
  type FunctionToolCompositionOptions,
  type FunctionToolExecutionProfile,
  type FunctionToolOptions,
  type FunctionToolProfile,
  type FunctionToolProfileWrite,
} from "../../../../contracts/functionTools/functionTools";
import {
  FunctionToolCatalogPicker,
  type FunctionToolConnectionLabel,
  type SelectedFunctionCatalog,
} from "./FunctionToolCatalogPicker";
import {
  FunctionToolSelectionFields,
  reconcileFunctionToolSelection,
  type SelectedFunctionTool,
} from "./FunctionToolSelectionFields";
import type { FunctionToolProfileServices } from "./functionToolProfilesController";
import {
  ProfileWizard,
  ProfileBasicsFields,
  ProfileReview,
  type ProfileRunType,
} from "../configuration/ProfileWizard";
import {
  ProfileMemoryFields,
  type ProfileMemoryManagement,
} from "../configuration/ProfileMemoryFields";
import { providerDisplayName } from "../catalog/SystemProfilePresentation";
import { UiAlert } from "../../../ui/UiPrimitives";
import { ProfileToolRow } from "../configuration/ProfileToolRow";
import { NativeToolFields, nativeToolBindings, nativeToolLabel } from "../nativeTools/NativeToolFields";
import type { OnboardingOperations } from "../../../../contracts/onboarding/onboarding";
import { FunctionModelCheck, type ModelCheckOperations } from "../modelCheck/FunctionModelCheck";
import { FunctionToolChangeReview } from "./FunctionToolChangeReview";
import { defaultToolInputModes, functionToolInputLabel, functionToolInputOptions, registeredToolModes, toolModelsForAgent } from "../configuration/functionToolInputSupport";

export function FunctionToolProfileEditor(props: {
  readonly preset?: FunctionToolProfile;
  readonly services: FunctionToolProfileServices | undefined;
  readonly nativeToolOperations?: Pick<OnboardingOperations, "listNativeToolOptions" | "checkNativeToolCompatibility"> & ModelCheckOperations;
  readonly providers: AgenticProviderCatalog | undefined;
  readonly onSaved: (profile: FunctionToolProfile) => void;
  readonly onInspectSaved: () => void;
  readonly onCancel: () => void;
  readonly onBusyChange?: (busy: boolean) => void;
  readonly onSelectFamily?: (family: ProfileRunType) => void;
  readonly draftName?: string;
  readonly onNameChange?: (value: string) => void;
  readonly memoryManagement?: ProfileMemoryManagement;
  readonly initialStep?: "tools" | "file-input";
  readonly toolConnection?: RemoteTarget;
  readonly reviewPermissionsAfterSave?: boolean;
}) {
  const [name, setName] = createSignal(
    props.preset?.displayName ?? props.draftName ?? "",
  );
  const [toolReadError, setToolReadError] = createSignal<string>();
  const setupFileInput = props.initialStep === "file-input" && props.preset?.executionProfile === TEXT_FUNCTION_TOOLS;
  const [step, setStep] = createSignal<string>(setupFileInput ? "model" : props.initialStep === "tools" ? "tools" : "basics");
  const [fullEditor, setFullEditor] = createSignal(false);
  const connectionToolsOnly = () => !!props.preset && !!props.toolConnection && props.initialStep === "tools" && !fullEditor();
  const [nativeTools, setNativeTools] = createSignal(nativeToolBindings(props.preset));
  const [nativeBusy, setNativeBusy] = createSignal(false);
  const [nativeWorking, setNativeWorking] = createSignal(false);
  const [modelCheckWorking, setModelCheckWorking] = createSignal(false);
  const [nativeIssue, setNativeIssue] = createSignal<{ message: string; open(): void }>();
  const nativeRequestBusy = nativeWorking;
  const savedMode = props.preset?.executionProfile;
  const [explicitMode, setExplicitMode] = createSignal<FunctionToolExecutionProfile | undefined>(
    setupFileInput ? OPTIONAL_CONTEXT_FUNCTION_TOOLS
      : savedMode && !defaultToolInputModes.includes(savedMode) ? savedMode : undefined,
  );
  const [modelStepVisited, setModelStepVisited] = createSignal(setupFileInput);
  const [agentId, setAgentId] = createSignal(
    props.preset?.agentProviderId ?? "",
  );
  const [compactionId, setCompactionId] = createSignal(props.preset?.compactionProviderId ?? "");
  const compactor = () => props.providers?.compactionProviders?.find(item => item.providerId === compactionId());
  const savedModelKey = props.preset ? modelIdentity(props.preset.modelProviderId, props.preset.modelId) : "";
  const [modelKey, setModelKey] = createSignal(savedModelKey);
  const [computerId, setComputerId] = createSignal(
    props.preset?.computerSelectionId ?? "",
  );
  const [memoryMode, setMemoryMode] = createSignal<"disabled" | "bound">(
    props.preset?.memoryMode ?? "disabled",
  );
  const [recallId, setRecallId] = createSignal(
    props.preset?.memoryRecallProviderId ?? "",
  );
  const [observeId, setObserveId] = createSignal(
    props.preset?.memoryObserveProviderId ?? "",
  );
  const [scope, setScope] = createSignal(props.preset?.memoryScopeId ?? "");
  const [compositionChoices, setCompositionChoices] = createSignal<readonly FunctionToolCompositionOptions[]>([]);
  const [options, setOptions] = createSignal<FunctionToolOptions>();
  const [selected, setSelected] = createSignal<readonly SelectedFunctionTool[]>(
    (props.preset?.functionToolBindings ?? []).map((option) => ({
      option,
      current: true,
    })),
  );
  const [catalogs, setCatalogs] = createSignal<
    readonly SelectedFunctionCatalog[]
  >([]);
  const [connectionLabels, setConnectionLabels] = createSignal<readonly FunctionToolConnectionLabel[]>([]);
  const [choicesLoading, setChoicesLoading] = createSignal(false);
  const [toolsLoading, setToolsLoading] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [catalogBusy, setCatalogBusy] = createSignal(false);
  const [uncertain, setUncertain] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [expires, setExpires] = createSignal(0);
  const [now, setNow] = createSignal(Date.now());
  const clock = window.setInterval(() => setNow(Date.now()), 1_000);
  let generation = 0;
  const repairTools = props.initialStep === "tools" && Boolean(props.toolConnection || props.preset?.functionToolBindings.length);
  const [appsOpen, setAppsOpen] = createSignal(repairTools);
  const [appsVisited, setAppsVisited] = createSignal(Boolean(props.toolConnection || props.preset?.functionToolBindings.length));
  let loadInitialTools = repairTools || setupFileInput;
  let disposed = false;
  let choicesRead: AbortController | undefined,
    toolsRead: AbortController | undefined,
    mutation: AbortController | undefined;

  const modesToRead = createMemo(() => {
    const explicit = explicitMode();
    if (explicit) return [explicit];
    if (modelStepVisited()) return defaultToolInputModes;
    return savedMode ? [savedMode] : [];
  });
  const preferredMode = () => explicitMode() ?? (
    props.preset && agentId() === props.preset.agentProviderId &&
    modelKey() === savedModelKey ? savedMode : undefined
  );
  const agentChoices = createMemo(() => new Map(compositionChoices().flatMap(group =>
    group.agentOptions.map(item => [item.providerId, item] as const))));
  const modelChoices = createMemo(() => new Map(compositionChoices().flatMap(group =>
    toolModelsForAgent(group, agentId()).map(item => [modelIdentity(item.providerId, item.modelId), item] as const))));
  // The picker can list both modes. Resolve the actual engine, model and computer from one Core response.
  const choices = createMemo(() => {
    const preferred = preferredMode();
    if (preferred) return compositionChoices().find(group => group.executionProfile === preferred);
    return compositionChoices().find(group => toolModelsForAgent(group, agentId()).some(
      item => modelIdentity(item.providerId, item.modelId) === modelKey()));
  });
  const profile = () => preferredMode() ?? choices()?.executionProfile ?? "";
  const agent = createMemo(() => {
    const group = choices();
    return group ? group.agentOptions.find(item => item.providerId === agentId()) : agentChoices().get(agentId());
  });
  const model = createMemo(() => {
    const group = choices();
    return group && toolModelsForAgent(group, agentId()).find(item => modelIdentity(item.providerId, item.modelId) === modelKey());
  });
  const inputDescription = () => {
    if (setupFileInput) {
      if (profile() === TEXT_FUNCTION_TOOLS) return "Choose Text and files to inspect local files.";
      if (choices() && !model()) return "Choose a compatible engine and model to enable file inspection.";
      return "You’ll review the selected file and the model that receives it.";
    }
    if (props.preset && profile() && profile() !== savedMode) return "Review this profile’s permissions after saving.";
  };
  const computer = createMemo(() =>
    choices()?.computerOptions.find(
      (item) => item.computerSelectionId === computerId(),
    ),
  );
  const recall = createMemo(() =>
    props.providers?.memoryRecallProviders.find(
      (item) => item.providerId === recallId(),
    ),
  );
  const observe = createMemo(() =>
    props.providers?.memoryObserveProviders.find(
      (item) => item.providerId === observeId(),
    ),
  );
  const memoryReady = createMemo(
    () =>
      memoryMode() === "disabled" ||
      (recall() !== undefined &&
        observe() !== undefined &&
        recall()!.providerPluginId === observe()!.providerPluginId &&
        scope().trim().length > 0),
  );
  const fresh = createMemo(() => options() !== undefined && now() < expires());
  const disabled = createMemo(
    () => !props.services?.profiles || busy() || uncertain(),
  );
  const canSave = createMemo(
    () =>
      !disabled() &&
      !error() &&
      !catalogBusy() &&
      !nativeBusy() &&
      !choicesLoading() &&
      !toolsLoading() &&
      name().trim().length > 0 &&
      name().trim().length <= 128 &&
      profile() !== "" &&
      !(setupFileInput && profile() === TEXT_FUNCTION_TOOLS) &&
      agent() !== undefined &&
      model() !== undefined &&
      compactor() !== undefined &&
      computer() !== undefined &&
      memoryReady() &&
      selected().every((item) => item.current),
  );
  createEffect(() => props.onBusyChange?.(busy() || catalogBusy() || nativeRequestBusy() || modelCheckWorking()));
  createEffect(() => {
    if (!catalogBusy()) return;
    toolsRead?.abort();
    toolsRead = undefined;
    setToolsLoading(false);
    setOptions(undefined);
    setExpires(0);
    setSelected((previous) =>
      previous.map((item) => ({ ...item, current: false })),
    );
  });

  createEffect(() => {
    const operations = props.services?.profiles;
    const modes = modesToRead();
    generation += 1;
    choicesRead?.abort();
    choicesRead = undefined;
    setCompositionChoices([]);
    setChoicesLoading(false);
    if (mutation) {
      mutation.abort();
      mutation = undefined;
      setBusy(false);
      setUncertain(true);
      setError(new FunctionToolProfileMutationError("outcome_unknown").message);
    }
    if (operations && modes.length) untrack(() => void loadChoices());
  });
  createEffect(() => {
    props.services?.profiles;
    profile();
    modelKey();
    catalogs();
    toolsRead?.abort();
    toolsRead = undefined;
    setOptions(undefined);
    setExpires(0);
    setToolsLoading(false);
    untrack(() =>
      setSelected((previous) =>
        previous.map((item) => ({ ...item, current: false })),
      ),
    );
  });
  createEffect(() => {
    if (!loadInitialTools || !model()) return;
    loadInitialTools = false;
    untrack(() => void loadTools());
  });
  onCleanup(() => {
    disposed = true;
    generation += 1;
    choicesRead?.abort();
    toolsRead?.abort();
    mutation?.abort();
    window.clearInterval(clock);
    props.onBusyChange?.(false);
  });

  async function loadChoices() {
    const operations = props.services?.profiles;
    const modes = modesToRead();
    if (!operations || !modes.length || busy()) return;
    const expected = generation;
    choicesRead?.abort();
    const active = (choicesRead = new AbortController());
    const timer = window.setTimeout(() => active.abort(), 8_000);
    setChoicesLoading(true);
    setCompositionChoices([]);
    setError(undefined);
    try {
      const result = await Promise.all(modes.map(executionProfile =>
        operations.listFunctionToolCompositionOptions({ executionProfile, signal: active.signal })));
      if (expected !== generation || choicesRead !== active) return;
      if (active.signal.aborted || result.some(group => group.hostGenerationId !== result[0]?.hostGenerationId))
        throw new Error("Compatible choices changed during the read.");
      setCompositionChoices(result);
    } catch {
      active.abort();
      if (expected === generation && choicesRead === active)
        setError(
          "Compatible providers and computers could not be read. Refresh choices to try again.",
        );
    } finally {
      window.clearTimeout(timer);
      if (choicesRead === active) {
        choicesRead = undefined;
        setChoicesLoading(false);
      }
    }
  }

  function connectionReady() {
    const included = catalogs();
    if (!included.length && !selected().length) return;
    queueMicrotask(() => { if (!disposed && catalogs() === included) void loadTools(); });
  }

  async function loadTools(forSave = false) {
    const operations = props.services?.profiles,
      currentModel = model(),
      kind = profile();
    if (
      !operations ||
      !currentModel ||
      !kind ||
      disabled() ||
      catalogBusy() ||
      toolsLoading()
    )
      return;
    const expected = generation;
    const included = catalogs().filter((catalog) => !forSave || selected().some((item) =>
      item.option.sourceClass === "remote_mcp" && item.option.sourceId === catalog.sourceId &&
      (item.option.connectionId === null || item.option.connectionId === catalog.connectionId)));
    toolsRead?.abort();
    const active = (toolsRead = new AbortController());
    const timer = window.setTimeout(() => active.abort(), 8_000);
    setToolsLoading(true);
    setError(undefined);
    setExpires(0);
    try {
      const result = await operations.listFunctionToolOptions({
        executionProfile: kind,
        modelProviderId: currentModel.providerId,
        modelId: currentModel.modelId,
        presetId: props.preset?.presetId,
        presetRevision: props.preset?.revision,
        remoteCatalogOperationIds: included.map((item) => item.operationId),
        signal: active.signal,
      });
      if (
        expected !== generation ||
        toolsRead !== active
      )
        return;
      if (active.signal.aborted) throw new Error("Tool check timed out.");
      if (
        result.options.some(
          (item) =>
            item.sourceClass === "remote_mcp" &&
            !included.some(
              (catalog) =>
                item.sourceId === catalog.sourceId &&
                item.connectionId === catalog.connectionId &&
                item.catalogOperationId === catalog.operationId,
            ),
        )
      )
        throw new Error("Catalog selection changed.");
      setOptions(result);
      setSelected((previous) => reconcileFunctionToolSelection(previous, result.options));
      setExpires(Date.now() + result.expiresInSeconds * 1_000);
      setNow(Date.now());
      return true;
    } catch (failure) {
      if (expected === generation && toolsRead === active) {
        const message = active.signal.aborted
          ? "Branespace took too long to check your selected tools. Try the check again."
          : failure instanceof FunctionToolOptionsReadError
            ? "A selected connection’s tool list has expired or changed. Open Tools & connections, load that connection’s tools, then review your selections."
            : "Branespace couldn’t check your selected tools. Try again, or open Tools & connections to check each connection’s tool list.";
        setToolReadError(message);
        setError(message);
      }
    } finally {
      window.clearTimeout(timer);
      if (toolsRead === active) {
        toolsRead = undefined;
        setToolsLoading(false);
      }
    }
  }

  async function save() {
    const operations = props.services?.profiles;
    if (!canSave() || !operations || !compactor()) return;
    if (!options() || Date.now() >= expires()) {
      if (!await loadTools(true)) return;
      if (!canSave()) {
        setStep("tools");
        setError("Some tools changed or are unavailable. Review the marked selections before saving.");
        return;
      }
    }
    if (!options() || Date.now() >= expires()) {
      setError("The tool list could not be validated. Refresh tools to try again.");
      return;
    }
    const expected = generation;
    const active = (mutation = new AbortController());
    const timer = window.setTimeout(() => active.abort(), 60_000);
    const input: FunctionToolProfileWrite = {
      displayName: name().trim(),
      executionProfile: profile() as FunctionToolExecutionProfile,
      agentProviderId: agent()!.providerId,
      agentProviderPluginId: agent()!.providerPluginId,
      modelProviderId: model()!.providerId,
      modelProviderPluginId: model()!.providerPluginId,
      modelId: model()!.modelId,
      compactionProviderId: compactor()!.providerId,
      compactionProviderPluginId: compactor()!.providerPluginId,
      computerResourceReference: computer()!.resourceReference,
      memoryMode: memoryMode(),
      memoryPluginId:
        memoryMode() === "bound" ? recall()!.providerPluginId : null,
      memoryRecallProviderId: memoryMode() === "bound" ? recallId() : null,
      memoryObserveProviderId: memoryMode() === "bound" ? observeId() : null,
      memoryScopeId: memoryMode() === "bound" ? scope().trim() : null,
      ...nativeTools(),
      snapshotId: options()!.snapshotId,
      bindingIds: selected().map((item) => item.option.bindingId),
      signal: active.signal,
    };
    setBusy(true);
    setError(undefined);
    try {
      const result = props.preset
        ? await operations.replaceFunctionToolProfile({
            ...input,
            presetId: props.preset.presetId,
            expectedRevision: props.preset.revision,
          })
        : await operations.createFunctionToolProfile(input);
      if (expected !== generation || mutation !== active) return;
      if (active.signal.aborted)
        throw new FunctionToolProfileMutationError("outcome_unknown");
      props.onSaved(result.preset);
    } catch (error) {
      if (expected !== generation || mutation !== active) return;
      const failure =
        error instanceof FunctionToolProfileMutationError
          ? error
          : new FunctionToolProfileMutationError("outcome_unknown");
      setError(failure.message);
      setUncertain(failure.outcome === "outcome_unknown");
      if (failure.outcome !== "outcome_unknown") setExpires(0);
    } finally {
      window.clearTimeout(timer);
      if (mutation === active) {
        mutation = undefined;
        setBusy(false);
      }
    }
  }

  const steps = () => [
    {
      id: "basics",
      title: "Purpose",
      description: "Name this profile and choose how the agent should work.",
      issue: !name().trim()
        ? "Give your profile a name to continue."
        : undefined,
    },
    {
      id: "model",
      title: setupFileInput ? "Enable file inspection" : "Agent & model",
      description: setupFileInput
        ? `Save “${props.preset!.displayName}” with Text and files, review its permissions, then retry your request.`
        : "Choose an engine and a model. Input support follows the model unless you choose a different setting.",
      issue:
        setupFileInput && profile() === TEXT_FUNCTION_TOOLS ? "Choose an input mode that accepts files to enable inspection."
        : !profile() || !agent() || !model() || !compactor()
          ? "Choose a compatible engine, model and context compaction provider."
          : undefined,
    },
    {
      id: "memory",
      title: "Memory",
      description:
        "Choose whether this profile shares learned memories or uses a separate collection.",
      issue: !memoryReady()
        ? "Choose a Memory provider and collection, or turn Memory off."
        : undefined,
    },
    {
      id: "computer",
      title: "Computer",
      description:
        "Select the computer used by this agent. The provider determines where work runs.",
      issue: !computer() ? "Choose an available computer." : undefined,
    },
    {
      id: "tools",
      title: "Tools & connections",
      description:
        "Add tools to this profile, or continue with them off.",
      issue:
        selected().some((item) => !item.current)
          ? "Load and review your selected tools, or remove tools you no longer need."
          : nativeIssue()?.message,
      issueAction: !nativeWorking() && nativeIssue() && !selected().some(item => !item.current)
        ? { label: "Review tool model", onClick: () => nativeIssue()?.open() } : undefined,
    },
    {
      id: "review",
      title: "Review",
      description:
        "Check the complete profile before saving. No agent starts when you finish.",
    },
  ];
  const visibleSteps = () => {
    const all = steps();
    if (connectionToolsOnly()) return [{
      ...all.find(item => item.id === "tools")!,
      title: `Tools for ${props.preset!.displayName}`,
      description: "Choose tools for this profile. You’ll review their permissions after saving.",
    }];
    if (setupFileInput) {
      const required = all.filter(item =>
        item.id === "model" || item.id === "review" || item.id === step() || item.issue);
      return required.map((item, index) => item.id === "model" && required[index + 1]?.id === "review"
        ? { ...item, nextAction: { label: "Review changes" } } : item);
    }
    return all;
  };
  return (
    <ProfileWizard
      class="function-tool-editor"
      steps={visibleSteps()}
      step={step()}
      onStep={(value) => {
        if (value === "model") setModelStepVisited(true);
        setStep(value);
        if (value === "tools" && appsVisited() && !options()) void loadTools();
      }}
      editing={!!props.preset}
      busy={busy() || catalogBusy() || nativeRequestBusy() || modelCheckWorking() || choicesLoading() || toolsLoading()}
      canFinish={canSave()}
      finishLabel={props.reviewPermissionsAfterSave ? "Save and review permissions" : undefined}
      onFinish={() => void save()}
      onCancel={props.onCancel}
      finishIssue={error() ? null : (connectionToolsOnly() && steps().find(item => item.id !== "tools" && item.issue)?.issue) ||
        "Load and review your selected tools, or remove tools you no longer need."}
      notices={
        <>
          <Show when={error()}>
            {(message) => <UiAlert severity="warning">
              <p>{message()}</p>
              <Show when={message() === toolReadError()}>
                <div class="function-tool-toolbar">
                  <Button variant="secondary" type="button" disabled={disabled() || catalogBusy() || toolsLoading()}
                    onClick={() => void loadTools(true)}>Retry tool check</Button>
                  <Show when={step() !== "tools"}>
                    <Button variant="secondary" type="button" disabled={disabled() || catalogBusy() || toolsLoading()}
                      onClick={() => setStep("tools")}>Review tools and connections</Button>
                  </Show>
                </div>
              </Show>
            </UiAlert>}
          </Show>

          <Show when={toolsLoading()}><p role="status">Checking your selected tools…</p></Show>
          <Show when={!props.services?.profiles}>
            <UiAlert severity="warning">
              Profile management is unavailable. Reconnect to Core before
              saving.
            </UiAlert>
          </Show>
          <Show when={uncertain()}>
            <Button variant="secondary"
              type="button"
              class="system-action"
              onClick={props.onInspectSaved}
            >
              Inspect saved profiles
            </Button>
          </Show>
        </>
      }
    >
      <section hidden={step() !== "basics"}>
        <ProfileBasicsFields
          name={name()}
          onName={(value) => {
            setName(value);
            props.onNameChange?.(value);
          }}
          family="function-tools"
          onFamily={!props.preset ? props.onSelectFamily : undefined}
          disabled={disabled() || catalogBusy()}
        />
      </section>
      <section hidden={step() !== "model"}>
        <div class="profile-editor-fields function-tool-editor__model-fields">
          <ProfileSelect label="Agent engine" ariaLabel="Agent provider" required value={agentId()} disabled={disabled() || catalogBusy() || choicesLoading()}
            options={[...(agentId() && !agentChoices().has(agentId()) ? [{ value: agentId(), label: `Unavailable · ${agentId()}`, disabled: true }] : []),
              ...Array.from(agentChoices().values(), item => ({ value: item.providerId, label: providerDisplayName(item.providerId, item.providerPluginId) }))]}
            onChange={setAgentId} />
          <ProfileModelCombobox label="Inference model" ariaLabel="Function-tool model" value={modelKey()} disallowEmptySelection disabled={disabled() || catalogBusy() || choicesLoading() || !agent()}
            options={[...(modelKey() && !modelChoices().has(modelKey()) ? [{ value: modelKey(), label: "Unavailable saved model", disabled: true }] : []),
              ...Array.from(modelChoices(), ([value, item]) => ({ value, label: `${providerDisplayName(item.providerId, item.providerPluginId)} (${item.modelId})` }))]}
            onChange={setModelKey} />
          <ProfileSelect label="Input support" ariaLabel="Function-tool input support" required value={profile()} disabled={disabled() || catalogBusy()}
            placeholder="Choose a model or set input support"
            description={inputDescription()}
            options={functionToolInputOptions(savedMode)}
            onChange={value => setExplicitMode(value as FunctionToolExecutionProfile)} />
          <ProfileSelect label="Context compaction" required value={compactionId()} disabled={disabled() || catalogBusy()}
            options={(props.providers?.compactionProviders ?? []).map(item => ({ value: item.providerId, label: providerDisplayName(item.providerId, item.providerPluginId) }))}
            onChange={setCompactionId} />
        </div>
        <ProfileFetchButton label="Refresh compatible choices" busy={choicesLoading()} disabled={disabled() || catalogBusy() || !modesToRead().length}
          onClick={() => void loadChoices()} />
        <Show when={step() === "model" && props.nativeToolOperations?.reviewFunctionModel && props.nativeToolOperations?.checkFunctionModel && props.providers?.modelProviders.length}>
          <FunctionModelCheck operations={props.nativeToolOperations!} providers={props.providers!.modelProviders} profile={profile()}
            modesForProvider={id => registeredToolModes(props.providers, compositionChoices()[0]?.hostGenerationId, agentId(), id)}
            disabled={disabled() || catalogBusy() || choicesLoading()} onWorking={setModelCheckWorking} onSupported={() => void loadChoices()} />
        </Show>
        <Show when={!setupFileInput}><p class="profile-wizard__hint">Remote models receive the context needed for your request. Manage saved provider credentials in Connections.</p></Show>
      </section>
      <section hidden={step() !== "memory"}>
        <ProfileMemoryFields
          providers={props.providers}
          management={props.memoryManagement}
          mode={memoryMode()}
          recallId={recallId()}
          observeId={observeId()}
          scope={scope()}
          disabled={disabled() || catalogBusy()}
          onMode={setMemoryMode}
          onProvider={(recall, observe) => {
            setRecallId(recall);
            setObserveId(observe);
          }}
          onScope={setScope}
        />
      </section>
      <section hidden={step() !== "computer"}>
        <ProfileSelect label="Computer resource" ariaLabel="Function-tool computer" required value={computerId()} disabled={disabled() || catalogBusy() || choicesLoading()}
          options={[...(computerId() && !computer() ? [{ value: computerId(), label: "Saved computer unavailable", disabled: true }] : []),
            ...(choices()?.computerOptions ?? []).map(item => ({ value: item.computerSelectionId, label: item.displayLabel }))]}
          onChange={setComputerId} />
        <Show when={model()}>
          {(item) => (
            <p class="system-muted">
              Model processing: {item().providerClass.replaceAll("_", " ")} ·
              Data transfer: {item().dataEgressClass.replaceAll("_", " ")}
            </p>
          )}
        </Show>
        <Show when={computer()}>
          {(item) => (
            <p class="system-muted">
              Computer: {item().targetKind.replaceAll("_", " ")} ·{" "}
              {item().trustClass.replaceAll("_", " ")} · Containment:{" "}
              {item().containment.replaceAll("_", " ")}
            </p>
          )}
        </Show>

        <p class="profile-wizard__hint">
          Computer access remains subject to your permissions. The trust and
          isolation shown above describe the selected provider.
        </p>
      </section>
      <section hidden={step() !== "tools"}>
        <Show when={step() === "tools" && choices() && !model() && modelKey() === savedModelKey &&
          agent()?.providerPluginId === props.preset?.agentProviderPluginId && props.nativeToolOperations?.reviewFunctionModel &&
          props.nativeToolOperations?.checkFunctionModel && props.providers?.modelProviders.find(item =>
            item.providerId === props.preset?.modelProviderId && item.providerPluginId === props.preset.modelProviderPluginId)}>
          {provider => <div class="profile-editor-fields__column">
            <p>Check tool support for <strong>{props.preset!.modelId}</strong> with “{functionToolInputLabel(profile())}” or choose another model in Agent &amp; model.</p>
            <FunctionModelCheck operations={props.nativeToolOperations!} providers={[provider()]} profile={profile()}
              selectedModel={{ providerId: provider().providerId, modelId: props.preset!.modelId }}
              modesForProvider={id => registeredToolModes(props.providers, choices()?.hostGenerationId, agentId(), id)}
              disabled={disabled() || catalogBusy() || choicesLoading()} onWorking={setModelCheckWorking} onSupported={() => void loadChoices()} />
          </div>}
        </Show>
        <div hidden={connectionToolsOnly() && !nativeBusy()}><NativeToolFields operations={props.nativeToolOperations} value={nativeTools()} disabled={disabled() || catalogBusy()}
          chatModel={model()} requireCurrentOptions={props.initialStep === "tools"} onWorking={setNativeWorking}
          onChange={setNativeTools} onBusy={setNativeBusy} onReviewIssue={setNativeIssue} /></div>
        <ProfileToolRow title="Tools from apps & connections" icon="link" summary={selected().map(item => item.option.publicName).join(", ") || "None selected"}
          action={appsOpen() ? "Close tools" : "Browse tools"} expanded={appsOpen()} disabled={disabled() || nativeRequestBusy() || catalogBusy() || toolsLoading()}
          onToggle={() => {
            setAppsVisited(true); setAppsOpen(!appsOpen());
          }}>
          <Show when={appsVisited()}>
        <FunctionToolCatalogPicker
          services={props.services}
          initialConnection={props.toolConnection}
          savedConnections={props.preset?.functionToolBindings.filter(item => item.sourceClass === "remote_mcp")}
          selectedTools={selected().filter(item => item.option.sourceClass === "remote_mcp").map(item => item.option)}
          selected={catalogs()}
          disabled={disabled()}
          onChange={setCatalogs}
          onBusyChange={setCatalogBusy}
          onReady={connectionReady}
          onConnectionLabelsChange={setConnectionLabels}
        />
        <FunctionToolSelectionFields
          options={options()}
          catalogs={catalogs()}
          connectionLabels={connectionLabels()}
          selected={selected()}
          fresh={fresh()}
          disabled={disabled() || catalogBusy()}
          canLoad={model() !== undefined}
          loading={toolsLoading()}
          onLoad={() => void loadTools()}
          onChange={(values) => { setSelected(values); setError(undefined); }}
        />
          </Show>
        </ProfileToolRow>
      </section>
      <section hidden={step() !== "review" && !connectionToolsOnly()}>
        <Show when={props.preset}>{saved => <FunctionToolChangeReview
          saved={saved().functionToolBindings} selected={selected()}
          connectionLabels={connectionLabels()} comparisonReady={fresh() && !toolsLoading() && !catalogBusy()}
        />}</Show>
        <Show when={!connectionToolsOnly()} fallback={
          <Button variant="quiet" type="button" disabled={disabled() || catalogBusy() || nativeRequestBusy()} onClick={() => {
            setFullEditor(true);
            setStep(steps().find(item => item.id !== "tools" && item.issue)?.id ?? "tools");
          }}>Edit full profile</Button>
        }><ProfileReview
          items={[
            { label: "Profile", value: name() },
            { label: "Run type", value: "Agent" },
            { label: "Input", value: functionToolInputLabel(profile()) },
            {
              label: "Agent",
              value: agent()
                ? providerDisplayName(
                    agent()!.providerId,
                    agent()!.providerPluginId,
                  )
                : "Not selected",
            },
            { label: "Model", value: model()?.modelId ?? "Not selected" },
            { label: "Context compaction", value: compactionId() || "Not selected" },
            { label: "Inference provider", value: model() ? providerDisplayName(model()!.providerId, model()!.providerPluginId) : "Not selected" },
            { label: "Image generation", value: nativeToolLabel(nativeTools(), "image") },
            { label: "Web search", value: nativeToolLabel(nativeTools(), "web") },
            {
              label: "Memory",
              value:
                memoryMode() === "bound" ? `Collection · ${scope()}` : "Off",
            },
            {
              label: "Computer",
              value: computer()?.displayLabel ?? "Not selected",
            },
            {
              label: "Tools",
              value:
                selected()
                  .map((item) => item.option.publicName)
                  .join(", ") || "No tools selected",
            },
          ]}
        />
        <p class="profile-wizard__hint">
          {props.reviewPermissionsAfterSave
            ? "Next, review and allow any permissions this saved profile needs. Saving does not grant access or send your draft."
            : "Choose this profile when starting a conversation run. Saving does not grant tool permissions or authorize tool arguments."}
        </p>
        <p class="system-muted">Current tool availability is checked when you save.</p>
        </Show>
      </section>
    </ProfileWizard>
  );
}

function modelIdentity(provider: string, model: string) {
  return JSON.stringify([provider, model]);
}
