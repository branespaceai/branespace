/** Per-view deadlines and cancellation. Owners receive only request handles. */
export interface BoundedRequest {
  readonly signal: AbortSignal;
  abort(): void;
  finish(): void;
}
export class RequestScope {
  readonly #requests = new Set<AbortController>();
  constructor(private readonly parentSignal: AbortSignal) { }
  request(deadlineMs: number): BoundedRequest {
    const controller = new AbortController();
    this.#requests.add(controller);
    const timeout = window.setTimeout(() => controller.abort(), deadlineMs);
    const parentAbort = () => controller.abort();
    this.parentSignal.addEventListener("abort", parentAbort, { once: true });
    return {
      signal: controller.signal,
      abort: () => controller.abort(),
      finish: () => {
        window.clearTimeout(timeout);
        this.parentSignal.removeEventListener("abort", parentAbort);
        this.#requests.delete(controller);
      },
    };
  }
  abortAll(): void {
    for (const request of this.#requests) request.abort();
    this.#requests.clear();
  }
}
