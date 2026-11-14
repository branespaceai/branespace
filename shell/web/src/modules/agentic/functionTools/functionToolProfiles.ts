import type {
  FunctionToolConversationOperations,
  FunctionToolRunSelection,
} from "../../../contracts/functionTools/functionToolRuns";
import type { FunctionToolProfile } from "../../../contracts/functionTools/functionTools";
import type { RunRequestControls } from "../../../contracts/agents/runRequestControls";
import type { OpenFunctionToolProfileDetails } from "../../../contracts/functionTools/profileNavigation";
import { functionToolGrantReviewMatchesProfile } from "../../../presenter/functionToolGrantReview";
import { FunctionToolCatalogReadinessError, FunctionToolProfileToolsChangedError, type FunctionToolGrantReview } from "../../../contracts/functionTools/functionToolGrants";
import type { WorkspaceElements } from "../workspace/view";
import { FunctionToolReadRequestControls } from "./functionToolReadRequests";

export interface FunctionToolProfileControlOptions {
  readonly getRunControls?: () => RunRequestControls | undefined;
  readonly onOpenProfileDetails?: OpenFunctionToolProfileDetails;
  readonly onOpenRunControls?: () => void;
}

/** Read-only readiness for the exact Profile and saved Run controls. */
export class FunctionToolProfileControls {
  readonly root = document.createElement("section");
  readonly #status = document.createElement("p");
  readonly #review = document.createElement("button");
  readonly #refresh = document.createElement("button");
  readonly #settings = document.createElement("button");
  readonly #reads: FunctionToolReadRequestControls;
  #profile: FunctionToolProfile | undefined;
  #grantReview: FunctionToolGrantReview | undefined;
  #request: AbortController | undefined;
  #refreshTask: Promise<void> | undefined;
  #refreshAgain = false;
  #revealDetails = false;
  #revision = 0;
  #readyUntil = 0;
  #disposed = false;
  #preparing = false;
  #refreshAfterPrepare = false;
  #readLane = 0;
  #missingUntil = 0;
  #missingSelection: string | undefined;
  #readyControls: string | undefined;
  #detailsSequence = 0;
  #missingCount = 0;
  #failure: { message: string; unknown: boolean; toolsChanged?: boolean; catalogTarget?: FunctionToolCatalogReadinessError["target"]; controls: string | undefined } | undefined;

