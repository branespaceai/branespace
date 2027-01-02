import { RoutingProfileSelection, routingSelectionValue } from "../routing/profiles";
import type { OpenRoutingProfileDetails } from "../../../contracts/routing/profileNavigation";
import type { AgentRunAuthorityGrantKind, AgenticViewOperations, AgentSessionTurn, ComputerShellReview, ModelOnlyRunAuthority, ModelOptionCatalog, ProviderAccountModel } from "../../../contracts/agents/agentic";
import type { RunRequestControls } from "../../../contracts/agents/runRequestControls";
import type { OpenFunctionToolProfileDetails } from "../../../contracts/functionTools/profileNavigation";
import type { SequentialCompositionPreset, WindowsShellProfile } from "../../../contracts/onboarding/onboarding";
import { FUNCTION_TOOL_FAMILY, UNIFIED_FUNCTION_TOOLS, type FunctionToolProfile } from "../../../contracts/functionTools/functionTools";
import { FunctionToolProfileControls, listConversationFunctionToolProfiles } from "../functionTools/functionToolProfiles";
import type { BoundedRequest } from "../lifecycle/requests";
import { setLoadingIndicator, type WorkspaceElements } from "../workspace/view";
import { agentSessionExecutionProfile, authorityInspectionRequiresProfileRepair, authorityIsActiveForExecutionProfile, authoritySelection, reviewedAuthoritySelection, renderAuthority, renderAuthorityError, renderAuthorityPending, renderAuthorityProfileRepairRequired, renderProviderAccountCatalog, isToolExecutionProfile } from "./presentation";
import { commandError, mutationOutcomeMayBeUnknown, queryError } from "../workspace/feedback";
import { type SelectableSequentialProfile, profileSupportsConversationRun, selectableSequentialProfiles, availableBasicDefault, matchesBasicDefault, renderPresetCatalog, renderSelectedProfile } from "./catalog";
import { BASIC_FAMILY, completeBasicAuthority, type BasicComposerPreset } from "./basicAuthority";

import { savedComposerProfile, saveComposerProfile } from "./preference";
import { failedNativeTools, nativeToolRecovery, type NativeTool } from "./nativeToolRecovery";

const QUERY_DEADLINE_MS = 8_000;
// Catalog reads include browser connection queuing and Core availability checks.
const PROFILE_CATALOG_DEADLINE_MS = 20_000;
const MODEL_CATALOG_DEADLINE_MS = 12_000;
// Full setup also passes the inference ID to locate its Agent. Keep deliberate Basic choices distinct.
const BASIC_PREFERENCE = "basic:";

type ProfileOperations = Pick<AgenticViewOperations,
  | "listSequentialCompositionPresets" | "listModelOnlyCompositionPresets" | "readChatOnlyPresetId" | "readComputerShellReview"
  | "listProviderAccountModels" | "listModelOptions" | "functionTools" | "readSavedNativeTools"
  | "inspectModelOnlyRunAuthority" | "grantModelOnlyRunAuthority"
  | "revokeModelOnlyRunAuthority" | "routing"
>;

export type FunctionToolProfileReadiness = Pick<FunctionToolProfileControls,
  "selection" | "canPrepareForRun" | "requiresAttention" | "prepareForRun" | "profileToolsChanged" |
  "profile" | "grantReview"
>;

export interface ProfileSelectionOptions {
  readonly appDocument?: AbortSignal;
  readonly operations: ProfileOperations | undefined;
  readonly request: (deadlineMs: number) => BoundedRequest;
  readonly isActive: () => boolean;
  readonly isRunning: () => boolean;
  readonly isUncertain: () => boolean;
  readonly hasActiveTurn: () => boolean;
  readonly canQueuePrompt?: () => boolean;
  readonly attachmentCount: () => number;
  readonly abortControlsCheck: () => void;
  readonly onChange: () => void;
  readonly onAuthorityChanged?: () => void;
  readonly onLoaded: () => void;
  readonly getRunControls?: () => RunRequestControls | undefined;
  readonly onOpenProfileDetails?: OpenFunctionToolProfileDetails;
  readonly onOpenRoutingProfileDetails?: OpenRoutingProfileDetails;
  readonly onOpenRunControls?: () => void;
  readonly onReviewWindowsShell?: (profile: WindowsShellProfile) => void;
}

/** Owns saved Profile selection, exact model checks, and its authorization state. */
export class ProfileSelectionController {
  readonly #operations: ProfileOperations | undefined;
  readonly routing: RoutingProfileSelection;
  #elements: WorkspaceElements | undefined;
  #profileChoices: readonly SelectableSequentialProfile[] = [];
  #selectedProfile: SelectableSequentialProfile | undefined;
  #functionToolProfiles: FunctionToolProfileControls | undefined;
  #selectedModelId: string | undefined;
  #authority: ModelOnlyRunAuthority | undefined;
  #authorityProfileRepairRequired = false;
  #disposed = false;
  #presetSequence = 0;
  #modelSequence = 0;
  #authoritySequence = 0;
  #shellReadSequence = 0;
  #authorityRefreshDeferred = false;
  #authorityResponseUncertain = false;
  #profileLoadingSequence = 0;
  #profileLoading: "selection" | "authority" | undefined = "selection";
  #profileRefreshRequested = true;
  #requestedPreferredPresetId: string | undefined;
  #authorityChanging = false;
  #shellState: ComputerShellReview | "unknown" = "not_required";
  #basicDefault?: SelectableSequentialProfile;
  #toolReview?: { key: string; request: BoundedRequest };

