import { createDialogController } from "@brane-uikit";
import { isWorkspaceAppVersion, type PluginViewTypeDescriptor } from "../../contracts/plugins/pluginViews";
import type { FilesRequest } from "./sandboxViewProtocol";

export type PluginFileResult =
  | { readonly outcome: "opened"; readonly name: string; readonly mediaType: string; readonly blob: Blob; readonly target?: string }
  | { readonly outcome: "saved"; readonly name: string; readonly target?: string }
  | { readonly outcome: "released" | "download_started" | "cancelled" | "refused" | "outcome_unknown" };

interface WritableFile {
  write(blob: Blob): Promise<void>;
  close(): Promise<void>;
  abort(): Promise<void>;
}
interface SelectedFile {
  readonly kind: "file";
  readonly name: string;
  getFile(): Promise<File>;
  requestPermission(options: { mode: "readwrite" }): Promise<"granted" | "denied" | "prompt">;
  createWritable(): Promise<WritableFile>;
}
interface FilePickerWindow extends Window {
  showOpenFilePicker?: (options: { multiple: false }) => Promise<SelectedFile[]>;
  showSaveFilePicker?: (options: { suggestedName: string }) => Promise<SelectedFile>;
}
interface ActiveAction {
  abort(): void;
}
const MAX_SELECTED_FILES = 16;

/** Browser-local file custody, bound to one exact live installed view. */
export class PluginFileHost {
  readonly #files = new Map<string, SelectedFile>();
  #active: ActiveAction | undefined;
  #disposed = false;

  constructor(readonly options: {
    readonly view: PluginViewTypeDescriptor;
    readonly isCurrent: () => Promise<boolean>;
    readonly signal: AbortSignal;
  }) {
    options.signal.addEventListener("abort", this.dispose, { once: true });
    if (options.signal.aborted) this.dispose();
  }

