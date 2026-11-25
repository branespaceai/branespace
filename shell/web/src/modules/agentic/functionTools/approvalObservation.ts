/** Core may spend up to 30 seconds returning an approval receipt. */
export function approvalDecisionSignal(lifetime: AbortSignal): AbortSignal {
  return AbortSignal.any([lifetime, AbortSignal.timeout(40_000)]);
}

/** Read-only transport lifetime; changing views never aborts a decision. */
export class ApprovalObservation {
  #active = false;
  readonly #waiting = new Set<AbortController>();

  setActive(active: boolean): void {
    if (active === this.#active) return;
    this.#active = active;
    for (const request of this.#waiting) request.abort();
  }

  async read<T>(
    lifetime: AbortSignal,
    operation: (signal: AbortSignal, waitMilliseconds: number) => Promise<T>,
  ): Promise<T> {
    while (!lifetime.aborted) {
      const request = new AbortController();
      this.#waiting.add(request);
      try {
        const result = await operation(
          AbortSignal.any([lifetime, request.signal]), this.#active ? 20_000 : 0,
        );
        // Wait for an interrupted transport to settle before replacing it.
        // Its late value cannot refresh a view under the previous read mode.
        if (!request.signal.aborted && !lifetime.aborted) return result;
      } catch (error) {
        if (!request.signal.aborted || lifetime.aborted) throw error;
      } finally {
        this.#waiting.delete(request);
      }
    }
    throw new DOMException("Observation stopped", "AbortError");
  }

  pause(lifetime: AbortSignal, minimumMs = 0): Promise<void> {
    const delay = this.#active ? minimumMs : Math.max(minimumMs, 5_000);
    if (delay === 0 || lifetime.aborted) return Promise.resolve();
    const request = new AbortController();
    this.#waiting.add(request);
    return new Promise(resolve => {
      const finish = () => {
        clearTimeout(timer);
        lifetime.removeEventListener("abort", finish);
        request.signal.removeEventListener("abort", finish);
        this.#waiting.delete(request);
        resolve();
      };
      const timer = setTimeout(finish, delay);
      lifetime.addEventListener("abort", finish, { once: true });
      request.signal.addEventListener("abort", finish, { once: true });
    });
  }
}
