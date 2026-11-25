import type { RoutingProfile, RoutingProfileOperations, RoutingProfileReview } from "../../../contracts/routing/routingProfiles";
import type { OpenRoutingProfileDetails } from "../../../contracts/routing/profileNavigation";
import type { BoundedRequest } from "../lifecycle/requests";
import type { WorkspaceElements } from "../workspace/view";

export const routingSelectionValue = (profileId: string): string => `routing:${profileId}`;

/** Routing is a separate selection; a destination never replaces the picker. */
export class RoutingProfileSelection {
  #profiles: readonly RoutingProfile[] = [];
  #selected: RoutingProfile | undefined;
  #review: RoutingProfileReview | undefined;
  #catalogCurrent = false;
  #sequence = 0;
  #loadSequence = 0;
  #disposed = false;
  constructor(private readonly options: {
    operations: RoutingProfileOperations | undefined;
    request: (milliseconds: number) => BoundedRequest;
    getElements: () => WorkspaceElements | undefined;
    onChange: () => void;
    openDetails: OpenRoutingProfileDetails | undefined;
  }) {}
  get selected(): RoutingProfile | undefined { return this.#selected; }
  get value(): string | undefined { return this.#selected && routingSelectionValue(this.#selected.profileId); }
  get canSubmit(): boolean {
    return this.#catalogCurrent && this.#selected?.status === "active" && this.#review !== undefined &&
      this.#review.profile.profileId === this.#selected.profileId && this.#review.profile.revision === this.#selected.revision &&
      this.#review.requirements.some(item => item.role === "routing_disclosure") &&
      this.#review.requirements.every(item => item.grantStatus === "active") &&
      this.#review.destinations.every(item => item.state === "current");
  }
  get menuOptions(): readonly { value: string; label: string }[] {
    return this.#profiles.map(profile => ({ value: routingSelectionValue(profile.profileId),
      label: profile.displayName }));
  }
  async load(signal: AbortSignal): Promise<void> {
    if (!this.options.operations) return;
    const sequence = ++this.#loadSequence;
    this.#sequence += 1;
    this.#catalogCurrent = false;
    this.#review = undefined;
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
    this.#selected = this.#profiles.find(profile => routingSelectionValue(profile.profileId) === value);
    this.#review = undefined;
    this.render();
    const selected = this.#selected;
    if (!selected || !this.#catalogCurrent || selected.status !== "active" || !this.options.operations) return;
    const request = this.options.request(8_000);
    try {
      const review = await this.options.operations.review({ profileId: selected.profileId, expectedRevision: selected.revision, signal: request.signal });
      if (sequence !== this.#sequence || this.#disposed || request.signal.aborted) return;
      if (review.profile.profileId === selected.profileId && review.profile.revision === selected.revision) this.#review = review;
    } catch { /* Read failures cannot authorize routing. */ }
    finally {
      request.finish();
      if (sequence === this.#sequence && !this.#disposed) { this.render(); this.options.onChange(); }
    }
  }
  async openDetails(): Promise<void> {
    const profile = this.#selected;
    if (!profile || !this.options.openDetails) return;
    try { await this.options.openDetails({ profileId: profile.profileId, expectedRevision: profile.revision }); }
    catch { /* Navigation cannot change route authority. Re-read the selected Profile. */ }
    finally { if (!this.#disposed && this.#selected === profile) await this.select(routingSelectionValue(profile.profileId)); }
  }
  dispose(): void { this.#disposed = true; this.#sequence += 1; }
  private render(): void {
    const elements = this.options.getElements();
    const profile = this.#selected;
    if (!elements || !profile || this.#disposed) return;
    elements.profile.setValue(routingSelectionValue(profile.profileId));
    elements.profileName.textContent = profile.displayName;
    elements.modelSummary.textContent = "Chooses one of this routing Profile’s saved destinations.";
    elements.profileMessage.replaceChildren();
    elements.profileMessage.hidden = this.canSubmit;
    if (!this.canSubmit) {
      const status = document.createElement("span");
      status.textContent = this.#review?.destinations.some(item => item.state !== "current")
        ? "Update this router’s destination selection before sending. "
        : "Review routing access and destination Profiles before sending. ";
      elements.profileMessage.append(status);
      if (this.options.openDetails) {
        const button = document.createElement("button");
        button.type = "button"; button.className = "br-button br-button--small";
        button.textContent = "Review routing Profile";
        button.addEventListener("click", () => { void this.openDetails(); }, { once: true });
        elements.profileMessage.append(button);
      }
    }
    elements.runDetails.hidden = true;
    elements.authorize.hidden = true;
    elements.revoke.hidden = true;
    elements.manageAuthority.hidden = true;
  }
}
