import { createIconElement, type IconName } from "@brane-uikit";
import { setUiTooltip } from "../../../host/ui/tooltipOverlay";
import type { FeedbackAssessment, FeedbackOperations, FeedbackSubject } from "../../../contracts/feedback/feedback";
import type { FeedbackVisibility } from "../filtering/feedbackVisibility";

/** Local contextual votes. A failed mutation is reconciled before another vote. */
export function feedbackControls(options: {
  operations: () => FeedbackOperations | undefined;
  subject: () => FeedbackSubject | undefined;
  signal: AbortSignal;
  visibility?: FeedbackVisibility;
  /** The card owner admits inspection after applying its display filter. */
  deferInspection?: boolean;
}): HTMLElement {
  const root = document.createElement("div");
  root.className = "spatial-feedback";
  root.setAttribute("role", "group");
  root.setAttribute("aria-label", "Usefulness in this conversation");
  const up = control("thumbsUp", "Useful in this conversation");
  const down = control("thumbsDown", "Less useful in this conversation");
  const strength = document.createElement("select");
  strength.className = "br-input br-native-select";
  strength.setAttribute("aria-label", "Feedback strength");
  for (const [value, label] of [[1, "Slight"], [2, "Normal"], [3, "Strong"]] as const) {
    const option = document.createElement("option");
    option.value = String(value);
    option.textContent = label;
    strength.append(option);
  }
  const clear = control("reset", "Clear feedback");
  const status = document.createElement("span");
  status.className = "spatial-feedback__status br-sr-only";
  status.setAttribute("role", "status");
  root.append(up, down, strength, clear, status);
  let current: FeedbackAssessment | null = null;
  let loadedKey: string | undefined;
  let busy = false;
  let loading: Promise<void> | undefined;
  let pending: { key: string; direction: -1 | 0 | 1; strength: 0 | 1 | 2 | 3 } | undefined;

  function render() {
    const available = options.subject() !== undefined && options.operations() !== undefined;
    const key = JSON.stringify(options.subject());
    const assessment = pending?.key === key ? pending : loadedKey === key ? current : null;
    root.hidden = !available;
    root.setAttribute("aria-busy", String(busy));
    for (const control of [up, down, strength, clear]) control.disabled = busy || !available;
    up.setAttribute("aria-pressed", String(assessment?.direction === 1));
    down.setAttribute("aria-pressed", String(assessment?.direction === -1));
    strength.hidden = clear.hidden = !assessment?.direction;
    strength.value = String(assessment?.strength || 2);
  }
  async function load(subject: FeedbackSubject, operations: FeedbackOperations) {
    const key = JSON.stringify(subject);
    if (loading) await loading;
    if (key !== loadedKey) {
      const epoch = options.visibility?.inspectionEpoch(subject);
      loading = operations.inspectFeedback(subject, options.signal).then(value => {
        current = value;
        loadedKey = key;
        if (!options.signal.aborted && epoch !== undefined)
          options.visibility?.observeInspection(subject, value, epoch);
      });
      try { await loading; } catch (error) {
        if (epoch !== undefined) options.visibility?.uncertainInspection(subject, epoch);
        throw error;
      } finally { loading = undefined; }
    }
  }
  async function vote(direction: -1 | 0 | 1, requestedStrength?: 1 | 2 | 3) {
    const subject = options.subject();
    const operations = options.operations();
    if (busy || !subject || !operations) return;
    busy = true;
    const previous = loadedKey === JSON.stringify(subject) ? current : null;
    pending = { key: JSON.stringify(subject), direction,
      strength: direction === 0 ? 0 : requestedStrength ?? (previous?.strength || 2) };
    status.classList.add("br-sr-only");
    status.textContent = "Saving feedback";
    render();
    let mutationStarted = false;
    try {
      await load(subject, operations);
      // The projection may have changed during the read; never relabel a vote.
      if (JSON.stringify(options.subject()) !== JSON.stringify(subject)) throw new Error("Context changed");
      mutationStarted = true;
      current = await operations.setFeedback({ ...subject, commandId: crypto.randomUUID(),
        revision: current?.revision ?? 0, direction,
        strength: direction === 0 ? 0 : requestedStrength ?? (current?.strength || 2),
      }, options.signal);
      if (!options.signal.aborted) {
        options.visibility?.observe(subject, current);
        status.textContent = direction === 0 ? "Cleared" : "Saved";
      }
    } catch {
      if (mutationStarted) options.visibility?.uncertain(subject);
      loadedKey = undefined;
      status.classList.remove("br-sr-only");
      status.textContent = "Could not confirm. Refresh or try again.";
    } finally {
      pending = undefined;
      busy = false;
      render();
      // The canonical ranking notification can arrive before the write reply.
      // Inspect the new exact subject rather than transplanting the old receipt.
      if (!options.signal.aborted && JSON.stringify(options.subject()) !== JSON.stringify(subject))
        void preview();
    }
  }
  root.addEventListener("click", event => event.stopPropagation());
  root.addEventListener("keydown", event => { if (event.key !== "Escape") event.stopPropagation(); });
  const preview = async () => {
    const subject = options.subject();
    const operations = options.operations();
    if (busy || !subject || !operations || loadedKey === JSON.stringify(subject)) return;
    try { await load(subject, operations); } catch {
      loadedKey = undefined;
    }
    finally { render(); }
  };
  root.addEventListener("feedbackrefresh", () => { render(); void preview(); });
  root.addEventListener("mouseenter", () => void preview(), { signal: options.signal });
  root.addEventListener("focusin", () => void preview(), { signal: options.signal });
  up.addEventListener("click", () => void vote(1), { signal: options.signal });
  down.addEventListener("click", () => void vote(-1), { signal: options.signal });
  clear.addEventListener("click", () => void vote(0), { signal: options.signal });
  strength.addEventListener("change", () => void vote(current?.direction || 1, Number(strength.value) as 1 | 2 | 3), { signal: options.signal });
  render();
  if (!options.deferInspection) void preview();
  return root;
}

function control(icon: IconName, label: string): HTMLButtonElement {
  const button = document.createElement("button");
  button.className = "br-button br-icon-button";
  button.dataset.size = "small";
  button.dataset.variant = "quiet";
  button.type = "button";
  button.append(createIconElement(icon));
  button.setAttribute("aria-label", label);
  setUiTooltip(button, label);
  return button;
}
