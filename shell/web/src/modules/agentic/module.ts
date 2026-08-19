import type {
  Disposable,
  FrontendContributionModule,
  FrontendModuleRuntime,
  FrontendViewContext,
  FrontendViewController,
} from "../../composition/contracts";
import type {
  AgenticHostOperations,
  AgenticProviderCatalog,
  AgenticRuntimeOperations,
  AgenticViewOperations,
  DurableModelOnlyAgentRunCatalog,
  ModelOnlyAgentRunSubmission,
  ModelOptionCatalog,
} from "../../contracts/agentic";
import {
  AGENTIC_SPATIAL_EXTENSION_TARGET,
  type AgenticSpatialSurfaceV1,
  type SpatialSemanticItem,
} from "../../contracts/spatial";
import { ApiClientError } from "../../bridge/apiClient";
import {
  AGENTIC_FRONTEND_MODULE_ID,
  AGENTIC_WORKSPACE_CONTRIBUTION_ID,
} from "./descriptor";
import "./agentic.css";

const QUERY_DEADLINE_MS = 8_000;
const RUN_DEADLINE_MS = 120_000;

export interface AgenticModuleBindings {
  readonly runtime: AgenticRuntimeOperations;
  readonly commands: AgenticHostOperations | undefined;
}

export function createAgenticModule(
  bindings: AgenticModuleBindings,
): FrontendContributionModule {
  return {
    apiVersion: 1,
    activate(): FrontendModuleRuntime {
      let disposed = false;
      return {
        createView(contributionId, context) {
          if (
            disposed ||
            contributionId !== AGENTIC_WORKSPACE_CONTRIBUTION_ID
          ) {
            throw new Error("Agentic workspace contribution is unavailable.");
          }
          return new AgenticWorkspaceController(bindings, context);
        },
        dispose() {
          disposed = true;
        },
      };
    },
  };
}

interface WorkspaceElements {
  readonly root: HTMLElement;
  readonly reader: HTMLElement;
  readonly composer: HTMLElement;
  readonly spatialOutlet: HTMLElement;
  readonly status: HTMLElement;
  readonly providerMessage: HTMLElement;
  readonly agentProvider: HTMLSelectElement;
  readonly modelProvider: HTMLSelectElement;
  readonly model: HTMLSelectElement;
  readonly egress: HTMLElement;
  readonly goal: HTMLTextAreaElement;
  readonly run: HTMLButtonElement;
  readonly result: HTMLElement;
  readonly resultSection: HTMLElement;
  readonly resultFacts: HTMLElement;
  readonly history: HTMLElement;
  readonly historyStatus: HTMLElement;
  readonly refreshHistory: HTMLButtonElement;
  readonly form: HTMLFormElement;
}

class AgenticWorkspaceController implements FrontendViewController {
  readonly kind = "dom" as const;
  readonly #lifecycle = new AbortController();
  readonly #requests = new Set<AbortController>();
  readonly #operations: AgenticViewOperations | undefined;
  readonly #spatialListeners = new Set<() => void>();
  #elements: WorkspaceElements | undefined;
  #disposed = false;
  #providerSequence = 0;
  #modelSequence = 0;
  #historySequence = 0;
  #running = false;
  #uncertainLock = false;

