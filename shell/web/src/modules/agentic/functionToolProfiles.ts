import type {
  FunctionToolConversationOperations,
  FunctionToolRunSelection,
} from "../../contracts/functionToolRuns";
import type { FunctionToolProfile } from "../../contracts/functionTools";
import { functionToolGrantReviewMatchesProfile } from "../../presenter/functionToolGrantReview";
import type { WorkspaceElements } from "./view";
import { FunctionToolReadRequestControls } from "./functionToolReadRequests";
import { FunctionToolConstructionControls } from "./functionToolConstruction";

/** Read-only readiness for the exact Profile and visible Run limits. */
export class FunctionToolProfileControls {
  readonly root = document.createElement("section");
  readonly #status = document.createElement("p");
  readonly #allowance = document.createElement("input");
  readonly #lifetime = document.createElement("input");
  readonly #refresh = document.createElement("button");
  readonly #reads: FunctionToolReadRequestControls;
  readonly #construction: FunctionToolConstructionControls;
  #profile: FunctionToolProfile | undefined;
  #request: AbortController | undefined;
  #refreshTask: Promise<void> | undefined;
  #refreshAgain = false;
  #revealDetails = false;
  #timer: ReturnType<typeof setTimeout> | undefined;
  #revision = 0;
  #readyUntil = 0;
  #disposed = false;

