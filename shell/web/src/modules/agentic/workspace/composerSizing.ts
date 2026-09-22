/** Fit the prompt to its rendered content, including soft-wrapped lines. */
export function bindComposerSizing(goal: HTMLTextAreaElement, signal: AbortSignal): () => void {
  let width = goal.clientWidth;
  let measuredLineHeight = "";
  const resize = () => {
    if (signal.aborted || goal.clientWidth === 0) return;
    const style = getComputedStyle(goal);
    const lineHeight = Number.parseFloat(style.lineHeight);
    if (!Number.isFinite(lineHeight)) return;
    width = goal.clientWidth;
    measuredLineHeight = style.lineHeight;
    const padding = Number.parseFloat(style.paddingTop) + Number.parseFloat(style.paddingBottom);
    const border = Number.parseFloat(style.borderTopWidth) + Number.parseFloat(style.borderBottomWidth);
    const scrollTop = goal.scrollTop;
    // Reset before measuring so deleting text can shrink the prompt again.
    goal.style.height = "auto";
    goal.style.overflowY = "hidden";
    // scrollHeight is rounded to pixels; round the quotient to avoid an extra line.
    const lines = Math.max(2, Math.min(8, Math.round((goal.scrollHeight - padding) / lineHeight)));
    goal.style.height = `calc(${lines}lh + ${padding + border}px)`;
    goal.style.overflowY = "auto";
    goal.scrollTop = scrollTop;
  };

  goal.addEventListener("input", resize, { signal });
  window.addEventListener("resize", resize, { signal });
  const observer = typeof ResizeObserver === "undefined" ? undefined : new ResizeObserver(() => {
    // Ignore our own height changes, but remeasure wrapping after width or font changes.
    if (goal.clientWidth === width && getComputedStyle(goal).lineHeight === measuredLineHeight) return;
    resize();
  });
  observer?.observe(goal);
  signal.addEventListener("abort", () => observer?.disconnect(), { once: true });
  resize();
  return resize;
}
