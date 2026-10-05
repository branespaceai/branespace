import type { FeedbackAssessment, FeedbackOperations, FeedbackSubject } from "../../../contracts/feedback/feedback";
import { button } from "../presentation/dom";
import { createIconElement } from "@brane-uikit";
import { setUiTooltip } from "../../../host/ui/tooltipOverlay";

function identity(subject: FeedbackSubject): string {
  return JSON.stringify([subject.kind, subject.context.authorityId, subject.context.braneId,
    subject.target.authorityId, subject.target.braneId]);
}

/** Confirmed facts drive disposable visibility, never provider rank or source eligibility. */
export class FeedbackVisibility {
  readonly control = button("Hidden by feedback (0)", "spatial-control spatial-feedback-hidden");
  readonly #label = document.createElement("span");
  readonly #assessments = new Map<string, FeedbackAssessment | null>();
  readonly #observedSubjects = new Map<string, string>();
  readonly #pending = new Map<string, { readonly observed: string }>();
  readonly #inspectionEpochs = new Map<string, number>();
  #conversation: string | undefined;
  #revealed = false;
  #subjects: readonly FeedbackSubject[] = [];

  constructor(private readonly changed: () => void, private readonly signal: AbortSignal,
    private readonly operations?: () => FeedbackOperations | undefined) {
    this.control.hidden = true;
    this.#label.className = "spatial-control__label";
    this.control.replaceChildren(createIconElement("eye", "spatial-control__glyph"), this.#label);
    this.control.setAttribute("aria-pressed", "false");
    this.control.addEventListener("click", () => {
      this.#revealed = !this.#revealed;
      this.changed();
    }, { signal });
  }

  observe(subject: FeedbackSubject, assessment: FeedbackAssessment | null): void {
    const key = identity(subject);
    this.#inspectionEpochs.set(key, this.inspectionEpoch(subject) + 1);
    this.#pending.delete(key);
    this.publish(subject, assessment);
  }

  inspectionEpoch(subject: FeedbackSubject): number {
    return this.#inspectionEpochs.get(identity(subject)) ?? 0;
  }

  observeInspection(subject: FeedbackSubject, assessment: FeedbackAssessment | null, epoch: number): void {
    if (epoch === this.inspectionEpoch(subject)) this.publish(subject, assessment);
  }

  uncertainInspection(subject: FeedbackSubject, epoch: number): void {
    if (epoch === this.inspectionEpoch(subject)) this.uncertain(subject);
  }

  private publish(subject: FeedbackSubject, assessment: FeedbackAssessment | null): void {
    const key = identity(subject);
    const previous = this.#assessments.get(key);
    // A slow inspection must not replace a later acknowledged change.
    if (previous && (!assessment || previous.revision > assessment.revision)) return;
    this.#observedSubjects.set(key, JSON.stringify(subject));
    if (previous !== undefined && JSON.stringify(previous) === JSON.stringify(assessment)) return;
    this.#assessments.set(key, assessment);
    this.changed();
  }

  uncertain(subject: FeedbackSubject): void {
    this.#inspectionEpochs.set(identity(subject), this.inspectionEpoch(subject) + 1);
    this.#pending.delete(identity(subject));
    this.#observedSubjects.delete(identity(subject));
    if (this.#assessments.delete(identity(subject))) this.changed();
  }

  suppresses(subject: FeedbackSubject | undefined): boolean {
    return !this.#revealed && this.strongNegative(subject);
  }

  invalidate(): void {
    this.fenceInspections();
    for (const subject of this.#subjects) this.refreshAssessment(subject);
  }

  private fenceInspections(): void {
    const keys = new Set([...this.#assessments.keys(), ...this.#pending.keys(), ...this.#subjects.map(identity)]);
    for (const key of keys) this.#inspectionEpochs.set(key, (this.#inspectionEpochs.get(key) ?? 0) + 1);
    this.#observedSubjects.clear();
    this.#pending.clear();
  }

  allowsAutomaticOffer(subject: FeedbackSubject | undefined): boolean {
    if (!subject || this.signal.aborted || this.#observedSubjects.get(identity(subject)) !== JSON.stringify(subject))
      return false;
    const value = this.#assessments.get(identity(subject));
    return (value === null || value?.observedTargetVersionId !== undefined) && !this.strongNegative(subject);
  }

  async eligibleForAutomaticOffer(subject: FeedbackSubject | undefined): Promise<boolean> {
    const operations = this.operations?.();
    if (!subject || !operations || this.signal.aborted) return false;
    const epoch = this.inspectionEpoch(subject);
    try {
      const value = await operations.inspectFeedback(subject, this.signal);
      if (this.signal.aborted || epoch !== this.inspectionEpoch(subject)) return false;
      this.observeInspection(subject, value, epoch);
      return this.allowsAutomaticOffer(subject);
    } catch {
      if (!this.signal.aborted && epoch === this.inspectionEpoch(subject)) this.uncertain(subject);
      return false;
    }
  }

  update(conversation: string | undefined, subjects: readonly (FeedbackSubject | undefined)[]): void {
    this.#subjects = subjects.filter((subject): subject is FeedbackSubject => subject !== undefined);
    if (conversation !== this.#conversation) {
      if (this.#conversation !== undefined) this.fenceInspections();
      this.#conversation = conversation;
      this.#revealed = false;
    }
    const hidden = new Set(subjects.filter(subject => this.strongNegative(subject))
      .map(subject => identity(subject!))).size;
    if (hidden === 0) this.#revealed = false;
    this.control.hidden = hidden === 0;
    this.#label.textContent = `Hidden by feedback (${hidden})`;
    this.control.setAttribute("aria-pressed", String(this.#revealed));
    this.control.setAttribute("aria-label", `${this.#revealed ? "Conceal" : "Reveal"} ${hidden} items hidden by feedback`);
    setUiTooltip(this.control, this.control.getAttribute("aria-label")!);
    // Suppressed cards do not mount controls. A changed canonical focus must
    // still discover an assessment changed or withdrawn in another view.
    if (!this.#revealed)
      for (const subject of subjects) if (subject && this.strongNegative(subject)) this.refreshAssessment(subject);
  }

  private refreshAssessment(subject: FeedbackSubject): void {
    const key = identity(subject);
    const observed = JSON.stringify(subject);
    const operations = this.operations?.();
    if (!operations || this.signal.aborted || this.#observedSubjects.get(key) === observed ||
      this.#pending.get(key)?.observed === observed) return;
    const request = { observed };
    const epoch = this.inspectionEpoch(subject);
    this.#pending.set(key, request);
    void operations.inspectFeedback(subject, this.signal).then(value => {
      if (!this.signal.aborted && this.#pending.get(key) === request) this.observeInspection(subject, value, epoch);
    }).catch(() => {
      if (!this.signal.aborted && this.#pending.get(key) === request) this.uncertain(subject);
    }).finally(() => {
      if (this.#pending.get(key) === request) this.#pending.delete(key);
    });
  }

  private strongNegative(subject: FeedbackSubject | undefined): boolean {
    if (!subject || subject.kind !== "context_usefulness") return false;
    const value = this.#assessments.get(identity(subject));
    return value?.direction === -1 && value.strength === 3 &&
      value.observedTargetVersionId === subject.target.versionId;
  }
}
