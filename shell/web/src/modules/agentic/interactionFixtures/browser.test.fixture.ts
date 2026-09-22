import { functionToolOperations } from "../../../../test-support/functionToolConversation";
import { vi } from "vitest";


export async function waitForAbort(signal: AbortSignal | undefined): Promise<void> {
  if (signal === undefined || signal.aborted) return;
  await new Promise<void>((resolve) =>
    signal.addEventListener("abort", () => resolve(), { once: true }),
  );
}

export function flushAnimationFrames(frames: FrameRequestCallback[]): void {
  for (const callback of frames.splice(0)) callback(0);
}

export async function waitForToolPermissionRead(tools: ReturnType<typeof functionToolOperations>): Promise<void> {
  await waitFor(() => tools.inspectFunctionToolGrants.mock.calls.length > 0);
  await tools.inspectFunctionToolGrants.mock.results.at(-1)!.value.catch(() => undefined);
  await Promise.resolve();
}

export function deferred<T>(): {
  readonly promise: Promise<T>;
  resolve(value: T): void;
  reject(reason?: unknown): void;
} {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((onResolve, onReject) => {
    resolve = onResolve;
    reject = onReject;
  });
  return { promise, resolve, reject };
}

export function mockObjectUrls() {
  const createDescriptor = Object.getOwnPropertyDescriptor(URL, "createObjectURL");
  const revokeDescriptor = Object.getOwnPropertyDescriptor(URL, "revokeObjectURL");
  const create = vi.fn(() => "blob:workspace-preview");
  const revoke = vi.fn();
  Object.defineProperty(URL, "createObjectURL", { configurable: true, value: create });
  Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: revoke });
  return {
    create,
    revoke,
    disposable: {
      dispose() {
        restoreProperty(URL, "createObjectURL", createDescriptor);
        restoreProperty(URL, "revokeObjectURL", revokeDescriptor);
      },
    },
  };
}

export function restoreProperty(
  target: object,
  key: PropertyKey,
  descriptor: PropertyDescriptor | undefined,
): void {
  if (descriptor === undefined) {
    Reflect.deleteProperty(target, key);
    return;
  }
  Object.defineProperty(target, key, descriptor);
}

export function queryButton(root: ParentNode, label: string) {
  return Array.from(root.querySelectorAll("button")).find(
    (button) => button.textContent?.trim() === label || button.getAttribute("aria-label") === label,
  );
}

export function profileMenuItems(root: ParentNode): HTMLElement[] {
  const trigger = root.querySelector<HTMLButtonElement>(".agentic-profile-trigger");
  if (!trigger || trigger.disabled) throw new Error("Profile menu is unavailable.");
  if (trigger.getAttribute("aria-expanded") !== "true") {
    trigger.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true, button: 0 }));
  }
  const menu = document.getElementById(trigger.getAttribute("aria-controls") ?? "");
  if (!menu) throw new Error("Profile menu did not open.");
  return Array.from(menu.querySelectorAll<HTMLElement>('[role="menuitemradio"]'));
}

export function selectComposerProfile(root: ParentNode, value: string): void {
  const item = profileMenuItems(root).find((item) => item.dataset.profileId === value);
  if (!item) throw new Error(`Profile menu has no item for ${value}.`);
  item.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true, button: 0 }));
  item.dispatchEvent(new MouseEvent("pointerup", { bubbles: true, button: 0 }));
}

export function queryArtifactContextButton(
  root: ParentNode,
  label: string,
  displayName?: string,
) {
  return Array.from(
    root.querySelectorAll<HTMLButtonElement>(
      "button[data-artifact-context-action]",
    ),
  ).find((button) => {
    const accessibleLabel = button.getAttribute("aria-label");
    return displayName === undefined
      ? accessibleLabel?.startsWith(`${label}: `)
      : accessibleLabel === `${label}: ${displayName}`;
  });
}

export async function waitForElement<T extends Element>(
  root: ParentNode,
  selector: string,
): Promise<T> {
  if (selector.includes("agentic-authority-dialog") || selector.includes("agentic-artifact-dialog")) root = document.body;
  await waitFor(() => root.querySelector(selector) !== null);
  const value = root.querySelector<T>(selector);
  if (value === null) throw new Error(`Missing ${selector}.`);
  return value;
}

export async function waitFor(assertion: () => boolean | undefined): Promise<void> {
  for (let attempt = 0; attempt < 100; attempt += 1) {
    if (assertion()) return;
    await new Promise((resolve) => window.setTimeout(resolve, 2));
  }
  throw new Error("Timed out waiting for Agentic workspace state.");
}

export async function flushMicrotasks(): Promise<void> {
  for (let attempt = 0; attempt < 8; attempt += 1) {
    await Promise.resolve();
  }
}
