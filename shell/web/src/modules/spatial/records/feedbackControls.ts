import type { FeedbackAssessment, FeedbackOperations, FeedbackSubject } from "../../../contracts/feedback/feedback";

/** Local contextual votes. A failed mutation is reconciled before another vote. */
export function feedbackControls(options: {
  operations: () => FeedbackOperations | undefined;
  subject: () => FeedbackSubject | undefined;
  signal: AbortSignal;
  changed: () => void;
}): HTMLElement {
  const root = document.createElement("div");
  root.className = "spatial-feedback";
  root.setAttribute("role", "group");
  root.setAttribute("aria-label", "Usefulness in this conversation");
  const up = control("👍", "Useful in this conversation");
  const down = control("👎", "Less useful in this conversation");
  const strength = document.createElement("select");
  strength.className = "br-input br-native-select";
  strength.setAttribute("aria-label", "Feedback strength");
  for (const [value, label] of [[1, "Slight"], [2, "Normal"], [3, "Strong"]] as const) {
    const option = document.createElement("option");
    option.value = String(value);
    option.textContent = label;
    strength.append(option);
  }
  const clear = control("Clear", "Clear feedback");
  const status = document.createElement("span");
  status.className = "spatial-feedback__status";
  status.setAttribute("role", "status");
  root.append(up, down, strength, clear, status);
  let current: FeedbackAssessment | null = null;
  let loadedKey: string | undefined;
  let busy = false;
  let loading: Promise<void> | undefined;

  function render() {
    const available = options.subject() !== undefined && options.operations() !== undefined;
    const assessment = loadedKey === JSON.stringify(options.subject()) ? current : null;
    root.hidden = !available;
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
      loading = operations.inspectFeedback(subject, options.signal).then(value => {
        current = value;
        loadedKey = key;
      });
      try { await loading; } finally { loading = undefined; }
    }
  }
  async function vote(direction: -1 | 0 | 1, requestedStrength?: 1 | 2 | 3) {
    const subject = options.subject();
    const operations = options.operations();
    if (busy || !subject || !operations) return;
    busy = true;
    status.textContent = "";
    render();
    try {
      await load(subject, operations);
      // The projection may have changed during the read; never relabel a vote.
      if (JSON.stringify(options.subject()) !== JSON.stringify(subject)) throw new Error("Context changed");
      current = await operations.setFeedback({ ...subject, commandId: crypto.randomUUID(),
        revision: current?.revision ?? 0, direction,
        strength: direction === 0 ? 0 : requestedStrength ?? (current?.strength || 2),
      }, options.signal);
      status.textContent = direction === 0 ? "Cleared" : "Saved";
      options.changed();
    } catch {
      loadedKey = undefined;
      status.textContent = "Could not confirm. Refresh or try again.";
    } finally { busy = false; render(); }
  }
  root.addEventListener("click", event => event.stopPropagation());
  root.addEventListener("keydown", event => { if (event.key !== "Escape") event.stopPropagation(); });
  const preview = async () => {
    const subject = options.subject();
    const operations = options.operations();
    if (busy || !subject || !operations || loadedKey === JSON.stringify(subject)) return;
    try { await load(subject, operations); } catch { loadedKey = undefined; }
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
  void preview();
  return root;
}

function control(text: string, label: string): HTMLButtonElement {
  const button = document.createElement("button");
  button.className = "br-button";
  button.dataset.variant = "quiet";
  button.type = "button";
  button.textContent = text;
  button.setAttribute("aria-label", label);
  button.title = label;
  return button;
}