  readonly dispose = (): void => {
    if (this.#disposed) return;
    this.#disposed = true;
    this.options.signal.removeEventListener("abort", this.dispose);
    this.#files.clear();
    this.#active?.abort();
  };

  invoke(request: FilesRequest, signal: AbortSignal): Promise<PluginFileResult> {
    const permission = request.method === "files.release" ? "save" : request.method.slice("files.".length) as "open" | "save" | "export";
    if (this.#disposed || signal.aborted || this.#active ||
        !isWorkspaceAppVersion(this.options.view.bridgeVersion) || !this.options.view.fileAccess?.includes(permission)) {
      return Promise.resolve({ outcome: "refused" });
    }
    if (request.method === "files.release") return this.release(request.target, signal);
    const target = request.method === "files.save" && request.target ? this.#files.get(request.target) : undefined;
    if (request.method === "files.save" && request.target && !target) return Promise.resolve({ outcome: "refused" });
    const browser = window as FilePickerWindow;
    const nativeOpen = request.method === "files.open" && typeof browser.showOpenFilePicker === "function";
    const retainOpen = nativeOpen && this.options.view.fileAccess?.includes("save");
    const nativeSave = request.method !== "files.open" && !target && typeof browser.showSaveFilePicker === "function";
    if ((retainOpen || (nativeSave && request.method === "files.save")) && this.#files.size >= MAX_SELECTED_FILES) {
      return Promise.resolve({ outcome: "refused" });
    }
    return new Promise(resolve => {
      let running = false;
      let finished = false;
      let effectEntered = false;
      let savePickerPending = false;
      let writable: WritableFile | undefined;
      const cancel = button("Cancel", "secondary");
      const label = request.method === "files.open" ? "Choose file"
        : target ? "Save file" : nativeSave ? request.method === "files.export" ? "Export file" : "Choose destination"
          : "Download a copy";
      const confirm = button(label, "primary");
      confirm.disabled = true;
      const dialog = createDialogController({
        id: `plugin-file-${crypto.randomUUID()}`, title: `${this.options.view.pluginName}: ${actionTitle(request)}`,
        closeLabel: "Close file action", size: "medium", dismissOnOutside: false, initialFocus: () => cancel,
      });
      const detail = document.createElement("p");
      detail.textContent = request.method === "files.open"
        ? `Choose one file on this computer. Its contents will be shared with ${this.options.view.pluginName} in this view.`
        : target ? `Replace the contents of “${target.name}” with this view’s current file. This changes the file on this computer.`
          : nativeSave ? `Choose where to ${request.method === "files.export" ? "export" : "save"} “${request.name}” on this computer. Selecting an existing file can replace its contents.`
            : `Download a copy of “${request.name}”. This browser cannot save back to a selected file. Check your browser’s downloads to confirm where the copy was saved.`;
      const status = document.createElement("p");
      status.setAttribute("role", "status");
      status.textContent = "Checking file access…";
      const actions = document.createElement("div");
      actions.className = "br-dialog__actions";
      actions.append(cancel, confirm);
      dialog.body.append(detail, status, actions);
      const input = document.createElement("input");
      input.type = "file";
      input.hidden = true;
      input.setAttribute("aria-label", "Choose file for installed view");
      if (request.method === "files.open" && !nativeOpen) dialog.body.append(input);

      const live = () => !finished && !this.#disposed && !signal.aborted && !this.options.signal.aborted;
      const release = () => { if (this.#active === action) this.#active = undefined; };
      const finish = (result: PluginFileResult, keepLocked = false) => {
        if (finished) return;
        finished = true;
        signal.removeEventListener("abort", abort);
        input.value = "";
        dialog.close();
        queueMicrotask(() => dialog.dispose());
        if (!keepLocked) release();
        resolve(result);
      };
      const abort = () => {
        finish({ outcome: effectEntered ? "outcome_unknown" : "cancelled" }, running);
        if (writable) void writable.abort().catch(() => undefined);
      };
      const action: ActiveAction = { abort };
      this.#active = action;
      signal.addEventListener("abort", abort, { once: true });
      cancel.onclick = abort;
      dialog.events.addEventListener("close", abort, { once: true });
      const current = async () => {
        if (!live()) return false;
        try { return await this.options.isCurrent() && live(); }
        catch { return false; }
      };
      const run = (work: () => Promise<void>) => {
        if (!live() || running || confirm.disabled) return;
        running = true;
        confirm.disabled = true;
        status.textContent = request.method === "files.open" ? "Waiting for your file selection…" : "Preparing your file…";
        void work().catch(error => {
          finish({ outcome: savePickerPending && isCancellation(error) ? "cancelled"
            : savePickerPending && isSecurityRefusal(error) ? "refused"
            : effectEntered ? "outcome_unknown" : isCancellation(error) ? "cancelled" : "refused" });
        }).finally(() => { running = false; if (finished) release(); });
      };
      const opened = async (file: File, handle?: SelectedFile) => {
        if (!await current()) { finish({ outcome: "refused" }); return; }
        const token = handle ? crypto.randomUUID() : undefined;
        if (handle && token) this.#files.set(token, handle);
        finish({ outcome: "opened", name: file.name, mediaType: file.type || "application/octet-stream", blob: file,
          ...(token ? { target: token } : {}) });
      };
      const write = async (handle: SelectedFile, token?: string) => {
        if (!await current()) { finish({ outcome: effectEntered ? "outcome_unknown" : "refused" }); return; }
        if (request.method === "files.open") throw new TypeError();
        effectEntered = true;
        status.textContent = "Saving file… Closing this view cannot undo a write already started.";
        writable = await handle.createWritable();
        try {
          if (!await current()) throw new Error("File action ended.");
          // Blob writes stay in the browser's binary path; no whole-file text,
          // base64, ArrayBuffer or Core persistence is involved.
          await writable.write(request.blob);
          if (!await current()) throw new Error("File action ended.");
          await writable.close();
        } catch (error) {
          await writable.abort().catch(() => undefined);
          throw error;
        } finally { writable = undefined; }
        if (!await current()) { finish({ outcome: "outcome_unknown" }); return; }
        let savedTarget = token;
        if (request.method === "files.save" && !savedTarget) {
          savedTarget = crypto.randomUUID();
          this.#files.set(savedTarget, handle);
        }
        finish({ outcome: "saved", name: handle.name, ...(savedTarget ? { target: savedTarget } : {}) });
      };
      confirm.onclick = () => run(async () => {
        // The user may leave this dialog open while its release is revoked.
        // Recheck on every click, then preserve the browser's own gesture rule.
        if (!await current()) { finish({ outcome: "refused" }); return; }
        if (navigator.userActivation && !navigator.userActivation.isActive) {
          status.textContent = `File access was checked, but the browser needs another click. Choose “${label}” again to continue.`;
          confirm.disabled = false;
          return;
        }
        if (request.method === "files.open") {
          if (nativeOpen) {
            const handles = await browser.showOpenFilePicker!({ multiple: false });
            if (!live()) return;
            const handle = handles.length === 1 ? handles[0] : undefined;
            if (!handle || handle.kind !== "file") throw new TypeError();
            await opened(await handle.getFile(), retainOpen ? handle : undefined);
          } else {
            input.click();
            // The change/cancel listeners own completion of the browser picker.
            running = false;
          }
        } else if (target) {
          const permission = await target.requestPermission({ mode: "readwrite" });
          if (permission !== "granted") { finish({ outcome: "refused" }); return; }
          await write(target, request.method === "files.save" ? request.target : undefined);
        } else if (nativeSave) {
          // Closing the view cannot cancel an already open browser picker.
          // Its eventual selection may create/truncate a destination.
          effectEntered = true;
          savePickerPending = true;
          const handle = await browser.showSaveFilePicker!({ suggestedName: request.name });
          // The picker can create/truncate the selected destination itself.
          savePickerPending = false;
          if (!live()) return;
          if (handle.kind !== "file") throw new TypeError();
          await write(handle);
        } else {
          if (!await current()) { finish({ outcome: "refused" }); return; }
          const url = URL.createObjectURL(request.blob.slice(0, request.blob.size, request.mediaType));
          const link = document.createElement("a");
          link.href = url;
          link.download = request.name;
          link.hidden = true;
          dialog.body.append(link);
          try {
            effectEntered = true;
            link.click();
            finish({ outcome: "download_started" });
          } finally {
            link.remove();
            // The browser needs time to consume the URL; page unload also owns
            // its cleanup. A download handoff is not evidence of disk completion.
            window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
          }
        }
      });
      input.addEventListener("change", () => {
        if (!live()) return;
        const file = input.files?.length === 1 ? input.files[0] : undefined;
        if (!file) { finish({ outcome: "cancelled" }); return; }
        running = true;
        void opened(file).catch(() => finish({ outcome: "refused" })).finally(() => {
          running = false; if (finished) release();
        });
      });
      input.addEventListener("cancel", () => finish({ outcome: "cancelled" }));
      document.body.append(dialog.host);
      dialog.show();
      void current().then(allowed => {
        if (!live()) return;
        if (!allowed) { finish({ outcome: "refused" }); return; }
        status.textContent = "";
        confirm.disabled = false;
      });
    });
  }

  private release(target: string, signal: AbortSignal): Promise<PluginFileResult> {
    if (!this.#files.has(target)) return Promise.resolve({ outcome: "refused" });
    return new Promise(resolve => {
      let finished = false;
      const finish = (result: PluginFileResult) => {
        if (finished) return;
        finished = true;
        signal.removeEventListener("abort", abort);
        if (this.#active === action) this.#active = undefined;
        resolve(result);
      };
      const abort = () => finish({ outcome: "cancelled" });
      const action: ActiveAction = { abort };
      this.#active = action;
      signal.addEventListener("abort", abort, { once: true });
      void Promise.resolve().then(() => this.options.isCurrent()).then(current => {
        if (finished) return;
        if (!current || this.#disposed || signal.aborted) { finish({ outcome: "refused" }); return; }
        this.#files.delete(target);
        finish({ outcome: "released" });
      }).catch(() => finish({ outcome: "refused" }));
    });
  }
}

function button(label: string, variant: "primary" | "secondary"): HTMLButtonElement {
  const value = document.createElement("button");
  value.type = "button";
  value.className = "br-button ui-action";
  value.dataset.variant = variant;
  value.textContent = label;
  return value;
}
function actionTitle(request: FilesRequest): string {
  return request.method === "files.open" ? "Open file" : request.method === "files.save" ? "Save file" : "Export file";
}
function isCancellation(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}
function isSecurityRefusal(error: unknown): boolean {
  return error instanceof DOMException && error.name === "SecurityError";
}
