import {
  For,
  Show,
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
  untrack,
} from "solid-js";
import type { AgenticProviderCatalog } from "../../../../contracts/agents/agentic";
import {
  CONTEXTUAL_FUNCTION_TOOLS,
  OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  TEXT_FUNCTION_TOOLS,
  FunctionToolProfileMutationError,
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
  ProfileFieldLabel,
  ProfileReview,
  type ProfileRunType,
} from "../configuration/ProfileWizard";
import {
  ProfileMemoryFields,
  type ProfileMemoryManagement,
} from "../configuration/ProfileMemoryFields";
import { providerDisplayName } from "../catalog/SystemProfilePresentation";
import { UiAlert, UiLoadingIndicator } from "../../../ui/UiPrimitives";

export function FunctionToolProfileEditor(props: {
  readonly preset?: FunctionToolProfile;
  readonly services: FunctionToolProfileServices | undefined;
  readonly providers: AgenticProviderCatalog | undefined;
  readonly onSaved: (profile: FunctionToolProfile) => void;
  readonly onInspectSaved: () => void;
  readonly onCancel: () => void;
  readonly onBusyChange?: (busy: boolean) => void;
  readonly onSelectFamily?: (family: ProfileRunType) => void;
  readonly draftName?: string;
  readonly onNameChange?: (value: string) => void;
  readonly memoryManagement?: ProfileMemoryManagement;
  readonly initialStep?: "tools";
}) {
  const [name, setName] = createSignal(
    props.preset?.displayName ?? props.draftName ?? "",
  );
  const [step, setStep] = createSignal<string>(props.initialStep ?? "basics");
  const [profile, setProfile] = createSignal<FunctionToolExecutionProfile | "">(
    props.preset?.executionProfile === CONTEXTUAL_FUNCTION_TOOLS
      ? OPTIONAL_CONTEXT_FUNCTION_TOOLS
      : props.preset?.executionProfile ?? "",
  );
  const [agentId, setAgentId] = createSignal(
    props.preset?.agentProviderId ?? "",
  );
  const [modelKey, setModelKey] = createSignal(
    props.preset
      ? modelIdentity(props.preset.modelProviderId, props.preset.modelId)
      : "",
  );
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
  const [choices, setChoices] = createSignal<FunctionToolCompositionOptions>();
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
  let loadInitialTools = props.initialStep === "tools";
  let disposed = false;
  let choicesRead: AbortController | undefined,
    toolsRead: AbortController | undefined,
    mutation: AbortController | undefined;

  const agent = createMemo(() =>
    choices()?.agentOptions.find((item) => item.providerId === agentId()),
  );
  const model = createMemo(() =>
    choices()?.modelOptions.find(
      (item) =>
        modelIdentity(item.providerId, item.modelId) === modelKey() &&
        item.providerPluginId !== agent()?.providerPluginId,
    ),
  );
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
      !choicesLoading() &&
      !toolsLoading() &&
      name().trim().length > 0 &&
      name().trim().length <= 128 &&
      profile() !== "" &&
      agent() !== undefined &&
      model() !== undefined &&
      computer() !== undefined &&
      memoryReady() &&
      selected().every((item) => item.current),
  );
  createEffect(() => props.onBusyChange?.(busy() || catalogBusy()));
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
    const kind = profile();
    generation += 1;
    choicesRead?.abort();
    choicesRead = undefined;
    setChoices(undefined);
    setChoicesLoading(false);
    if (mutation) {
      mutation.abort();
      mutation = undefined;
      setBusy(false);
      setUncertain(true);
      setError(new FunctionToolProfileMutationError("outcome_unknown").message);
    }
    if (operations && kind) untrack(() => void loadChoices());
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
    const operations = props.services?.profiles,
      kind = profile();
    if (!operations || !kind || busy()) return;
    const expected = generation;
    choicesRead?.abort();
    const active = (choicesRead = new AbortController());
    const timer = window.setTimeout(() => active.abort(), 8_000);
    setChoicesLoading(true);
    setChoices(undefined);
    setError(undefined);
    try {
      const result = await operations.listFunctionToolCompositionOptions({
        executionProfile: kind,
        signal: active.signal,
      });
      if (
        expected === generation &&
        choicesRead === active &&
        !active.signal.aborted
      )
        setChoices(result);
    } catch {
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
        toolsRead !== active ||
        active.signal.aborted
      )
        return;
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
    } catch {
      if (expected === generation && toolsRead === active)
        setError(
          "Tool options are unavailable. Check the selected model and catalogs, then load current options.",
        );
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
    if (!canSave() || !operations) return;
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
      computerResourceReference: computer()!.resourceReference,
      memoryMode: memoryMode(),
      memoryPluginId:
        memoryMode() === "bound" ? recall()!.providerPluginId : null,
      memoryRecallProviderId: memoryMode() === "bound" ? recallId() : null,
      memoryObserveProviderId: memoryMode() === "bound" ? observeId() : null,
      memoryScopeId: memoryMode() === "bound" ? scope().trim() : null,
      imageGenerationProviderId:
        props.preset?.imageGenerationProviderId ?? null,
      imageGenerationProviderPluginId:
        props.preset?.imageGenerationProviderPluginId ?? null,
      imageGenerationModelId: props.preset?.imageGenerationModelId ?? null,
      webSearchProviderId: props.preset?.webSearchProviderId ?? null,
      webSearchProviderPluginId:
        props.preset?.webSearchProviderPluginId ?? null,
      webSearchModelId: props.preset?.webSearchModelId ?? null,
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
      title: "Agent & model",
      description:
        "Choose the input this agent can use, its engine and a compatible model.",
      issue:
        !profile() || !agent() || !model()
          ? "Choose input support, an agent engine and a compatible model."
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
        "Select the integrations this agent may request. Each action still follows your permissions.",
      issue:
        selected().some((item) => !item.current)
          ? "Load and review your selected tools, or remove tools you no longer need."
          : undefined,
    },
    {
      id: "review",
      title: "Review",
      description:
        "Check the complete profile before saving. No agent starts when you finish.",
    },
  ];
  return (
    <ProfileWizard
      class="function-tool-editor"
      steps={steps()}
      step={step()}
      onStep={(value) => { setStep(value); if (value === "tools" && !options()) void loadTools(); }}
      editing={!!props.preset}
      busy={busy() || catalogBusy() || choicesLoading() || toolsLoading()}
      canFinish={canSave()}
      onFinish={() => void save()}
      onCancel={props.onCancel}
      finishIssue="Load and review your selected tools, or remove tools you no longer need."
      notices={
        <>
          {" "}
          <Show when={error()}>
            {(message) => <UiAlert severity="warning">{message()}</UiAlert>}
          </Show>
          <Show when={busy()}>
            <UiLoadingIndicator
              label="Saving function-tool profile…"
              variant="linear"
            />
          </Show>
          <Show when={!props.services?.profiles}>
            <UiAlert severity="warning">
              Profile management is unavailable. Reconnect to Core before
              saving.
            </UiAlert>
          </Show>
          <Show when={uncertain()}>
            <button
              type="button"
              class="system-action"
              onClick={props.onInspectSaved}
            >
              Inspect saved profiles
            </button>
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
        <fieldset
          class="profile-editor-fields"
          disabled={disabled() || catalogBusy()}
        >
          <label>
            <ProfileFieldLabel
              label="Input support"
              help="Text conversation uses messages. Files optional also lets the agent receive files you choose, and works without attachments. Only compatible engines and models are listed."
            />
            <select
              aria-label="Function-tool input support"
              value={profile()}
              onChange={(event) =>
                setProfile(
                  event.currentTarget.value as
                    | FunctionToolExecutionProfile
                    | "",
                )
              }
            >
              <option value="">Choose input support</option>
              <option value={TEXT_FUNCTION_TOOLS}>Text conversation</option>
              <option value={OPTIONAL_CONTEXT_FUNCTION_TOOLS}>
                Files optional
              </option>
            </select>
          </label>
          <Show when={props.preset?.executionProfile === CONTEXTUAL_FUNCTION_TOOLS && profile() === OPTIONAL_CONTEXT_FUNCTION_TOOLS}>
            <p class="system-muted">Saving this profile upgrades file support so attachments are optional.</p>
          </Show>
          <label>
            <ProfileFieldLabel
              label="Agent engine"
              help="The engine that coordinates the model and tool requests. It is independent of your model provider."
            />
            <select
              aria-label="Agent provider"
              value={agentId()}
              disabled={choicesLoading()}
              onChange={(event) => setAgentId(event.currentTarget.value)}
            >
              <option value="">Choose an Agent engine</option>
              <Show when={agentId() && !agent()}>
                <option value={agentId()}>Unavailable · {agentId()}</option>
              </Show>
              <For each={choices()?.agentOptions}>
                {(item) => (
                  <option
                    value={item.providerId}
                    selected={agentId() === item.providerId}
                  >
                    {providerDisplayName(
                      item.providerId,
                      item.providerPluginId,
                    )}
                  </option>
                )}
              </For>
            </select>
          </label>
          <label>
            <ProfileFieldLabel
              label="Inference model"
              help="A model compatible with the selected input and tool workflow. A remote model receives the context needed to perform your request."
            />
            <select
              aria-label="Function-tool model"
              value={modelKey()}
              disabled={choicesLoading() || !agent()}
              onChange={(event) => setModelKey(event.currentTarget.value)}
            >
              <option value="">Choose a compatible model</option>
              <Show when={modelKey() && !model()}>
                <option value={modelKey()}>Unavailable saved model</option>
              </Show>
              <For
                each={choices()?.modelOptions.filter(
                  (item) => item.providerPluginId !== agent()?.providerPluginId,
                )}
              >
                {(item) => (
                  <option
                    value={modelIdentity(item.providerId, item.modelId)}
                    selected={
                      modelKey() ===
                      modelIdentity(item.providerId, item.modelId)
                    }
                  >
                    {providerDisplayName(
                      item.providerId,
                      item.providerPluginId,
                    )}{" "}
                    · {item.modelId}
                  </option>
                )}
              </For>
            </select>
          </label>
        </fieldset>
        <button
          type="button"
          class="system-action system-action--quiet"
          disabled={
            disabled() || catalogBusy() || !profile() || choicesLoading()
          }
          onClick={() => void loadChoices()}
        >
          {choicesLoading()
            ? "Loading compatible choices…"
            : "Refresh compatible choices"}
        </button>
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
        <fieldset
          class="profile-editor-fields"
          disabled={disabled() || catalogBusy()}
        >
          <label>
            <ProfileFieldLabel
              label="Computer"
              help="The computer resource used by this profile. Selecting it does not grant unrestricted command or file access."
            />
            <select
              aria-label="Function-tool computer"
              value={computerId()}
              disabled={choicesLoading()}
              onChange={(event) => setComputerId(event.currentTarget.value)}
            >
              <option value="">Choose a computer</option>
              <Show when={computerId() && !computer()}>
                <option value={computerId()}>Saved computer unavailable</option>
              </Show>
              <For each={choices()?.computerOptions}>
                {(item) => (
                  <option
                    value={item.computerSelectionId}
                    selected={computerId() === item.computerSelectionId}
                  >
                    {item.displayLabel}
                  </option>
                )}
              </For>
            </select>
          </label>
        </fieldset>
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
        <Show
          when={
            props.preset?.imageGenerationProviderId ||
            props.preset?.webSearchProviderId
          }
        >
          <p class="system-callout">
            Saved native image and Web bindings are retained by this edit.
          </p>
        </Show>
        <FunctionToolCatalogPicker
          services={props.services}
          savedSourceIds={[...new Set(props.preset?.functionToolBindings.filter((item) => item.sourceClass === "remote_mcp").map((item) => item.sourceId) ?? [])]}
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
      </section>
      <section hidden={step() !== "review"}>
        <ProfileReview
          items={[
            { label: "Profile", value: name() },
            { label: "Run type", value: "Agent" },
            {
              label: "Input",
              value:
                profile() === TEXT_FUNCTION_TOOLS
                  ? "Text conversation"
                  : "Files optional",
            },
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
          Choose this profile when starting a conversation run. Saving does not
          grant tool permissions or authorize tool arguments.
        </p>
        <p class="system-muted">Current tool availability is checked when you save.</p>
      </section>
    </ProfileWizard>
  );
}

function modelIdentity(provider: string, model: string) {
  return JSON.stringify([provider, model]);
}