  constructor(
    readonly operations: FunctionToolConversationOperations,
    readonly elements: WorkspaceElements,
    readonly changed: () => void,
    readonly options: FunctionToolProfileControlOptions = {},
  ) {
    this.#reads = new FunctionToolReadRequestControls(() => {
      this.presentAttention();
      changed();
    });
    this.root.className = "agentic-function-profile";
    this.root.hidden = true;
    this.root.setAttribute("aria-label", "Tool Profile permissions");
    this.#status.setAttribute("role", "status");
    this.#status.textContent = "Tool permissions have not been checked.";
    this.#review.type = "button";
    this.#review.className = "br-button agentic-secondary-action agentic-function-profile__review";
    this.#review.textContent = "Review permissions";
    this.#review.hidden = true;
    this.#review.addEventListener("click", () => void this.openProfileDetails());
    this.#refresh.type = "button";
    this.#refresh.className = "br-button agentic-secondary-action";
    this.#refresh.textContent = "Try again";
    this.#refresh.hidden = true;
    this.#refresh.addEventListener("click", () => void this.refreshTools());
    const actions = document.createElement("div");
    actions.className = "agentic-function-profile__actions";
    actions.append(this.#review, this.#refresh);
    if (options.onOpenRunControls) {
      this.#settings.type = "button";
      this.#settings.className = "br-button agentic-secondary-action";
      this.#settings.textContent = "Run controls";
      this.#settings.hidden = true;
      this.#settings.addEventListener("click", options.onOpenRunControls);
      actions.append(this.#settings);
    }
    this.root.append(this.#status, actions, this.#reads.root);
    elements.runDetailsBody.append(this.root);
  }

  /** The saved profile the composer binds, for read-only presentation. */
  get profile(): FunctionToolProfile | undefined { return this.#profile; }

  /** Core's latest grant review of exactly that profile revision; forgotten once the profile or its tools change. */
  get grantReview(): FunctionToolGrantReview | undefined { return this.#grantReview; }

  get selection(): FunctionToolRunSelection | undefined {
    const selection = this.limitSelection;
    const readRequests = this.#reads.value;
    const responseOperators = this.runControls?.responseOperators;
    if (!selection || !readRequests || responseOperators === undefined) return undefined;
    return { ...selection, ...(readRequests.length ? { readRequests } : {}),
      ...(responseOperators === null ? {} : { responseOperators: [...responseOperators] }) };
  }

  private async openProfileDetails(): Promise<void> {
    const open = this.options.onOpenProfileDetails;
    const selection = this.limitSelection;
    if (!open || !selection || this.#preparing || this.#disposed) return;
    const sequence = ++this.#detailsSequence;
    const revision = this.#revision;
    const profile = this.#profile;
    const controls = JSON.stringify(this.runControls);
    // Read-argument fields may appear when an already pending permission GET
    // settles. They are not inputs to this profile/limits-only review request.
    const captured = JSON.stringify(selection);
    try {
      const outcome = await open({ presetId: selection.presetId, expectedRevision: selection.presetRevision,
        computerAllowance: selection.computerAllowance, delegationLifetimeSeconds: selection.delegationLifetimeSeconds,
        ...(this.#failure?.toolsChanged ? { mode: "tools" as const }
          : this.#failure?.catalogTarget ? { catalogTarget: this.#failure.catalogTarget } : {}) });
      if (outcome !== "closed" || sequence !== this.#detailsSequence || revision !== this.#revision ||
          this.#disposed || this.#preparing || this.#profile !== profile ||
          JSON.stringify(this.runControls) !== controls || JSON.stringify(this.limitSelection) !== captured) return;
      await this.refresh(false);
    } catch { /* A cancelled or unavailable dialog must not trigger a new request. */ }
  }

  private get runControls(): RunRequestControls | undefined {
    const controls = this.options.getRunControls?.();
    if (!controls || !Number.isSafeInteger(controls.computerAllowance) || controls.computerAllowance < 1 ||
        !Number.isSafeInteger(controls.delegationLifetimeSeconds) || controls.delegationLifetimeSeconds < 1 ||
        (controls.responseOperators !== null && (!Array.isArray(controls.responseOperators) || controls.responseOperators.length > 32 ||
          controls.responseOperators.some((id) => typeof id !== "string" || id.length < 1 || id.length > 255 || /[^A-Za-z0-9_.:-]/.test(id))))) return undefined;
    return { computerAllowance: controls.computerAllowance, delegationLifetimeSeconds: controls.delegationLifetimeSeconds,
      responseOperators: controls.responseOperators === null ? null : [...controls.responseOperators] };
  }

  private get limitSelection(): FunctionToolRunSelection | undefined {
    const profile = this.#profile;
    const controls = this.runControls;
    if (!profile || !controls) return undefined;
    return {
      presetId: profile.presetId,
      presetRevision: profile.revision,
      computerAllowance: controls.computerAllowance,
      delegationLifetimeSeconds: controls.delegationLifetimeSeconds,
    };
  }
  get ready(): boolean {
    // Expiry invalidates readiness locally. Only an explicit check renews it;
    // elapsed time must not restart permission or catalog requests.
    return this.selection !== undefined && performance.now() < this.#readyUntil &&
      this.#readyControls === JSON.stringify(this.runControls);
  }

  get canPrepareForRun(): boolean {
    return !this.#disposed && !this.#preparing && this.selection !== undefined &&
      !this.#failure?.toolsChanged &&
      !(this.#missingSelection === JSON.stringify(this.limitSelection) && performance.now() < this.#missingUntil);
  }

  private get hasCurrentMissingPermissions(): boolean {
    return this.#missingSelection === JSON.stringify(this.limitSelection) && performance.now() < this.#missingUntil;
  }

  /** Only an actionable problem or per-Run input editor belongs in the composer. */
  get requiresAttention(): boolean {
    return !this.#disposed && this.#profile !== undefined &&
      (!this.runControls || this.#profile.availability === "unavailable" || this.#failure !== undefined ||
        this.hasCurrentMissingPermissions || !this.#reads.root.hidden);
  }

  async select(profile: FunctionToolProfile | undefined): Promise<void> {
    this.#revision += 1;
    this.#readyUntil = 0;
    if (this.#preparing) this.#request?.abort();
    if (this.#profile?.presetId !== profile?.presetId || this.#profile?.revision !== profile?.revision) {
      this.#reads.update([]);
      this.#failure = undefined;
      this.#missingSelection = undefined;
      this.#grantReview = undefined;
    }
    this.#profile = profile;
    this.elements.runDetails.classList.remove("agentic-run-details--tool-ready");
    this.root.hidden = profile === undefined;
    this.elements.authorityHeading.parentElement!.hidden = profile !== undefined;
    this.elements.authorityGuidance.hidden = profile !== undefined;
    if (!profile) {
      this.changed();
      return;
    }
    const e = this.elements;
    e.authorize.hidden = e.revoke.hidden = e.manageAuthority.hidden = true;
    e.authorityHeading.textContent = "Tool Profile permissions";
    e.authorityStatus.textContent = "";
    e.authorityGuidance.textContent = "";
    this.presentAttention();
    e.modelMessage.textContent = "";
    delete e.modelMessage.dataset.visible;
    e.modelMessage.hidden = true;
    await this.refresh(false);
  }

  runControlsChanged(): Promise<void> {
    if (this.#disposed) return Promise.resolve();
    this.#revision += 1;
    this.#readyUntil = 0;
    if (this.#missingSelection !== JSON.stringify(this.limitSelection)) this.#missingSelection = undefined;
    if (!this.#failure?.toolsChanged && this.#failure?.controls !== JSON.stringify(this.runControls)) this.#failure = undefined;
    if (this.#preparing) this.#request?.abort();
    this.changed();
    return this.refresh(false);
  }

  refresh(revealDetails = true): Promise<void> {
    if (this.#preparing) {
      this.#refreshAfterPrepare = true;
      return Promise.resolve();
    }
    this.#readyUntil = 0;
    this.#revealDetails ||= revealDetails;
    if (this.#refreshTask) {
      this.#refreshAgain = true;
      this.changed();
      return this.#refreshTask;
    }
    const task = this.refreshInOrder(++this.#readLane);
    this.#refreshTask = task;
    const finished = () => { if (this.#refreshTask === task) this.#refreshTask = undefined; };
    void task.then(finished, finished);
    return task;
  }

  private async refreshInOrder(lane: number): Promise<void> {
    do {
      this.#refreshAgain = false;
      const revealDetails = this.#revealDetails;
      this.#revealDetails = false;
      await this.refreshOnce(revealDetails);
    } while (this.#refreshAgain && !this.#disposed && lane === this.#readLane);
  }

  private async refreshOnce(revealDetails: boolean): Promise<void> {
    this.#readyUntil = 0;
    const selection = this.limitSelection;
    const controls = JSON.stringify(this.runControls);
    const revision = ++this.#revision;
    if (this.#disposed || this.#preparing || !this.#profile) return;
    this.#review.disabled = !selection;
    this.presentAttention();
    this.changed();
    if (!selection) {
      this.#review.disabled = this.#refresh.disabled = true;
      return;
    }
    if (this.#profile.availability === "unavailable") {
      return;
    }
    const request = new AbortController();
    this.#request = request;
    const started = performance.now();
    this.#refresh.disabled = true;
    this.#review.disabled = false;
    try {
      const review = await waitForRequest(this.operations.inspectFunctionToolGrants({
        presetId: selection.presetId,
        expectedRevision: selection.presetRevision,
        computerAllowance: selection.computerAllowance,
        delegationLifetimeSeconds: selection.delegationLifetimeSeconds,
        signal: request.signal,
      }), request.signal);
      if (
        revision !== this.#revision ||
        this.#disposed ||
        JSON.stringify(this.runControls) !== controls ||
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
      this.applyReview(review, selection, started, revealDetails);
    } catch (error) {
      if (revision === this.#revision && !this.#disposed) {
        if (error instanceof FunctionToolProfileToolsChangedError) this.profileToolsChanged();
        else if (error instanceof FunctionToolCatalogReadinessError && error.state === "expired") {
          // Send already refreshes expired catalogs. This read adds no warning,
          // requests or readiness, and cannot replace an earlier actionable failure.
          this.presentAttention();
        }
        else if (revealDetails) this.showFailure("Permissions could not be checked. Refresh or review access before sending.", true);
        else this.presentAttention();
      }
    } finally {
      if (revision === this.#revision && !this.#disposed) {
        this.#refresh.disabled = false;
        this.#request = undefined;
        this.changed();
      }
    }
  }

  private applyReview(
    review: Awaited<ReturnType<FunctionToolConversationOperations["inspectFunctionToolGrants"]>>,
    selection: FunctionToolRunSelection,
    started: number,
    revealDetails: boolean,
    resolvesFailure = false,
  ): void {
    const expiry = started + Math.min(review.expiresInSeconds, 60) * 1000;
    this.#grantReview = review;
    const delegated = new Set(review.requirements.filter((item) => item.role === "agent_use" && item.operationApprovalClass === "run_delegated").map((item) => item.toolBindingId));
    this.#reads.update(this.#profile!.functionToolBindings.filter((tool) => delegated.has(tool.bindingId)));
    const missing = review.requirements.filter(
      (item) => item.grantStatus !== "active",
    ).length;
    this.#missingCount = missing;
    // A current permission observation can resolve a known read failure. It
    // cannot settle a catalog dispatch whose external outcome is still unknown.
    if (resolvesFailure || (!this.#failure?.unknown && expiry > performance.now())) this.#failure = undefined;
    if (missing === 0 && expiry > performance.now()) {
      this.#missingSelection = undefined;
      this.#readyUntil = expiry;
      this.#readyControls = JSON.stringify(this.runControls);
      this.presentAttention();
      this.elements.egress.textContent =
        "Data use: conversation, tool definitions and results go to the saved model; each tool’s destination is reviewed before execution.";
    } else {
      this.#missingSelection = missing ? JSON.stringify(selection) : undefined;
      this.#missingUntil = expiry;
      if (!missing && revealDetails) this.showFailure("Tool permissions could not be checked in time. Your message has not been sent.", true);
      else this.presentAttention();
    }
  }

  private presentAttention(): void {
    if (!this.#profile || this.#disposed) return;
    const settingsUnavailable = !this.runControls;
    const profileUnavailable = this.#profile.availability === "unavailable";
    const failure = !settingsUnavailable && !profileUnavailable ? this.#failure : undefined;
    const missing = !settingsUnavailable && !profileUnavailable && !failure && this.hasCurrentMissingPermissions;
    const inputsOnly = !settingsUnavailable && !profileUnavailable && !failure && !missing && !this.#reads.root.hidden;
    const missingInputs = inputsOnly && this.#reads.value === undefined;
    this.elements.runDetails.hidden = !this.requiresAttention;
    this.elements.runDetails.classList.toggle("agentic-run-details--tool-ready", inputsOnly && !missingInputs);
    this.#settings.hidden = !settingsUnavailable || !this.options.onOpenRunControls;
    this.#review.hidden = !this.options.onOpenProfileDetails || settingsUnavailable || !(profileUnavailable || missing || failure);
    this.#review.textContent = failure?.toolsChanged ? "Review profile tools" : failure?.catalogTarget ? "Open connection setup" : "Review permissions";
    this.#refresh.hidden = !failure || (!!failure.toolsChanged && !failure.unknown);
    this.#refresh.textContent = failure?.unknown ? "Check saved state" : "Try again";
    this.elements.runDetailsSummary.textContent = settingsUnavailable ? "Run controls unavailable"
      : profileUnavailable ? "Profile unavailable"
      : failure?.toolsChanged ? "Profile needs review"
      : failure ? "Tool access needs attention"
      : missing ? "Tool permissions need review"
      : missingInputs ? "Tool inputs needed" : inputsOnly ? "Tool inputs" : "";
    this.#status.textContent = settingsUnavailable ? "Run controls are unavailable. Open Run controls to check them."
      : profileUnavailable ? this.#profile.availabilityReason ?? "This profile is unavailable. Review its current settings."
      : failure ? failure.message
      : missing ? `${this.#missingCount} permission${this.#missingCount === 1 ? " needs" : "s need"} review.`
      : missingInputs ? "Enter the required tool inputs before sending." : "";
    this.#status.hidden = this.#status.textContent === "";
    if (!this.requiresAttention) this.elements.runDetails.open = false;
    else if (!inputsOnly || missingInputs) this.elements.runDetails.open = true;
  }

  async refreshTools(): Promise<void> {
    await this.prepare(false);
  }

  prepareForRun(signal?: AbortSignal): Promise<FunctionToolRunSelection | undefined> {
    return this.prepare(true, signal);
  }

  private async prepare(forRun: boolean, signal?: AbortSignal): Promise<FunctionToolRunSelection | undefined> {
    const profile = this.#profile;
    const selection = this.limitSelection;
    const captured = this.selection;
    const controls = JSON.stringify(this.runControls);
    if (this.#disposed || this.#preparing || !profile || !selection || this.#failure?.toolsChanged && !this.#failure.unknown ||
        (forRun && (!captured || this.hasCurrentMissingPermissions)) || signal?.aborted) return;
    const pendingReview = forRun ? this.#refreshTask : undefined;
    let revision = this.#revision;
    this.#preparing = true;
    const request = new AbortController();
    const abort = () => request.abort();
    signal?.addEventListener("abort", abort, { once: true });
    this.#review.disabled = this.#refresh.disabled = true;
    this.presentAttention();
    this.changed();
    const current = () => !this.#disposed && !request.signal.aborted && this.#revision === revision &&
      this.#profile === profile && JSON.stringify(this.limitSelection) === JSON.stringify(selection) &&
      JSON.stringify(this.runControls) === controls;
    try {
      // A profile selection may still be reading permissions when Send is
      // clicked. Let that exact read settle instead of discarding its result
      // and queueing another full preparation behind it.
      if (pendingReview) {
        // This preparation handles any needed follow-up for its captured
        // selection. An older queued refresh must not invalidate that selection.
        this.#refreshAgain = false;
        await waitForRequest(pendingReview, request.signal);
        if (!current() || this.#failure?.toolsChanged || this.hasCurrentMissingPermissions ||
            JSON.stringify(this.selection) !== JSON.stringify(captured)) return;
      }
      const reviewedUntil = forRun && this.ready && !this.#failure ? this.#readyUntil : 0;
      revision = ++this.#revision;
      this.#request?.abort();
      this.#readLane += 1;
      this.#refreshTask = undefined;
      this.#refreshAgain = false;
      this.#readyUntil = 0;
      this.#request = request;
      await waitForRequest(this.operations.refreshFunctionToolCatalogs({
        presetId: selection.presetId, expectedRevision: selection.presetRevision, signal: request.signal,
        ...(forRun && !this.#failure ? { reuseRecentReadiness: true } : {}),
      }), request.signal);
      if (!current()) return;
      // Core admission rejects changed definitions and enforces live grants.
      // A still-current composer observation needs no second permission GET.
      // Keep its original expiry; this is not a renewed permission observation.
      if (reviewedUntil > performance.now() && JSON.stringify(this.selection) === JSON.stringify(captured)) {
        this.#readyUntil = reviewedUntil;
        this.#readyControls = controls;
        this.presentAttention();
        return captured;
      }
      // A permission review is needed here only to discover finite typed-read
      // inputs. Core checks every live grant before starting the submitted Run;
      // another complete review would repeat that admission work. A Send is not
      // a new permission observation and must not extend the displayed expiry.
      if (forRun && profile.functionToolBindings.every((tool) =>
        tool.sourceClass === "remote_mcp" || tool.effectClass !== "read_only") &&
          this.#reads.root.hidden && JSON.stringify(this.selection) === JSON.stringify(captured)) {
        this.#failure = undefined;
        this.presentAttention();
        return captured;
      }
      const started = performance.now();
      const review = await waitForRequest(this.operations.inspectFunctionToolGrants({
        presetId: selection.presetId, expectedRevision: selection.presetRevision,
        computerAllowance: selection.computerAllowance, delegationLifetimeSeconds: selection.delegationLifetimeSeconds,
        signal: request.signal,
      }), request.signal);
      if (!current()) return;
      if (!functionToolGrantReviewMatchesProfile(review, profile, selection.computerAllowance, selection.delegationLifetimeSeconds))
        throw new Error("Profile changed");
      this.applyReview(review, selection, started, true, true);
      if (forRun && (!this.ready || JSON.stringify(this.selection) !== JSON.stringify(captured))) {
        if (!this.#reads.root.hidden) this.presentAttention();
        else if (this.ready || review.requirements.every((item) => item.grantStatus === "active"))
          this.showFailure("Review the required tool inputs before sending. Your message has not been sent.", true);
        return;
      }
      return forRun ? captured : this.selection;
    } catch (error) {
      if (revision === this.#revision && !this.#disposed) {
        if (error instanceof FunctionToolProfileToolsChangedError) this.profileToolsChanged();
        else this.showFailure(error instanceof FunctionToolCatalogReadinessError ? error.message
          : request.signal.aborted ? "Tool check interrupted. Your message has not been sent. Check the connection’s Tools setup before retrying."
          : "Tools and permissions could not be checked. Try again or review access before sending.", true,
          error instanceof FunctionToolCatalogReadinessError && error.state === "outcome_unknown",
          error instanceof FunctionToolCatalogReadinessError && error.state !== "catalog_caller_unavailable" ? error.target : undefined);
      }
      return;
    } finally {
      signal?.removeEventListener("abort", abort);
      this.#preparing = false;
      if (!this.#disposed) {
        this.#review.disabled = this.#refresh.disabled = !this.limitSelection;
        if (this.#request === request) this.#request = undefined;
        this.changed();
        if (this.#refreshAfterPrepare && this.#profile) {
          this.#refreshAfterPrepare = false;
          void this.refresh(false);
        }
      }
    }
  }

  profileToolsChanged(): void {
    if (this.#disposed || !this.#profile) return;
    const unknown = this.#failure?.unknown === true;
    this.#readyUntil = 0;
    this.#grantReview = undefined;
    this.#failure = {
      message: new FunctionToolProfileToolsChangedError().message + (unknown
        ? " The earlier tool refresh result is still unknown. Check its saved state before retrying." : ""),
      unknown, toolsChanged: true, controls: JSON.stringify(this.runControls),
    };
    this.presentAttention();
    this.changed();
  }

  private showFailure(message: string, revealDetails: boolean, unknown = false, catalogTarget?: FunctionToolCatalogReadinessError["target"]): void {
    this.#failure = { message, unknown, catalogTarget, controls: JSON.stringify(this.runControls) };
    this.presentAttention();
    if (revealDetails) this.elements.runDetails.open = true;
  }

  dispose(): void {
    this.#disposed = true;
    this.#revision += 1;
    this.#request?.abort();
    this.#readyUntil = 0;
    this.#grantReview = undefined;
    this.root.remove();
  }
}

function waitForRequest<T>(pending: Promise<T>, signal: AbortSignal): Promise<T> {
  return new Promise((resolve, reject) => {
    const abort = () => reject(new DOMException("Tool check cancelled.", "AbortError"));
    pending.then(resolve, reject).finally(() => signal.removeEventListener("abort", abort));
    if (signal.aborted) abort();
    else signal.addEventListener("abort", abort, { once: true });
  });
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
