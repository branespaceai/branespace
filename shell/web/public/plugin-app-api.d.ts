/** Author types for the host-supplied ADR-153 v5 API. No runtime import needed. */
export type FileActionOutcome =
  | { readonly outcome: "opened"; readonly name: string; readonly mediaType: string; readonly blob: Blob; readonly target?: string }
  | { readonly outcome: "saved"; readonly name: string; readonly target?: string }
  | { readonly outcome: "download_started" | "cancelled" | "refused" | "outcome_unknown" | "released" };

export interface AppFileSnapshot {
  readonly name: string;
  /** Optional bounded MIME hint, including parameters such as charset=utf-8. */
  readonly mediaType?: string;
  readonly blob: Blob;
}

export interface AppResource {
  readonly resourceId: string;
  readonly kind: "worker" | "data";
  readonly blob: Blob;
}

export interface BraneView {
  readonly ready: Promise<void>;
  readonly viewTypeId: string;
  readonly fileAccess: readonly ("open" | "save" | "export")[];
  readonly workerAccess: boolean;
  readonly files: {
    open(): Promise<FileActionOutcome>;
    save(snapshot: AppFileSnapshot & { readonly target?: string }): Promise<FileActionOutcome>;
    export(snapshot: AppFileSnapshot): Promise<FileActionOutcome>;
    /** Forgets this mount's selected destination; does not delete a file. */
    release(target: string): Promise<FileActionOutcome>;
  };
  readAsset(resourceId: string): Promise<AppResource>;
  createWorker(resourceId: string): Promise<Worker>;
  request<T = unknown>(method: string, parameters?: Readonly<Record<string, unknown>>): Promise<T>;
  subscribeAppearance(listener: (appearance: Readonly<Record<string, unknown>>) => void): Promise<() => void>;
  /** Closes the view; pending effects are not automatically retried or undone. */
  dispose(): void;
}

declare global {
  interface Window { readonly braneView: BraneView; }
}