  constructor(
    readonly operations: FunctionToolConversationOperations,
    readonly elements: WorkspaceElements,
    readonly changed: () => void,
  ) {
    this.#reads = new FunctionToolReadRequestControls(changed);
    this.#construction = new FunctionToolConstructionControls(changed);
    this.root.className = "agentic-function-profile";
    this.root.hidden = true;
    this.root.setAttribute("aria-label", "Tool Profile permissions");
    const guidance = document.createElement("p");
    guidance.textContent =
      "This Profile fixes its model and tools. Text messages are supported. Review missing permissions in System → Profiles using the same Run limits.";
    const fields = document.createElement("div");
    fields.className = "agentic-function-profile__limits";
    for (const [input, label, maximum, initial] of [
      [this.#allowance, "Computer action limit", 16, 16],
      [this.#lifetime, "Run lifetime (seconds)", 3600, 1800],
    ] as const) {
      const wrapper = document.createElement("label");
      wrapper.textContent = label;
      input.type = "number";
      input.min = "1";
      input.max = String(maximum);
      input.step = "1";
      input.value = String(initial);
      input.addEventListener("change", () => void this.refresh());
      input.addEventListener("input", () => {
        this.#readyUntil = 0;
        this.changed();
      });
      wrapper.append(input);
      fields.append(wrapper);
    }
    this.#status.setAttribute("role", "status");
    this.#refresh.type = "button";
    this.#refresh.className = "agentic-secondary-action";
    this.#refresh.textContent = "Refresh tool permissions";
    this.#refresh.addEventListener("click", () => void this.refresh());
    this.root.append(guidance, fields, this.#reads.root, this.#construction.root, this.#status, this.#refresh);
    elements.runDetailsBody.append(this.root);
  }

  get selection(): FunctionToolRunSelection | undefined {
    const selection = this.limitSelection;
    const readRequests = this.#reads.value;
    const responseOperators = this.#construction.value;
    if (!selection || !readRequests || responseOperators === undefined) return undefined;
    return { ...selection, ...(readRequests.length ? { readRequests } : {}),
      ...(responseOperators === null ? {} : { responseOperators }) };
  }

  private get limitSelection(): FunctionToolRunSelection | undefined {
    const profile = this.#profile;
    const allowance = this.#allowance.valueAsNumber,
      lifetime = this.#lifetime.valueAsNumber;
    if (
      !profile ||
      !Number.isInteger(allowance) ||
      allowance < 1 ||
      allowance > 16 ||
      !Number.isInteger(lifetime) ||
      lifetime < 1 ||
      lifetime > 3600
    )
      return undefined;
    return {
      presetId: profile.presetId,
      presetRevision: profile.revision,
      computerAllowance: allowance,
      delegationLifetimeSeconds: lifetime,
    };
  }
  get ready(): boolean {
    return this.selection !== undefined && performance.now() < this.#readyUntil;
  }

  async select(profile: FunctionToolProfile | undefined): Promise<void> {
    clearTimeout(this.#timer);
    this.#revision += 1;
    this.#readyUntil = 0;
    if (this.#profile?.presetId !== profile?.presetId || this.#profile?.revision !== profile?.revision) {
      this.#reads.update([]);
      this.#construction.clear();
    }
    this.#profile = profile;
    this.root.hidden = profile === undefined;
    if (!profile) {
      this.changed();
      return;
    }
    const e = this.elements;
    e.authorize.hidden = e.revoke.hidden = e.manageAuthority.hidden = true;
    e.authorityHeading.textContent = "Tool Profile permissions";
    e.authorityStatus.textContent = "";
    e.authorityGuidance.textContent = "";
    e.runDetails.hidden = false;
    e.model.replaceChildren(new Option(profile.modelId, profile.modelId));
    e.model.disabled = true;
    e.modelMessage.textContent =
      "Model and tools are fixed by this saved Profile.";
    await this.refresh();
  }

  refresh(revealDetails = true): Promise<void> {
    this.#readyUntil = 0;
    this.#revealDetails ||= revealDetails;
    if (this.#refreshTask) {
      this.#refreshAgain = true;
      this.changed();
      return this.#refreshTask;
    }
    this.#refreshTask = this.refreshInOrder();
    return this.#refreshTask;
  }

  private async refreshInOrder(): Promise<void> {
    try {
      do {
        this.#refreshAgain = false;
        const revealDetails = this.#revealDetails;
        this.#revealDetails = false;
        await this.refreshOnce(revealDetails);
      } while (this.#refreshAgain && !this.#disposed);
    } finally {
      this.#refreshTask = undefined;
    }
  }

  private async refreshOnce(revealDetails: boolean): Promise<void> {
    clearTimeout(this.#timer);
    this.#readyUntil = 0;
    const selection = this.limitSelection;
    const revision = ++this.#revision;
    if (this.#disposed || !this.#profile) return;
    this.changed();
    if (!selection) {
      this.#status.textContent =
        "Enter whole-number limits within the displayed bounds.";
      return;
    }
    if (this.#profile.availability === "unavailable") {
      this.#status.textContent =
        this.#profile.availabilityReason ??
        "This tool Profile is currently unavailable. Review it in System → Profiles.";
      return;
    }
    const request = new AbortController();
    this.#request = request;
    const deadline = setTimeout(() => request.abort(), 15_000);
    const started = performance.now();
    this.#refresh.disabled = true;
    this.#status.textContent = "Checking this Profile’s exact permissions…";
    this.elements.runDetailsSummary.textContent = "Checking tool permissions";
    try {
      const review = await this.operations.inspectFunctionToolGrants({
        presetId: selection.presetId,
        expectedRevision: selection.presetRevision,
        computerAllowance: selection.computerAllowance,
        delegationLifetimeSeconds: selection.delegationLifetimeSeconds,
        signal: request.signal,
      });
      if (
        revision !== this.#revision ||
        this.#disposed ||
        JSON.stringify(this.limitSelection) !== JSON.stringify(selection)
      )
        return;
      if (
        !functionToolGrantReviewMatchesProfile(
          review,
          this.#profile,
          selection.computerAllowance,
          selection.delegationLifetimeSeconds,
        )
      )
        throw new Error("Profile changed");
      const expiry = started + Math.min(review.expiresInSeconds, 60) * 1000;
      const delegated = new Set(review.requirements.filter((item) => item.role === "agent_use" && item.operationApprovalClass === "run_delegated").map((item) => item.toolBindingId));
      this.#reads.update(this.#profile.functionToolBindings.filter((tool) => delegated.has(tool.bindingId)));
      const missing = review.requirements.filter(
        (item) => item.grantStatus !== "active",
      ).length;
      if (missing === 0 && expiry > performance.now()) {
        this.#readyUntil = expiry;
        this.#status.textContent =
          "Exact permissions are active. The initial review shows Run limits; tool requests follow your saved approval choices.";
        this.elements.runDetailsSummary.textContent = "Tool permissions active";
        this.elements.egress.textContent =
          "Data use: conversation, tool definitions and results go to the saved model; each tool’s destination is reviewed before execution.";
        this.#timer = setTimeout(
          () => void this.refresh(false),
          Math.max(1, expiry - performance.now() - 5000),
        );
      } else {
        this.#status.textContent = `${missing || "Some"} required permission${missing === 1 ? " needs" : "s need"} review in System → Profiles. Then refresh here.`;
        this.elements.runDetailsSummary.textContent =
          "Tool permissions need review";
        if (revealDetails) this.elements.runDetails.open = true;
      }
    } catch {
      if (revision === this.#revision && !this.#disposed) {
        this.#status.textContent =
          "Permissions could not be checked. Refresh, or review this Profile in System → Profiles.";
        this.elements.runDetailsSummary.textContent =
          "Tool permissions unavailable";
        if (revealDetails) this.elements.runDetails.open = true;
      }
    } finally {
      clearTimeout(deadline);
      if (revision === this.#revision && !this.#disposed) {
        this.#refresh.disabled = false;
        this.#request = undefined;
        this.changed();
      }
    }
  }

  dispose(): void {
    this.#disposed = true;
    this.#revision += 1;
    this.#request?.abort();
    clearTimeout(this.#timer);
    this.#readyUntil = 0;
    this.root.remove();
  }
}

export async function listConversationFunctionToolProfiles(
  operations: FunctionToolConversationOperations,
  signal: AbortSignal,
): Promise<readonly FunctionToolProfile[]> {
  const profiles: FunctionToolProfile[] = [];
  let afterPresetId: string | undefined;
  for (let page = 0; page < 20; page += 1) {
    const result = await operations.listFunctionToolProfiles({
      signal,
      limit: 50,
      afterPresetId,
    });
    profiles.push(
      ...result.presets.filter((profile) => profile.status === "active"),
    );
    if (result.nextAfterPresetId === null) return profiles;
    if (
      afterPresetId !== undefined &&
      result.nextAfterPresetId <= afterPresetId
    )
      break;
    afterPresetId = result.nextAfterPresetId;
  }
  throw new Error("Tool Profile list exceeds the conversation view bound.");
}
