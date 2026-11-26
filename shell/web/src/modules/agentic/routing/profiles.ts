import type { RoutingProfile, RoutingProfileOperations, RoutingProfileReadiness } from "../../../contracts/routing/routingProfiles";
import type { OpenRoutingProfileDetails } from "../../../contracts/routing/profileNavigation";
import type { BoundedRequest } from "../lifecycle/requests";
import type { WorkspaceElements } from "../workspace/view";

export const routingSelectionValue = (profileId: string): string => `routing:${profileId}`;

/** Routing is a separate selection; a destination never replaces the picker. */
export class RoutingProfileSelection {
  #profiles: readonly RoutingProfile[] = [];
  #selected: RoutingProfile | undefined;
  #readiness: RoutingProfileReadiness | undefined;
  #readRequest: BoundedRequest | undefined;
  #catalogCurrent = false;
  #sequence = 0;
  #loadSequence = 0;
  #disposed = false;
  constructor(private readonly options: {
    operations: RoutingProfileOperations | undefined;
    request: (milliseconds: number) => BoundedRequest;
    getElements: () => WorkspaceElements | undefined;
    onChange: () => void;
    reloadProfiles: (value: string) => Promise<void>;
    openDetails: OpenRoutingProfileDetails | undefined;
  }) {}
  get selected(): RoutingProfile | undefined { return this.#selected; }
  get value(): string | undefined { return this.#selected && routingSelectionValue(this.#selected.profileId); }
  get canSubmit(): boolean {
    return this.#catalogCurrent && this.#selected?.status === "active" && this.#readiness?.state === "available";
  }
  get menuOptions(): readonly { value: string; label: string }[] {
    return this.#profiles.map(profile => ({ value: routingSelectionValue(profile.profileId),
      label: profile.displayName }));
  }
  async load(signal: AbortSignal): Promise<void> {
    if (!this.options.operations) return;
    const sequence = ++this.#loadSequence;
    this.#sequence += 1;
    this.#readRequest?.abort();
    this.#readRequest = undefined;
    this.#catalogCurrent = false;
    this.#readiness = undefined;
    const profiles: RoutingProfile[] = [];
    let afterProfileId: string | undefined;
    const cursors = new Set<string>();
    do {
      const page = await this.options.operations.listProfiles({ limit: 100, ...(afterProfileId ? { afterProfileId } : {}), signal });
      if (sequence !== this.#loadSequence || this.#disposed || signal.aborted) return;
      profiles.push(...page.profiles);
      if (profiles.length > 1_000 || (page.nextAfterProfileId !== null && cursors.has(page.nextAfterProfileId)))
        throw new TypeError("Routing profile catalog is unavailable.");
      afterProfileId = page.nextAfterProfileId ?? undefined;
      if (afterProfileId) cursors.add(afterProfileId);
    } while (afterProfileId);
    // Keep a removed selected identity visible and unavailable, never silently
    // replace it with a different executable selection during invalidation.
    if (this.#selected && !profiles.some(item => item.profileId === this.#selected!.profileId))
      profiles.push({ ...this.#selected, status: "deleted" });
    this.#profiles = profiles;
    this.#catalogCurrent = true;
  }
  async select(value: string): Promise<void> {
    const sequence = ++this.#sequence;
    this.#readRequest?.abort();
    const selected = this.#profiles.find(profile => routingSelectionValue(profile.profileId) === value);
    this.#selected = selected;
    this.#readiness = undefined;
    const api = this.options.operations;
    const request = selected?.status === "active" && this.#catalogCurrent && api
      ? this.options.request(8_000) : undefined;
    this.#readRequest = request;
    this.render();
    if (!request || !selected || !api) return;
    try {
      const target = { profileId: selected.profileId, expectedRevision: selected.revision, signal: request.signal };
      const readiness = api.inspectReadiness
        ? await api.inspectReadiness(target)
        : { state: await api.inspectAvailability?.(target) ?? "not_checked", affectedDestinations: [] };
      if (sequence !== this.#sequence || this.#disposed || request.signal.aborted) return;
      this.#readiness = readiness;
    } catch { /* Read failures cannot authorize routing. */ }
    finally {
      request.finish();
      if (sequence === this.#sequence && !this.#disposed) {
        this.#readRequest = undefined;
        this.render();
        this.options.onChange();
      }
    }
  }
  async openDetails(): Promise<void> {
    const profile = this.#selected;
    if (!profile || !this.options.openDetails) return;
    const repairPluginIds = this.#readiness?.repairPluginIds;
    try { await this.options.openDetails({ profileId: profile.profileId, expectedRevision: profile.revision,
      ...(repairPluginIds?.length ? { repairPluginIds } : {}) }); }
    catch { /* Navigation cannot change route authority. Re-read the selected Profile. */ }
    finally {
      if (!this.#disposed && this.#catalogCurrent && this.#selected === profile)
        await this.options.reloadProfiles(routingSelectionValue(profile.profileId));
    }
  }
  dispose(): void { this.#disposed = true; this.#sequence += 1; this.#readRequest?.abort(); }
  private render(): void {
    const elements = this.options.getElements();
    const profile = this.#selected;
    if (!elements || !profile || this.#disposed) return;
    elements.profile.setValue(routingSelectionValue(profile.profileId));
    elements.profileName.textContent = profile.displayName;
    elements.modelSummary.textContent = "Chooses one of this routing Profile’s saved destinations.";
    elements.profileMessage.replaceChildren();
    elements.runDetails.hidden = true;
    elements.authorize.hidden = true;
    elements.revoke.hidden = true;
    elements.manageAuthority.hidden = true;
    const notice = elements.profileMessage;
    notice.hidden = this.canSubmit || !this.#catalogCurrent;
    if (notice.hidden) return;
    if (profile.status === "deleted") {
      notice.textContent = "This routing profile was removed. Choose another profile.";
      return;
    }
    if (this.#readRequest) {
      notice.textContent = "Checking routing profile…";
      return;
    }
    const readiness = this.#readiness;
    const state = readiness?.state;
    const messages = {
      available: "",
      needs_permission: "Review routing access and destination Profiles before sending.",
      configuration_changed: "Update this router’s destination selection before sending.",
      destination_tools_changed: `Review the tools used by ${readiness?.affectedDestinations.join(", ") || "this router’s destination profiles"} before sending.`,
      unavailable: "This router is unavailable. Check its provider and settings.",
      not_checked: "Open this routing profile to check its access.",
    };
    notice.append(state ? messages[state] : "Couldn’t check this routing profile.", " ");
    if (state && !this.options.openDetails) return;
    const button = document.createElement("button");
    button.type = "button"; button.className = "br-button br-button--small";
    button.textContent = !state ? "Check again" : state === "destination_tools_changed" ? "Review update changes" : "Review routing Profile";
    button.addEventListener("click", () => {
      if (state) void this.openDetails();
      else void this.options.reloadProfiles(routingSelectionValue(profile.profileId));
    }, { once: true });
    notice.append(button);
  }
}
