/** Author types for the host-supplied workspace app API. No runtime import needed. */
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

/** The trusted host supplies the revision and preview identity. Apps own their data schemas. */
export interface AppAgentCall {
  readonly revision: string;
  readonly signal: AbortSignal;
}

export interface AppAgentPreviewCall extends AppAgentCall {
  readonly previewId: string;
  readonly replacesPreviewId?: string;
}

export interface AppAgentDocument<Query, Description, Change> {
  readonly label: string;
  revision(): string;
  describe(query: Query, call: AppAgentCall): Description | Promise<Description>;
  /** Stage only. Return a bounded correction if the app cannot stage the change. */
  propose(change: Change, call: AppAgentPreviewCall):
    { readonly status: "previewed" } | { readonly status: "invalid"; readonly reason: string }
    | Promise<{ readonly status: "previewed" } | { readonly status: "invalid"; readonly reason: string }>;
  /** Remove only this pending preview. An already applied document edit survives disconnect. */
  discardPreview(previewId: string): void;
}

export interface BraneView {
  /** Available in a v6 workspace declaring both app-owned capability contracts. */
  readonly agent?: {
    /** Show or focus this document's private chat from a user action in the app. */
    openConversation?(): void;
    openDocument<Query, Description, Change>(document: AppAgentDocument<Query, Description, Change>): {
      /** Call after the person applies or discards the named preview. */
      finishPreview(previewId: string): void;
      close(): void;
    };
  };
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
