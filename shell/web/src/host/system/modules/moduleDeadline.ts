export function moduleDeadline(parent: AbortSignal) {
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (parent.aborted) abort();
  else parent.addEventListener("abort", abort, { once: true });
  const timer = window.setTimeout(abort, 15_000);
  return {
    signal: controller.signal,
    dispose() {
      window.clearTimeout(timer);
      parent.removeEventListener("abort", abort);
    },
  };
}
