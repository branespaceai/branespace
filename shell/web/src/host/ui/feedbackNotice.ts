import "../../styles/foundation/feedback-notice.css";

/** The conversation and its supporting panels share the same feedback UI. */
export function feedbackNotice(
  message: string,
  state: "working" | "warning" | "error",
  announcement: "live" | "historical" = "live",
): HTMLElement {
  const notice = document.createElement("div");
  notice.className = `br-notice agentic-notice agentic-notice--${state}`;
  notice.dataset.tone = state === "working" ? "info" : state;
  const icon = document.createElement("span");
  icon.className = "agentic-notice__icon";
  icon.textContent = state === "working" ? "i" : "!";
  icon.setAttribute("aria-hidden", "true");
  const text = document.createElement("span");
  text.className = "agentic-notice__message";
  text.textContent = message;
  notice.append(icon, text);
  if (announcement === "historical") {
    notice.setAttribute("role", "note");
  } else {
    notice.setAttribute("role", state === "error" ? "alert" : "status");
    notice.setAttribute("aria-live", state === "error" ? "assertive" : "polite");
  }
  return notice;
}