  constructor(readonly options: ProfileSelectionOptions) {
    this.#operations = options.operations;
    this.routing = new RoutingProfileSelection({ operations: options.operations?.routing?.profiles, request: options.request,
      getElements: () => this.#elements, onChange: options.onChange, openDetails: options.onOpenRoutingProfileDetails,
      reloadProfiles: value => this.refreshPresets(value) });
  }

  mount(elements: WorkspaceElements): void {
    this.#elements = elements;
    if (this.#operations?.functionTools) {
      this.#functionToolProfiles = new FunctionToolProfileControls(
        this.#operations.functionTools, elements, this.options.onChange,
        {
          ...(this.options.getRunControls ? { getRunControls: this.options.getRunControls } : {}),
          onOpenProfileDetails: this.options.onOpenProfileDetails,
          onOpenRunControls: this.options.onOpenRunControls,
        },
      );
    }
  }

  get selectedProfile(): SelectableSequentialProfile | undefined { return this.#selectedProfile; }
  get selectedModelId(): string | undefined { return this.#selectedModelId; }
  get authority(): ModelOnlyRunAuthority | undefined { return this.#authority; }
  get authorityProfileRepairRequired(): boolean { return this.#authorityProfileRepairRequired; }
  get loading(): boolean { return this.#profileLoading !== undefined; }
  get selectingProfile(): boolean { return this.#profileLoading === "selection"; }
  get authorityChanging(): boolean { return this.#authorityChanging; }
  get shellReviewNeeded(): boolean { return this.#shellState !== "not_required" && this.#shellState !== "selected"; }
  get commandsOff(): boolean { return this.#shellState === "disabled"; }
  get toolProfiles(): FunctionToolProfileReadiness | undefined { return this.#functionToolProfiles; }

  requestRefresh(preferredPresetId?: string): void {
    this.#profileRefreshRequested = true;
    this.#requestedPreferredPresetId = preferredPresetId;
    this.startRequestedRefresh();
  }

  async retryProfiles(): Promise<void> {
    if (this.#disposed || this.#profileLoading || !this.options.isActive()) return;
    await this.refreshPresets(this.routing.value ?? this.#selectedProfile?.preset.presetId);
  }

  refreshDeferredAuthorityWhenIdle(): void {
    if (!this.#authorityRefreshDeferred || this.#disposed || !this.options.isActive() ||
        this.#profileLoading || this.#authorityChanging) return;
    // A non-queueable Run keeps its accepted context until completion.
    if (this.options.hasActiveTurn() && !this.options.canQueuePrompt?.()) return;
    this.#authorityRefreshDeferred = false;
    void this.refreshAuthority();
  }

  runControlsChanged(): void {
    void this.#functionToolProfiles?.runControlsChanged();
    this.options.onChange();
  }

  dispose(): void {
    this.#disposed = true;
    this.clearToolReview();
    this.routing.dispose();
    this.#functionToolProfiles?.dispose();
    this.#functionToolProfiles = undefined;
    this.#elements = undefined;
  }

  private beginProfileLoading(label: string, kind: "selection" | "authority" = "selection"): number {
    const sequence = ++this.#profileLoadingSequence;
    this.#profileLoading = kind;
    this.updateProfileLoading(sequence, label);
    this.options.onChange();
    return sequence;
  }

  startRequestedRefresh(): void {
    if (!this.#profileRefreshRequested) {
      this.refreshDeferredAuthorityWhenIdle();
      return;
    }
    if (
      !this.options.isActive() ||
      this.#elements === undefined ||
      this.#disposed
    ) {
      return;
    }
    const preferredPresetId = this.#requestedPreferredPresetId;
    this.#profileRefreshRequested = false;
    this.#requestedPreferredPresetId = undefined;
    void this.refreshPresets(preferredPresetId);
  }

  private updateProfileLoading(sequence: number, label: string): void {
    const elements = this.#elements;
    if (elements === undefined || sequence !== this.#profileLoadingSequence) {
      return;
    }
    setLoadingIndicator(elements.profileLoading, label, true);
    elements.profileLoadNotice.setLoading(true);
    elements.profileMessage.hidden = true;
    elements.form.setAttribute("aria-busy", "true");
  }

  private finishProfileLoading(sequence: number): void {
    const elements = this.#elements;
    if (elements === undefined || sequence !== this.#profileLoadingSequence) {
      return;
    }
    this.#profileLoading = undefined;
    elements.profileLoadNotice.setLoading(false);
    setLoadingIndicator(elements.profileLoading, "Loading profiles…", false);
    elements.profileMessage.hidden = !elements.profileMessage.textContent?.trim();
    elements.form.removeAttribute("aria-busy");
    this.refreshDeferredAuthorityWhenIdle();
    this.options.onChange();
    this.options.onLoaded();
  }

  private async refreshPresets(preferredPresetId?: string): Promise<void> {
    const elements = this.#elements;
    const operations = this.#operations;
    if (elements === undefined || this.#disposed) {
      return;
    }
    // An explicit refresh target or this view's selection takes precedence.
    // Only an unselected view inherits the browser's last deliberate choice.
    preferredPresetId ??= this.routing.value ?? this.#selectedProfile?.preset.presetId
      ?? savedComposerProfile();
    const restoreBasic = preferredPresetId?.startsWith(BASIC_PREFERENCE) ||
      (this.#selectedProfile?.preset.family === BASIC_FAMILY && this.#selectedProfile.preset.presetId === preferredPresetId);
    if (preferredPresetId?.startsWith(BASIC_PREFERENCE)) preferredPresetId = preferredPresetId.slice(BASIC_PREFERENCE.length);
    const loadingSequence = this.beginProfileLoading("Loading profiles…");
    if (operations === undefined) {
      elements.status.textContent = "Session unavailable";
      elements.profile.update([], "", "Trusted Shell session unavailable");
      renderSelectedProfile(elements, undefined);
      elements.profileMessage.textContent =
        "This page could not reattach its trusted Shell session. Relaunch the Shell from the current Core process.";
      this.finishProfileLoading(loadingSequence);
      return;
    }
    const sequence = ++this.#presetSequence;
    const request = this.options.request(PROFILE_CATALOG_DEADLINE_MS);
    elements.status.textContent = "Connecting";
    try {
      const appOpen = this.options.appDocument?.aborted === false;
      const listSequential = operations.listSequentialCompositionPresets;
      const sequentialRequest = appOpen ? Promise.resolve(null) : typeof listSequential === "function"
        ? listSequential({ signal: request.signal })
        : Promise.reject(new TypeError("Autonomous run profiles are unavailable."));
      const chatOnlyRequest = appOpen ? Promise.resolve(null) : operations.readChatOnlyPresetId?.({ signal: request.signal }) ?? Promise.resolve(null);
      let companions: ReturnType<ProfileOperations["listModelOnlyCompositionPresets"]> | undefined;
      const readCompanions = () => {
        if (request.signal.aborted || this.#disposed || sequence !== this.#presetSequence) return null;
        if (!companions) {
          // Start the companion's deadline when the first profile source actually needs it.
          const companionRequest = this.options.request(PROFILE_CATALOG_DEADLINE_MS);
          companions = operations.listModelOnlyCompositionPresets({ signal: companionRequest.signal })
            .finally(() => companionRequest.finish());
        }
        return companions;
      };
      const modelRequest = Promise.all([
        sequentialRequest.then(catalog => catalog?.presets.length ? readCompanions() : null, () => null),
        chatOnlyRequest.then(id => id ? readCompanions() : null, () => null),
      ]).then(([sequential, chatOnly]) => sequential ?? chatOnly);
      const [modelRead, sequentialRead, toolRead, routingRead, chatOnlyRead] = await Promise.allSettled([
        modelRequest,
        sequentialRequest,
        operations.functionTools
          ? listConversationFunctionToolProfiles(operations.functionTools, request.signal)
          : Promise.resolve([] as readonly FunctionToolProfile[]),
        appOpen ? undefined : this.routing.load(request.signal),
        chatOnlyRequest,
      ]);
      request.finish();
      if (sequence !== this.#presetSequence || this.#disposed) {
        return;
      }
      const catalog = modelRead.status === "fulfilled" ? modelRead.value : null;
      const sequentialCatalog = sequentialRead.status === "fulfilled" ? sequentialRead.value : null;
      const toolProfiles = toolRead.status === "fulfilled" ? toolRead.value : null;
      const failures = [modelRead, sequentialRead, toolRead, routingRead, chatOnlyRead].filter(read => read.status === "rejected");
      const chatId = chatOnlyRead.status === "fulfilled" ? chatOnlyRead.value : null;
      this.#basicDefault = chatOnlyRead.status === "fulfilled" && (!chatId || chatId === catalog?.defaultPresetId)
        ? availableBasicDefault(catalog) : undefined;
      const basic = chatId ? this.#basicDefault : undefined;
      const defaultPresetId = basic?.preset.presetId ?? sequentialCatalog?.defaultPresetId ?? null;
      this.#profileChoices = [
        ...(basic ? [basic] : []),
        ...(appOpen || sequentialCatalog?.presets.length === 0 ? [] : catalog !== null && sequentialCatalog !== null
          ? selectableSequentialProfiles(catalog, sequentialCatalog)
          : this.#profileChoices.filter(choice => choice.preset.family !== FUNCTION_TOOL_FAMILY && choice.preset.family !== BASIC_FAMILY)
            .map(choice => ({ ...choice, availability: "unavailable" as const,
              availabilityReason: "This profile's catalog could not be refreshed. Refresh before sending." }))),
        ...(toolProfiles === null
          ? this.#profileChoices.filter((choice) => choice.preset.family === FUNCTION_TOOL_FAMILY).map((choice) => ({ ...choice, availability: "unavailable" as const, availabilityReason: "Tool Profiles could not be refreshed. Refresh or review them in System → Profiles." }))
          : toolProfiles.map((preset) => ({
            preset,
            companion: undefined,
            availability: preset.availability,
            availabilityReason: preset.availability === "indeterminate"
              ? null
              : preset.availabilityReason,
          }))),
      ];
      if (appOpen) this.#profileChoices = this.#profileChoices.filter(({ preset }) =>
        preset.family === FUNCTION_TOOL_FAMILY && preset.executionProfile === UNIFIED_FUNCTION_TOOLS);
      const chat = this.#basicDefault;
      if (restoreBasic && !basic && chat && preferredPresetId === chat.preset.presetId &&
          this.#profileChoices.some(profile => matchesBasicDefault(profile, chat))) {
        this.#profileChoices = [...this.#profileChoices, chat];
      }
      const routers = appOpen ? [] : this.routing.menuOptions;
      if (this.#profileChoices.length === 0 && routers.length === 0 && failures.length > 0) throw failures[0]!.reason;
      const previous = this.#selectedProfile?.preset;
      const previousId = previous?.presetId;
      const routingId = routers.find(item => item.value === preferredPresetId || item.value === routingSelectionValue(preferredPresetId ?? ""))?.value
        ?? (preferredPresetId === undefined ? this.routing.value : undefined);
      const exactPreferredChoice = this.#profileChoices.find(
        (choice) => choice.preset.presetId === preferredPresetId,
      );
      const preferredCompanionChoices =
        preferredPresetId === undefined
          ? []
          : this.#profileChoices.filter(
            (choice) => choice.companion?.presetId === preferredPresetId,
          );
      const preferredDefaultChoice = preferredCompanionChoices.find(
        (choice) => choice.preset.presetId === defaultPresetId,
      );
      const preferredChoice =
        exactPreferredChoice ??
        preferredDefaultChoice ??
        (preferredCompanionChoices.length === 1
          ? preferredCompanionChoices[0]
          : undefined);
      const preferredCompanionIsAmbiguous =
        preferredPresetId !== undefined &&
        exactPreferredChoice === undefined &&
        preferredDefaultChoice === undefined &&
        preferredCompanionChoices.length > 1;
      let selectedId: string | null | undefined;
      if (appOpen) {
        // A browser preference cannot choose a document recipient. Keep only
        // the exact profile the user selected in this document.
        selectedId = previous && this.#profileChoices.some(({ preset }) =>
          preset.presetId === previous.presetId && preset.revision === previous.revision) ? previous.presetId : null;
      } else if (restoreBasic) {
        selectedId = chat && chat.preset.presetId === preferredPresetId && this.#profileChoices.includes(chat)
          ? preferredPresetId : null;
      } else if (routingId !== undefined) {
        selectedId = routingId;
      } else if (preferredCompanionIsAmbiguous || (basic && preferredPresetId !== undefined && !preferredChoice) ||
        (failures.length > 0 && preferredPresetId !== undefined && preferredChoice === undefined)) {
        selectedId = null;
      } else if (preferredChoice !== undefined) {
        selectedId = preferredChoice.preset.presetId;
      } else if (
        previousId !== undefined &&
        this.#profileChoices.some(
          (choice) => choice.preset.presetId === previousId,
        )
      ) {
        selectedId = previousId;
      } else {
        selectedId = defaultPresetId;
      }
      const empty = !this.#profileChoices.length && !routers.length && !failures.length;
      renderPresetCatalog(
        elements,
        this.#profileChoices,
        selectedId, routers, appOpen ? "Choose a compatible profile" : empty ? "No profiles available" : undefined,
      );
      // A recovered catalog is no longer unavailable while its model/authority
      // checks run. Partial catalog failures remain visible and retryable.
      if (failures.length === 0) elements.profileLoadNotice.clear();
      await this.selectProfile(selectedId ?? "", loadingSequence);
      if (
        sequence === this.#presetSequence &&
        loadingSequence === this.#profileLoadingSequence &&
        !this.#disposed
      ) {
        if (empty && (!appOpen || !this.options.appDocument?.aborted)) {
          elements.profileMessage.textContent = "";
          elements.profileLoadNotice.showSetup(appOpen ? "document" : "conversation");
        }
        elements.status.textContent = failures.length > 0 ? "Some profiles unavailable"
          : empty && !appOpen ? "No profiles available" : "Ready";
        if (failures.length > 0) {
          elements.profileLoadNotice.show("Some run profiles could not be loaded", queryError(failures[0]!.reason));
        } else {
          elements.profileLoadNotice.clear();
        }
      }
    } catch (error) {
      if (sequence === this.#presetSequence && !this.#disposed) {
        this.#profileChoices = [];
        this.#basicDefault = undefined;
        this.#shellState = "not_required";
        elements.profileLoadNotice.setShellReview();
        this.#selectedProfile = undefined;
        this.#selectedModelId = undefined;
        this.#authority = undefined;
        elements.status.textContent = "Unavailable";
        elements.profile.update([], "", "Run profiles unavailable");
        renderSelectedProfile(elements, undefined);
        elements.profileMessage.textContent = "";
        elements.profileLoadNotice.show("Run profiles unavailable", queryError(error));
        this.options.onChange();
      }
    } finally {
      request.finish();
      this.finishProfileLoading(loadingSequence);
    }
  }

  async chooseProfile(presetId: string): Promise<void> {
    if (this.#disposed || this.#elements === undefined ||
      !this.#profileChoices.some(choice => choice.preset.presetId === presetId) &&
      !this.routing.menuOptions.some(choice => choice.value === presetId)) return;
    if (this.options.appDocument?.aborted !== false) {
      saveComposerProfile(this.#basicDefault?.preset.presetId === presetId ? BASIC_PREFERENCE + presetId : presetId);
    }
    await this.selectProfile(presetId);
  }

  async selectProfile(
    presetId: string,
    inheritedLoadingSequence?: number,
  ): Promise<void> {
    this.clearToolReview();
    this.options.abortControlsCheck();
    const elements = this.#elements;
    if (elements === undefined || this.#disposed) {
      return;
    }
    const ownsLoading = inheritedLoadingSequence === undefined;
    const loadingSequence =
      inheritedLoadingSequence ?? this.beginProfileLoading("Loading profile…");
    this.updateProfileLoading(loadingSequence, "Loading profile…");
    try {
      this.#authoritySequence += 1;
      this.#shellReadSequence += 1;
      this.#modelSequence += 1;
      this.#authority = undefined;
      this.#authorityRefreshDeferred = false;
      this.#authorityResponseUncertain = false;
      this.#authorityProfileRepairRequired = false;
      this.#selectedProfile = this.#profileChoices.find(
        (choice) => choice.preset.presetId === presetId,
      );
      this.#shellState = "not_required";
      elements.profileLoadNotice.setShellReview();
      this.#selectedModelId = this.#selectedProfile?.preset.modelId;
      elements.profile.setValue(this.#selectedProfile?.preset.presetId ?? "");
      elements.profileLoadNotice.clearProfileIssue();
      renderSelectedProfile(
        elements,
        this.#selectedProfile,
        this.#selectedModelId,
      );
      const current = this.#selectedProfile;
      if (current && current.preset.family !== BASIC_FAMILY && this.#operations?.readComputerShellReview) {
        const request = this.options.request(QUERY_DEADLINE_MS);
        try { await this.checkShell(current, request.signal); }
        finally { request.finish(); }
        if (this.#disposed || loadingSequence !== this.#profileLoadingSequence) return;
      }
      const toolProfile = this.#selectedProfile?.preset.family === FUNCTION_TOOL_FAMILY
        ? {
          ...this.#selectedProfile.preset,
          availability: this.#selectedProfile.availability,
          availabilityReason: this.#selectedProfile.availabilityReason,
        }
        : undefined;
      const routingRead = this.routing.select(presetId);
      const permissionRead = this.#functionToolProfiles?.select(toolProfile);
      if (toolProfile !== undefined || this.routing.selected) {
        // Keep the draft and picker usable while the selected profile's access is checked.
        void routingRead;
        void permissionRead;
        this.options.onChange();
        return;
      }
      await permissionRead;
      await routingRead;
      if (this.routing.selected) { this.options.onChange(); return; }
      if (this.#selectedProfile?.availability === "available") {
        renderAuthorityPending(
          elements,
          "Loading this profile’s exact model and authorization state…",
        );
      }
      this.options.onChange();
      if (
        this.#selectedProfile !== undefined &&
        profileSupportsConversationRun(this.#selectedProfile)
      ) {
        await this.checkSavedModel(loadingSequence);
      }
    } finally {
      if (ownsLoading) this.finishProfileLoading(loadingSequence);
    }
  }

  private async checkShell(profile: SelectableSequentialProfile, signal: AbortSignal): Promise<boolean> {
    const read = this.#operations?.readComputerShellReview;
    if (!read || profile.preset.family === BASIC_FAMILY) return true;
    const sequence = ++this.#shellReadSequence;
    const target = { presetId: profile.preset.presetId, presetRevision: profile.preset.revision };
    let result: ComputerShellReview | "unknown";
    try { result = await read(target, signal); }
    catch { result = "unknown"; }
    if (this.#disposed || this.#selectedProfile !== profile || sequence !== this.#shellReadSequence) return false;
    this.#shellState = signal.aborted ? "unknown" : result;
    const chat = this.commandsOff && this.#basicDefault && matchesBasicDefault(profile, this.#basicDefault)
      ? this.#basicDefault : undefined;
    this.#elements?.profileLoadNotice.setShellReview(this.shellReviewNeeded ? {
      title: this.commandsOff ? "PowerShell commands are off" : "Computer review required",
      message: this.#shellState === "unknown"
        ? "The selected computer could not be checked. Refresh this profile before sending."
        : chat ? "This Agent requires PowerShell. Switch to the same model for chat without tools. Your draft will stay here."
        : this.commandsOff ? "This Agent requires PowerShell. Choose another profile to keep commands off."
        : "This Agent needs a reviewed Windows PowerShell selection before it can accept messages. You can also choose it in System → Settings → Onboarding Wizard.",
      switchProfile: chat ? { label: "Chat without commands", choose: () => {
        const elements = this.#elements;
        if (!elements || elements.profile.trigger.disabled || !this.options.isActive() ||
            this.#selectedProfile !== profile || sequence !== this.#shellReadSequence) return;
        if (!this.#profileChoices.includes(chat)) {
          this.#profileChoices = [...this.#profileChoices, chat];
          renderPresetCatalog(elements, this.#profileChoices, chat.preset.presetId, this.routing.menuOptions);
        }
        void this.chooseProfile(chat.preset.presetId);
      } } : undefined,
      open: this.options.onReviewWindowsShell ? () => this.options.onReviewWindowsShell!(target) : undefined,
    } : undefined);
    this.options.onChange();
    return !this.shellReviewNeeded;
  }

  confirmShellForSend(profile: SelectableSequentialProfile, signal: AbortSignal): Promise<boolean> {
    return this.#shellState === "not_required" ? Promise.resolve(true) : this.checkShell(profile, signal);
  }

  private async checkSavedModel(loadingSequence: number): Promise<void> {
    const elements = this.#elements;
    const operations = this.#operations;
    const profile = this.#selectedProfile;
    if (
      elements === undefined ||
      operations === undefined ||
      profile === undefined ||
      !profileSupportsConversationRun(profile) ||
      this.#disposed
    ) {
      return;
    }
    const preset = profile.preset;
    const sequence = ++this.#modelSequence;
    const request = this.options.request(MODEL_CATALOG_DEADLINE_MS);
    this.updateProfileLoading(loadingSequence, "Checking saved model…");
    this.#selectedModelId = preset.modelId;
    this.options.onChange();
    try {
      let accountModels: readonly ProviderAccountModel[] | undefined;
      try {
        const accountCatalog = await operations.listProviderAccountModels(
          preset.modelProviderId,
          { signal: request.signal },
        );
        if (accountCatalog.state === "ready") {
          accountModels = accountCatalog.models;
        }
      } catch {
        accountModels = undefined;
      }
      if (
        sequence !== this.#modelSequence ||
        !this.selectedProfileMatches(profile) ||
        this.#disposed
      ) {
        return;
      }
      let catalog: ModelOptionCatalog | undefined;
      if (accountModels !== undefined) {
        this.#selectedModelId = renderProviderAccountCatalog(
          elements,
          accountModels,
          preset.modelId,
        );
      } else {
        catalog = await operations.listModelOptions(preset.modelProviderId, {
          signal: request.signal,
        });
        if (
          sequence !== this.#modelSequence ||
          !this.selectedProfileMatches(profile) ||
          this.#disposed
        ) {
          return;
        }
        this.#selectedModelId = preset.modelId;
      }
      renderSelectedProfile(elements, profile, this.#selectedModelId, request.signal.aborted ? undefined : catalog);
    } catch {
      if (
        sequence === this.#modelSequence &&
        this.selectedProfileMatches(profile) &&
        !this.#disposed
      ) {
        this.#selectedModelId = preset.modelId;
        renderSelectedProfile(elements, profile, this.#selectedModelId);
      }
    } finally {
      request.finish();
      if (
        sequence === this.#modelSequence &&
        this.selectedProfileMatches(profile) &&
        !this.#disposed
      ) {
        if (
          this.#selectedModelId !== undefined &&
          profileSupportsConversationRun(profile)
        ) {
          await this.refreshAuthority(loadingSequence);
        } else {
          this.options.onChange();
        }
      }
    }
  }

  async refreshAuthority(
    inheritedLoadingSequence?: number,
  ): Promise<void> {
    const elements = this.#elements;
    const operations = this.#operations;
    const profile = this.#selectedProfile;
    const companion = profile?.companion;
    const modelId = this.#selectedModelId;
    if (
      elements === undefined ||
      operations === undefined ||
      profile === undefined ||
      companion === undefined ||
      modelId === undefined ||
      !profileSupportsConversationRun(profile) ||
      this.#disposed
    ) {
      return;
    }
    const sequentialPreset = profile.preset;
    const ownsLoading = inheritedLoadingSequence === undefined;
    this.#authorityRefreshDeferred = false;
    const loadingSequence =
      inheritedLoadingSequence ??
      this.beginProfileLoading("Checking profile authorization…", "authority");
    const attachmentCount = this.options.attachmentCount();
    const selection = authoritySelection(
      companion,
      sequentialPreset,
      attachmentCount,
      modelId,
    );
    const sequence = ++this.#authoritySequence;
    this.#authorityProfileRepairRequired = false;
    const request = this.options.request(QUERY_DEADLINE_MS);
    this.updateProfileLoading(
      loadingSequence,
      "Checking profile authorization…",
    );
    renderAuthorityPending(
      elements,
      this.#authorityResponseUncertain
        ? "The command response was uncertain. Reconciling current state from Core…"
        : "Checking this profile’s exact model authorization…",
    );
    this.options.onChange();
    try {
      const authority = await operations.inspectModelOnlyRunAuthority({
        selection,
        signal: request.signal,
      });
      if (
        sequence !== this.#authoritySequence ||
        !this.selectedProfileMatches(profile) ||
        this.#selectedModelId !== modelId ||
        agentSessionExecutionProfile(sequentialPreset, this.options.attachmentCount()) !== selection.executionProfile ||
        this.#disposed
      ) {
        return;
      }
      this.#authority = authority;
      this.#authorityProfileRepairRequired = false;
      renderAuthority(elements, sequentialPreset, authority);
      if (this.#authorityResponseUncertain) {
        this.#authorityResponseUncertain = false;
        elements.authorityStatus.prepend("The current state was reconciled after an uncertain response. ");
      }
    } catch (error) {
      if (sequence === this.#authoritySequence && !this.#disposed) {
        this.#authority = undefined;
        this.#authorityProfileRepairRequired =
          !this.#authorityResponseUncertain && authorityInspectionRequiresProfileRepair(error);
        if (this.#authorityResponseUncertain) {
          renderAuthorityError(elements, `The command outcome remains unknown. The command was not retried. ${queryError(error)}`);
        } else if (this.#authorityProfileRepairRequired) {
          renderAuthorityProfileRepairRequired(elements);
        } else {
          renderAuthorityError(elements, queryError(error));
        }
      }
    } finally {
      request.finish();
      this.options.onChange();
      if (ownsLoading) this.finishProfileLoading(loadingSequence);
    }
  }

  async changeAuthority(
    operation: "grant" | "revoke",
    grantKind?: AgentRunAuthorityGrantKind,
  ): Promise<void> {
    const elements = this.#elements;
    const operations = this.#operations;
    const profile = this.#selectedProfile;
    const companion = profile?.companion;
    const modelId = this.#selectedModelId;
    if (
      elements === undefined ||
      operations === undefined ||
      profile === undefined ||
      companion === undefined ||
      modelId === undefined ||
      !profileSupportsConversationRun(profile) ||
      !this.#authority ||
      (profile.preset.family === BASIC_FAMILY && !completeBasicAuthority(profile.preset, this.#authority)) ||
      this.#authorityChanging ||
      this.options.isRunning() ||
      this.options.isUncertain()
    ) {
      return;
    }
    const sequentialPreset = profile.preset;
    const attachmentCount = this.options.attachmentCount();
    const selection = authoritySelection(
      companion,
      sequentialPreset,
      attachmentCount,
      modelId,
    );
    if (
      operation === "revoke" &&
      isToolExecutionProfile(selection.executionProfile) !==
      (grantKind !== undefined)
    ) {
      return;
    }
    const reviewed = reviewedAuthoritySelection(selection, this.#authority);
    this.#authorityChanging = true;
    renderAuthorityPending(
      elements,
      operation === "grant"
        ? "Authorizing this profile…"
        : "Revoking authorization…",
    );
    this.options.onChange();
    const request = this.options.request(QUERY_DEADLINE_MS);
    const sequence = this.#authoritySequence;
    let mayHaveChanged = false;
    try {
      const authority = await (operation === "grant"
        ? operations.grantModelOnlyRunAuthority({
          selection: reviewed,
          signal: request.signal,
        })
        : operations.revokeModelOnlyRunAuthority({
          selection: reviewed,
          grantKind,
          signal: request.signal,
        }));
      mayHaveChanged = true;
      if (
        sequence !== this.#authoritySequence ||
        !this.selectedProfileMatches(profile) ||
        this.#selectedModelId !== modelId ||
        this.options.attachmentCount() !== attachmentCount ||
        this.#disposed
      ) {
        return;
      }
      this.#authority = authority;
      renderAuthority(elements, sequentialPreset, authority);
    } catch (error) {
      const uncertain = mutationOutcomeMayBeUnknown(error);
      mayHaveChanged ||= uncertain;
      if (
        !this.#disposed && this.selectedProfileMatches(profile) &&
        this.#selectedModelId === modelId &&
        agentSessionExecutionProfile(sequentialPreset, this.options.attachmentCount()) === selection.executionProfile
      ) {
        if (uncertain) {
          // A newer inspection supersedes stale authority, never the lost response.
          this.#authorityResponseUncertain = true;
          this.#authority = undefined;
          this.options.onAuthorityChanged?.();
          if (this.options.isActive() && !this.#profileLoading) await this.refreshAuthority();
          else this.requestAuthorityRefresh();
        } else if (sequence === this.#authoritySequence) {
          renderAuthorityError(elements, commandError(error));
        }
      }
    } finally {
      request.finish();
      this.#authorityChanging = false;
      if (mayHaveChanged) this.options.onAuthorityChanged?.();
      this.refreshDeferredAuthorityWhenIdle();
      this.options.onChange();
    }
  }

  invalidateAuthorityForAttachmentProfileTransition(
    previousAttachmentCount: number,
  ): void {
    const sequentialPreset = this.selectedConversationPreset();
    if (sequentialPreset === undefined) return;
    const previousProfile = agentSessionExecutionProfile(
      sequentialPreset,
      previousAttachmentCount,
    );
    const currentProfile = agentSessionExecutionProfile(
      sequentialPreset,
      this.options.attachmentCount(),
    );
    if (previousProfile !== currentProfile) {
      this.#authorityResponseUncertain = false;
      this.requestAuthorityRefresh();
    }
  }

  requestAuthorityRefresh(): void {
    if (this.#disposed || !this.selectedConversationPreset() || this.#selectedModelId === undefined) return;
    this.#authoritySequence += 1;
    this.#authority = undefined;
    this.#authorityProfileRepairRequired = false;
    this.#authorityRefreshDeferred = true;
    const elements = this.#elements;
    if (elements !== undefined) {
      renderAuthorityPending(
        elements,
        "Checking this composition’s exact authorization…",
      );
    }
    this.options.onChange();
    this.refreshDeferredAuthorityWhenIdle();
  }

  currentAuthorityIsActive(): boolean {
    if (this.#selectedProfile?.preset.family === FUNCTION_TOOL_FAMILY) return this.#functionToolProfiles?.ready === true;
    const sequentialPreset = this.selectedConversationPreset();
    if (sequentialPreset === undefined) return false;
    if (sequentialPreset.family === BASIC_FAMILY && (!this.#authority || !completeBasicAuthority(sequentialPreset, this.#authority))) return false;
    return authorityIsActiveForExecutionProfile(
      this.#authority,
      agentSessionExecutionProfile(
        sequentialPreset,
        this.options.attachmentCount(),
      ),
    );
  }

  selectedConversationPreset(): SequentialCompositionPreset | BasicComposerPreset | undefined {
    const profile = this.#selectedProfile;
    return profile !== undefined && profileSupportsConversationRun(profile)
      ? profile.preset
      : undefined;
  }

  selectedProfileMatches(expected: SelectableSequentialProfile): boolean {
    const current = this.#selectedProfile;
    return (
      current?.preset.presetId === expected.preset.presetId &&
      current.preset.revision === expected.preset.revision &&
      current.companion?.presetId === expected.companion?.presetId &&
      current.companion?.revision === expected.companion?.revision
    );
  }

  reviewNativeTools(enabled: boolean, turn?: AgentSessionTurn, receiptFailures?: readonly NativeTool[]): void {
    const elements = this.#elements;
    const source = this.#selectedProfile;
    const read = this.#operations?.readSavedNativeTools;
    const sourceTurn = turn && source?.preset.presetId === turn.selection.presetId &&
      source.preset.revision === turn.selection.presetRevision ? turn : undefined;
    const failed = sourceTurn ? failedNativeTools(sourceTurn, receiptFailures) : [];
    if (!enabled || !this.options.isActive() || !elements || !source || !read ||
      (!failed.length && source.availability !== "unavailable" && !this.#functionToolProfiles?.toolsChanged)) {
      this.clearToolReview();
      return;
    }
    const hasFiles = this.options.attachmentCount() > 0;
    const needsFiles = hasFiles || (failed.length > 0 && !!sourceTurn?.attachments.length);
    const key = JSON.stringify([source.preset.presetId, source.preset.revision, turn?.turnId, turn?.revision, failed, hasFiles]);
    if (this.#toolReview?.key === key) return;
    this.clearToolReview();
    const request = this.options.request(PROFILE_CATALOG_DEADLINE_MS);
    this.#toolReview = { key, request };
    const current = () => this.#toolReview?.request === request && !request.signal.aborted &&
      !this.#disposed && this.options.isActive() && !this.options.isUncertain() &&
      this.selectedProfileMatches(source) && hasFiles === (this.options.attachmentCount() > 0);
    void nativeToolRecovery(source, this.#profileChoices, read, request.signal, needsFiles, failed, message => {
      if (current()) elements.profileLoadNotice.setToolRecovery({ message });
    }).then(result => {
      if (!result || !current()) return;
      const { message, candidate } = result;
      if (!candidate) {
        elements.profileLoadNotice.setToolRecovery({ message });
        return;
      }
      const choose = async () => {
        if (!current() || elements.profile.trigger.disabled || !this.#profileChoices.includes(candidate)) return;
        if (failed.length && sourceTurn && !elements.goal.value && !hasFiles && !sourceTurn.attachments.length &&
            !sourceTurn.submittedContentError && sourceTurn.submittedTextBlocks.length === 1) {
          elements.goal.value = sourceTurn.submittedTextBlocks[0]!;
          elements.goal.dispatchEvent(new Event("input", { bubbles: true }));
        }
        await this.chooseProfile(candidate.preset.presetId);
        if (!this.#disposed && this.options.isActive() && this.selectedProfileMatches(candidate)) elements.goal.focus();
      };
      elements.profileLoadNotice.setToolRecovery({ message, switchProfile: { label: `Switch to ${candidate.preset.displayName}`, choose } });
    }).catch(() => { /* Keep the original review or failure if support could not be read. */ })
      .finally(() => request.finish());
  }

  private clearToolReview(): void {
    if (!this.#toolReview) return;
    this.#toolReview.request.abort();
    this.#toolReview = undefined;
    this.#elements?.profileLoadNotice.setToolRecovery();
  }

}