  constructor(
    readonly bindings: AgenticModuleBindings,
    readonly context: FrontendViewContext,
  ) {
    this.#operations = bindings.commands?.bindAgenticView({
      moduleId: AGENTIC_FRONTEND_MODULE_ID,
      viewId: context.view.id,
    });
  }

  mount(container: HTMLElement): Disposable {
    if (this.#disposed || this.context.abortSignal.aborted) {
      throw new Error("Agentic workspace was closed before mount.");
    }
    const elements = buildWorkspace(this.context.view.id);
    this.#elements = elements;
    container.append(elements.root);
    this.context.extensions.createOutlet<AgenticSpatialSurfaceV1>({
      target: AGENTIC_SPATIAL_EXTENSION_TARGET,
      instanceId: "agentic-spatial-surface",
      container: elements.spatialOutlet,
      cardinality: "one",
      getSnapshot: () => this.spatialSurface(elements),
    });
    this.context.abortSignal.addEventListener(
      "abort",
      () => this.abortRequests(),
      { once: true, signal: this.#lifecycle.signal },
    );
    elements.modelProvider.addEventListener(
      "change",
      () => void this.refreshModels(),
      { signal: this.#lifecycle.signal },
    );
    elements.form.addEventListener(
      "submit",
      (event) => {
        event.preventDefault();
        void this.submit();
      },
      { signal: this.#lifecycle.signal },
    );
    elements.refreshHistory.addEventListener(
      "click",
      () => void this.refreshHistory(),
      { signal: this.#lifecycle.signal },
    );
    this.updateCommandAvailability();
    void this.refreshProviders();
    void this.refreshHistory();
    return { dispose: () => this.unmount() };
  }

  activate(): void {
    this.#elements?.root.removeAttribute("aria-hidden");
  }

  deactivate(): void {
    this.#elements?.root.setAttribute("aria-hidden", "true");
  }

  dispose(): void {
    if (this.#disposed) {
      return;
    }
    this.#disposed = true;
    this.unmount();
  }

  private unmount(): void {
    this.abortRequests();
    this.#lifecycle.abort();
    this.#spatialListeners.clear();
    this.#elements?.root.remove();
    this.#elements = undefined;
  }

  private abortRequests(): void {
    for (const request of this.#requests) {
      request.abort();
    }
    this.#requests.clear();
  }

  private request(deadlineMs: number): {
    signal: AbortSignal;
    finish(): void;
  } {
    const controller = new AbortController();
    this.#requests.add(controller);
    const timeout = window.setTimeout(() => controller.abort(), deadlineMs);
    const parentAbort = () => controller.abort();
    this.context.abortSignal.addEventListener("abort", parentAbort, { once: true });
    return {
      signal: controller.signal,
      finish: () => {
        window.clearTimeout(timeout);
        this.context.abortSignal.removeEventListener("abort", parentAbort);
        this.#requests.delete(controller);
      },
    };
  }

  private async refreshProviders(): Promise<void> {
    const elements = this.#elements;
    if (elements === undefined || this.#disposed) {
      return;
    }
    const sequence = ++this.#providerSequence;
    const request = this.request(QUERY_DEADLINE_MS);
    elements.providerMessage.textContent = "Reading active Core providers…";
    elements.status.textContent = "Connecting";
    try {
      const catalog = await this.bindings.runtime.listProviders({
        signal: request.signal,
      });
      if (sequence !== this.#providerSequence || this.#disposed) {
        return;
      }
      renderProviders(elements, catalog);
      elements.status.textContent = catalog.runtimeStarted ? "Core ready" : "Runtime stopped";
      elements.providerMessage.textContent = providerSummary(catalog);
      this.updateCommandAvailability();
      if (this.#operations !== undefined && elements.modelProvider.value) {
        await this.refreshModels();
      }
    } catch (error) {
      if (sequence === this.#providerSequence && !this.#disposed) {
        elements.status.textContent = "Core unavailable";
        elements.providerMessage.textContent = queryError(error);
        clearSelect(elements.agentProvider, "No agent provider");
        clearSelect(elements.modelProvider, "No model provider");
        clearSelect(elements.model, "No model available");
        this.updateCommandAvailability();
      }
    } finally {
      request.finish();
    }
  }

  private async refreshModels(): Promise<void> {
    const elements = this.#elements;
    const operations = this.#operations;
    if (
      elements === undefined ||
      operations === undefined ||
      !elements.modelProvider.value ||
      this.#disposed
    ) {
      return;
    }
    const sequence = ++this.#modelSequence;
    const providerId = elements.modelProvider.value;
    const request = this.request(QUERY_DEADLINE_MS);
    clearSelect(elements.model, "Reading models…");
    elements.egress.textContent = "Egress: checking";
    this.updateCommandAvailability();
    try {
      const catalog = await operations.listModelOptions(providerId, {
        signal: request.signal,
      });
      if (sequence !== this.#modelSequence || this.#disposed) {
        return;
      }
      renderModels(elements, catalog);
      this.updateCommandAvailability();
    } catch (error) {
      if (sequence === this.#modelSequence && !this.#disposed) {
        clearSelect(elements.model, "Models unavailable");
        elements.egress.textContent = queryError(error);
        this.updateCommandAvailability();
      }
    } finally {
      request.finish();
    }
  }

  private async submit(): Promise<void> {
    const elements = this.#elements;
    const operations = this.#operations;
    if (
      elements === undefined ||
      operations === undefined ||
      this.#running ||
      this.#uncertainLock
    ) {
      return;
    }
    const goal = elements.goal.value;
    if (
      !elements.agentProvider.value ||
      !elements.modelProvider.value ||
      !elements.model.value ||
      goal.trim().length === 0
    ) {
      renderNotice(elements.result, "Choose both providers, one available model, and a goal.", "error");
      return;
    }
    this.#running = true;
    this.updateCommandAvailability();
    elements.run.textContent = "Running in Core…";
    renderNotice(
      elements.result,
      "Core is admitting and executing this model-only Agent Run.",
      "working",
    );
    this.notifySpatialChange();
    clearNode(elements.resultFacts);
    const request = this.request(RUN_DEADLINE_MS);
    try {
      const submission = await operations.submitModelOnlyRun({
        intent: {
          agentProviderId: elements.agentProvider.value,
          modelProviderId: elements.modelProvider.value,
          modelId: elements.model.value,
          goal,
        },
        signal: request.signal,
      });
      if (this.#disposed) {
        return;
      }
      renderSubmission(elements, submission);
      this.notifySpatialChange();
      if (submission.state === "outcome_unknown") {
        this.#uncertainLock = true;
      } else {
        void this.refreshHistory();
      }
    } catch (error) {
      if (!this.#disposed) {
        renderNotice(elements.result, commandError(error), "error");
        this.notifySpatialChange();
      }
    } finally {
      request.finish();
      this.#running = false;
      if (this.#elements !== undefined) {
        this.#elements.run.textContent = this.#uncertainLock
          ? "Submission locked after uncertainty"
          : "Run in Core";
        this.updateCommandAvailability();
      }
    }
  }

  private async refreshHistory(): Promise<void> {
    const elements = this.#elements;
    const operations = this.#operations;
    if (elements === undefined || this.#disposed) {
      return;
    }
    if (operations === undefined) {
      elements.historyStatus.textContent =
        "Command authority is unavailable; durable Agent Run inspection is protected.";
      elements.refreshHistory.disabled = true;
      return;
    }
    const sequence = ++this.#historySequence;
    const request = this.request(QUERY_DEADLINE_MS);
    elements.refreshHistory.disabled = true;
    elements.historyStatus.textContent = "Reconstructing from Core events…";
    try {
      const catalog = await operations.listDurableModelOnlyRuns({
        signal: request.signal,
      });
      if (sequence !== this.#historySequence || this.#disposed) {
        return;
      }
      renderHistory(elements, catalog);
      this.notifySpatialChange();
    } catch (error) {
      if (sequence === this.#historySequence && !this.#disposed) {
        clearNode(elements.history);
        elements.historyStatus.textContent = queryError(error);
        this.notifySpatialChange();
      }
    } finally {
      request.finish();
      if (sequence === this.#historySequence && this.#elements !== undefined) {
        this.#elements.refreshHistory.disabled = false;
      }
    }
  }

  private updateCommandAvailability(): void {
    const elements = this.#elements;
    if (elements === undefined) {
      return;
    }
    const authorityAvailable = this.#operations !== undefined;
    elements.agentProvider.disabled = this.#running;
    elements.modelProvider.disabled = this.#running;
    elements.model.disabled = this.#running || !authorityAvailable;
    elements.goal.disabled =
      this.#running || !authorityAvailable || this.#uncertainLock;
    elements.run.disabled =
      this.#running ||
      !authorityAvailable ||
      this.#uncertainLock ||
      !elements.agentProvider.value ||
      !elements.modelProvider.value ||
      !elements.model.value;
  }

  private spatialSurface(elements: WorkspaceElements): AgenticSpatialSurfaceV1 {
    return {
      apiVersion: 1,
      viewId: this.context.view.id,
      readerRoot: elements.reader,
      composerRoot: elements.composer,
      getItems: () => collectSpatialItems(elements),
      subscribe: (listener) => {
        this.#spatialListeners.add(listener);
        return {
          dispose: () => {
            this.#spatialListeners.delete(listener);
          },
        };
      },
    };
  }

  private notifySpatialChange(): void {
    for (const listener of this.#spatialListeners) {
      try {
        listener();
      } catch {
        // A presentation enhancement cannot break the Agentic reader.
      }
    }
  }
}

function buildWorkspace(viewId: string): WorkspaceElements {
  const suffix = viewId.replace(/[^a-zA-Z0-9_-]/g, "-");
  const root = element("section", "agentic-workspace");
  root.setAttribute("aria-labelledby", `agentic-title-${suffix}`);

  const skip = element("a", "agentic-skip", "Skip to current result");
  skip.setAttribute("href", `#agentic-result-${suffix}`);
  root.append(skip);

  const header = element("header", "agentic-header");
  const heading = element("div", "agentic-header__copy");
  const eyebrow = element("p", "agentic-eyebrow", "Core-backed · model-only profile");
  const title = element("h2", "agentic-title", "Agentic Workspace");
  title.id = `agentic-title-${suffix}`;
  const subtitle = element(
    "p",
    "agentic-subtitle",
    "A real local Agent Run. Core owns admission, binding, execution, and durable lifecycle facts.",
  );
  heading.append(eyebrow, title, subtitle);
  const status = element("span", "agentic-status", "Starting");
  status.setAttribute("role", "status");
  header.append(heading, status);

  const layout = element("div", "agentic-layout");
  const reader = element("main", "agentic-reader");
  reader.setAttribute("aria-label", "Agent Run result and durable history");
  const resultSection = element("section", "agentic-card agentic-result-card");
  const resultHeading = element("div", "agentic-section-heading");
  resultHeading.append(
    element("h3", "", "Current result"),
    element("span", "agentic-transient-badge", "Transient content"),
  );
  const transient = element(
    "p",
    "agentic-transient-note",
    "Goal and model output are not retained by this profile and cannot be restored after reload.",
  );
  const result = element(
    "div",
    "agentic-result",
    "Submit a run to render its transient response here.",
  );
  result.id = `agentic-result-${suffix}`;
  result.tabIndex = -1;
  result.setAttribute("aria-live", "polite");
  const resultFacts = element("dl", "agentic-facts");
  resultSection.append(resultHeading, transient, result, resultFacts);

  const historySection = element("section", "agentic-card agentic-history-card");
  const historyHeading = element("div", "agentic-section-heading");
  const historyCopy = element("div");
  historyCopy.append(
    element("h3", "", "Durable runs"),
    element(
      "p",
      "agentic-section-copy",
      "Reload-safe lifecycle evidence reconstructed from Core events and inspection.",
    ),
  );
  const refreshHistory = button("Refresh history", "agentic-secondary-action");
  historyHeading.append(historyCopy, refreshHistory);
  const historyStatus = element("p", "agentic-history-status", "Waiting for Core…");
  historyStatus.setAttribute("role", "status");
  const history = element("div", "agentic-history");
  historySection.append(historyHeading, historyStatus, history);
  reader.append(resultSection, historySection);

  const composer = element("aside", "agentic-composer");
  composer.setAttribute("aria-label", "Compose one model-only Agent Run");
  const form = document.createElement("form");
  form.className = "agentic-form";
  form.append(
    element("p", "agentic-form__eyebrow", "Composition"),
    element("h3", "agentic-form__title", "Start a run"),
  );
  const providerMessage = element(
    "p",
    "agentic-provider-message",
    "Reading active Core providers…",
  );
  providerMessage.setAttribute("role", "status");
  form.append(providerMessage);
  const agentProvider = document.createElement("select");
  const modelProvider = document.createElement("select");
  const model = document.createElement("select");
  form.append(
    labeledControl(`agent-provider-${suffix}`, "Agent provider", agentProvider),
    labeledControl(`model-provider-${suffix}`, "Model provider", modelProvider),
    labeledControl(`model-${suffix}`, "Model", model),
  );
  const egress = element("p", "agentic-egress", "Egress: unavailable");
  form.append(egress);
  const goal = document.createElement("textarea");
  goal.rows = 7;
  goal.maxLength = 16_384;
  goal.placeholder = "Describe one bounded task for the active Agent and model.";
  form.append(labeledControl(`goal-${suffix}`, "Goal", goal));
  const guidance = element(
    "p",
    "agentic-guidance",
    "Provider visibility is advisory. Core may still deny or reject the exact composition.",
  );
  const run = button("Run in Core", "agentic-run-action");
  run.type = "submit";
  form.append(guidance, run);
  composer.append(form);

  layout.append(reader, composer);
  const spatialOutlet = element("div", "agentic-spatial-outlet");
  spatialOutlet.setAttribute("aria-label", "Optional spatial presentation");
  root.append(header, layout, spatialOutlet);
  return {
    root,
    reader,
    composer,
    spatialOutlet,
    status,
    providerMessage,
    agentProvider,
    modelProvider,
    model,
    egress,
    goal,
    run,
    result,
    resultSection,
    resultFacts,
    history,
    historyStatus,
    refreshHistory,
    form,
  };
}

function renderProviders(
  elements: WorkspaceElements,
  catalog: AgenticProviderCatalog,
): void {
  populateProviderSelect(
    elements.agentProvider,
    catalog.agentProviders,
    "No active agent provider",
  );
  populateProviderSelect(
    elements.modelProvider,
    catalog.modelProviders,
    "No active model provider",
  );
}

function populateProviderSelect(
  select: HTMLSelectElement,
  providers: AgenticProviderCatalog["agentProviders"],
  emptyLabel: string,
): void {
  const previous = select.value;
  clearNode(select);
  if (providers.length === 0) {
    select.append(option("", emptyLabel));
    return;
  }
  for (const provider of providers) {
    select.append(
      option(
        provider.providerId,
        `${provider.providerId} · ${provider.providerPluginId}`,
      ),
    );
  }
  if (providers.some((provider) => provider.providerId === previous)) {
    select.value = previous;
  }
}

function renderModels(
  elements: WorkspaceElements,
  catalog: ModelOptionCatalog,
): void {
  clearNode(elements.model);
  if (catalog.state !== "ready" || catalog.options.length === 0) {
    elements.model.append(option("", "No available model"));
  } else {
    for (const model of catalog.options) {
      const item = option(
        model.modelId,
        `${model.modelId} · ${model.availability}`,
      );
      item.disabled = model.availability !== "available";
      elements.model.append(item);
    }
    const firstAvailable = catalog.options.find(
      (model) => model.availability === "available",
    );
    elements.model.value = firstAvailable?.modelId ?? "";
  }
  elements.egress.textContent = `Egress: ${catalog.dataEgressClass ?? "not declared"} · provider ${catalog.providerClass ?? "unclassified"}`;
}

function renderSubmission(
  elements: WorkspaceElements,
  submission: ModelOnlyAgentRunSubmission,
): void {
  clearNode(elements.result);
  clearNode(elements.resultFacts);
  elements.result.dataset.spatialReady = "true";
  if (submission.state === "outcome_unknown") {
    const warning = element(
      "div",
      "agentic-outcome agentic-outcome--unknown",
      "Command outcome is unknown. This view will not retry or submit another effect. Refresh durable runs and inspect Core before deciding what to do next.",
    );
    warning.setAttribute("role", "alert");
    elements.result.append(warning);
      if (submission.result !== null) {
      elements.result.append(
        element("p", "agentic-reason", submission.result.resultReason),
      );
        renderResultFacts(elements.resultFacts, submission.result);
      }
      elements.result.focus();
      return;
  }
  const result = submission.result;
  const outcome = element(
    "div",
    `agentic-outcome agentic-outcome--${outcomeClass(result.resultState)}`,
  );
  outcome.append(
    element("strong", "", result.resultState),
    element("span", "", result.resultReason),
  );
  elements.result.append(outcome);
  if (result.output !== null && result.output.length > 0) {
    const output = element("div", "agentic-output");
    for (const block of result.output) {
      output.append(element("p", "", block));
    }
    elements.result.append(output);
  } else {
    elements.result.append(
      element(
        "p",
        "agentic-reason",
        "Core returned no transient output for this result state.",
      ),
    );
  }
  renderResultFacts(elements.resultFacts, result);
  elements.result.focus();
}

function renderResultFacts(
  target: HTMLElement,
  result: NonNullable<ModelOnlyAgentRunSubmission["result"]>,
): void {
  const facts: readonly [string, string | number | null][] = [
    ["Agent invocation", result.agentRunInvocationId],
    ["Job", result.jobId],
    ["Run", result.runId],
    ["Move", result.moveId],
    ["Child model invocation", result.childModelInvocationId],
    ["Outer trace event", result.traceEventId],
    ["Trace sequence", result.traceEventSequence],
  ];
  for (const [label, value] of facts) {
    if (value === null) {
      continue;
    }
    const row = element("div", "agentic-fact");
    row.append(element("dt", "", label), element("dd", "", String(value)));
    target.append(row);
  }
}

function renderHistory(
  elements: WorkspaceElements,
  catalog: DurableModelOnlyAgentRunCatalog,
): void {
  clearNode(elements.history);
  elements.historyStatus.textContent = catalog.historyTruncated
    ? `Showing a bounded history window through event ${catalog.scannedThroughSequence}; the event scan was truncated.`
    : `Lifecycle evidence restored through event ${catalog.scannedThroughSequence}. Request and output content were not retained.`;
  if (catalog.runs.length === 0) {
    elements.history.append(
      element("p", "agentic-empty", "No durable model-only Agent Runs found."),
    );
    return;
  }
  for (const run of catalog.runs) {
    const card = element("article", "agentic-history-item");
    card.dataset.spatialId = run.jobId;
    card.dataset.spatialTitle = `Agent Run · ${run.inspectionState}`;
    card.dataset.spatialSummary = boundedSpatialText(run.inspectionReason);
    const header = element("header", "agentic-history-item__header");
    const state = element(
      "span",
      `agentic-history-state agentic-history-state--${outcomeClass(run.inspectionState)}`,
      run.inspectionState,
    );
    const time = document.createElement("time");
    time.dateTime = run.createdAt;
    time.textContent = run.createdAt;
    header.append(state, time);
    const id = element("code", "agentic-history-id", run.jobId);
    const reason = element("p", "agentic-history-reason", run.inspectionReason);
    const lifecycle = element(
      "p",
      "agentic-history-lifecycle",
      `Job ${run.jobState ?? "unknown"} · Run ${run.runState ?? "unknown"} · Move ${run.moveState ?? "unknown"}`,
    );
    card.append(header, id, reason, lifecycle);
    elements.history.append(card);
  }
}

function providerSummary(catalog: AgenticProviderCatalog): string {
  const diagnostics = [catalog.lifecycleError, catalog.activationError].filter(
    (value): value is string => value !== null,
  );
  if (diagnostics.length > 0) {
    return `Core provider projection is degraded: ${diagnostics.join(" ")}`;
  }
  return `${catalog.agentProviders.length} agent provider${catalog.agentProviders.length === 1 ? "" : "s"} · ${catalog.modelProviders.length} model provider${catalog.modelProviders.length === 1 ? "" : "s"}. Runtime visibility does not guarantee admission.`;
}

function renderNotice(
  target: HTMLElement,
  message: string,
  state: "working" | "error",
): void {
  clearNode(target);
  const notice = element("p", `agentic-notice agentic-notice--${state}`, message);
  if (state === "error") {
    notice.setAttribute("role", "alert");
  }
  target.append(notice);
}

function queryError(error: unknown): string {
  if (error instanceof ApiClientError && error.status === 401) {
    return "Command authority was invalidated. Relaunch the Shell from Core.";
  }
  if (error instanceof ApiClientError && error.kind === "aborted") {
    return "The bounded Core query was cancelled or timed out.";
  }
  return "The Core projection is unavailable or invalid.";
}

function commandError(error: unknown): string {
  if (error instanceof ApiClientError && error.status === 401) {
    return "Command authority was invalidated before a usable response. Relaunch from Core.";
  }
  if (error instanceof ApiClientError && error.status !== undefined) {
    return `Core rejected the command before a usable result (HTTP ${error.status}).`;
  }
  return "Core rejected the command before dispatch.";
}

function outcomeClass(state: string): string {
  if (state === "completed" || state === "duplicate_completed") {
    return "completed";
  }
  if (state === "outcome_unknown" || state === "interrupted") {
    return "unknown";
  }
  if (state === "running" || state === "duplicate_in_progress") {
    return "running";
  }
  return "failed";
}

function labeledControl(
  id: string,
  text: string,
  control: HTMLSelectElement | HTMLTextAreaElement,
): HTMLLabelElement {
  const label = document.createElement("label");
  label.className = "agentic-field";
  label.htmlFor = id;
  control.id = id;
  control.className = "agentic-control";
  label.append(element("span", "agentic-field__label", text), control);
  return label;
}

function clearSelect(select: HTMLSelectElement, label: string): void {
  clearNode(select);
  select.append(option("", label));
}

function option(value: string, label: string): HTMLOptionElement {
  const item = document.createElement("option");
  item.value = value;
  item.textContent = label;
  return item;
}

function button(label: string, className: string): HTMLButtonElement {
  const value = document.createElement("button");
  value.type = "button";
  value.className = className;
  value.textContent = label;
  return value;
}

function element<K extends keyof HTMLElementTagNameMap>(
  name: K,
  className = "",
  text?: string,
): HTMLElementTagNameMap[K] {
  const value = document.createElement(name);
  value.className = className;
  if (text !== undefined) {
    value.textContent = text;
  }
  return value;
}

function clearNode(node: Node): void {
  while (node.firstChild !== null) {
    node.removeChild(node.firstChild);
  }
}

function collectSpatialItems(
  elements: WorkspaceElements,
): readonly SpatialSemanticItem[] {
  const items: SpatialSemanticItem[] = [];
  if (elements.result.dataset.spatialReady === "true") {
    items.push({
      id: "current-agent-run-result",
      type: "agent.run.result",
      role: "assistant",
      title: "Current Agent Run",
      summary: boundedSpatialText(
        elements.result.textContent ?? "Current Agent Run result",
      ),
      element: elements.resultSection,
    });
  }
  for (const child of Array.from(elements.history.children).slice(0, 50)) {
    if (!(child instanceof HTMLElement)) {
      continue;
    }
    const id = child.dataset.spatialId;
    const title = child.dataset.spatialTitle;
    const summary = child.dataset.spatialSummary;
    if (id === undefined || title === undefined || summary === undefined) {
      continue;
    }
    items.push({
      id: `durable-agent-run:${id}`,
      type: "agent.run.lifecycle",
      role: "neutral",
      title,
      summary,
      element: child,
    });
  }
  return items;
}

function boundedSpatialText(value: string): string {
  const normalized = value.replace(/\s+/g, " ").trim();
  return normalized.length <= 280
    ? normalized
    : `${normalized.slice(0, 277)}…`;
}
