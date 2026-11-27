const COMMAND_HANDOFF_KEY = "branespace_handoff";
const PRESENTER_HANDOFF_KEY = "branespace_presenter_handoff";
const STORAGE_SETUP_HANDOFF_KEY = "branespace_storage_setup";
const CANONICAL_BASE64URL_32 = /^[A-Za-z0-9_-]{43}$/;

export type CapturedLaunchFragment =
  | { readonly state: "absent" }
  | { readonly state: "invalid" }
  | {
      readonly state: "captured";
      consume(): LaunchHandoffs | undefined;
    };

export interface LaunchHandoffs {
  commandHandoff: string;
  presenterHandoff: string;
}

export type CapturedNativeHandoff =
  | { readonly state: "absent" | "invalid" }
  | { readonly state: "captured"; consume(): string | undefined };

export type CapturedStorageSetupFragment = CapturedNativeHandoff;

/** Distinct native setup ceremony; normal launch grants cannot be substituted. */
export function captureAndScrubStorageSetupFragment(
  location: Pick<Location, "hash" | "pathname" | "search">,
  history: Pick<History, "replaceState" | "state">,
  documentTitle: string,
): CapturedStorageSetupFragment {
  return captureNativeHandoff(location, history, documentTitle, "/storage-setup", STORAGE_SETUP_HANDOFF_KEY);
}

export function captureAndScrubUpdateRecoveryFragment(
  location: Pick<Location, "hash" | "pathname" | "search">,
  history: Pick<History, "replaceState" | "state">,
  documentTitle: string,
): CapturedNativeHandoff {
  return captureNativeHandoff(location, history, documentTitle, "/plugin-update-recovery", "branespace_update_recovery");
}

function captureNativeHandoff(
  location: Pick<Location, "hash" | "pathname" | "search">,
  history: Pick<History, "replaceState" | "state">,
  documentTitle: string,
  path: string,
  key: string,
): CapturedNativeHandoff {
  const raw = location.hash.startsWith("#") ? location.hash.slice(1) : location.hash;
  if (raw) history.replaceState(history.state, documentTitle, `${location.pathname}${location.search}`);
  if (location.pathname !== path || location.search) return { state: "invalid" };
  if (!raw) return { state: "absent" };
  const prefix = `${key}=`;
  if (!raw.startsWith(prefix) || !isCanonicalBase64Url32(raw.slice(prefix.length))) return { state: "invalid" };
  let retained: string | undefined = raw.slice(prefix.length);
  return { state: "captured", consume() { const grant = retained; retained = undefined; return grant; } };
}

/**
 * Captures and removes the complete fragment before the Shell imports UI code,
 * starts asynchronous work, or performs a network request.
 */
export function captureAndScrubLaunchFragment(
  location: Pick<Location, "hash" | "pathname" | "search">,
  history: Pick<History, "replaceState" | "state">,
  documentTitle: string,
): CapturedLaunchFragment {
  const rawFragment = location.hash.startsWith("#")
    ? location.hash.slice(1)
    : location.hash;
  if (rawFragment.length === 0) {
    return { state: "absent" };
  }

  history.replaceState(
    history.state,
    documentTitle,
    `${location.pathname}${location.search}`,
  );

  const entries = rawFragment.split("&");
  if (entries.length !== 2) {
    return { state: "invalid" };
  }

  const values = new Map<string, string>();
  for (const entry of entries) {
    const separator = entry.indexOf("=");
    if (
      separator <= 0 ||
      separator !== entry.lastIndexOf("=") ||
      separator === entry.length - 1
    ) {
      return { state: "invalid" };
    }
    const key = entry.slice(0, separator);
    const value = entry.slice(separator + 1);
    if (
      (key !== COMMAND_HANDOFF_KEY && key !== PRESENTER_HANDOFF_KEY) ||
      values.has(key) ||
      !isCanonicalBase64Url32(value)
    ) {
      return { state: "invalid" };
    }
    values.set(key, value);
  }

  const commandHandoff = values.get(COMMAND_HANDOFF_KEY);
  const presenterHandoff = values.get(PRESENTER_HANDOFF_KEY);
  if (
    commandHandoff === undefined ||
    presenterHandoff === undefined ||
    commandHandoff === presenterHandoff
  ) {
    return { state: "invalid" };
  }

  let retainedCommandHandoff: string | undefined = commandHandoff;
  let retainedPresenterHandoff: string | undefined = presenterHandoff;
  return {
    state: "captured",
    consume() {
      if (
        retainedCommandHandoff === undefined ||
        retainedPresenterHandoff === undefined
      ) {
        return undefined;
      }
      const handoffs = {
        commandHandoff: retainedCommandHandoff,
        presenterHandoff: retainedPresenterHandoff,
      };
      retainedCommandHandoff = undefined;
      retainedPresenterHandoff = undefined;
      return handoffs;
    },
  };
}

export function isCanonicalBase64Url32(value: string): boolean {
  if (!CANONICAL_BASE64URL_32.test(value)) {
    return false;
  }
  try {
    const standard = value.replace(/-/g, "+").replace(/_/g, "/") + "=";
    const decoded = atob(standard);
    if (decoded.length !== 32) {
      return false;
    }
    let binary = "";
    for (let index = 0; index < decoded.length; index += 1) {
      binary += String.fromCharCode(decoded.charCodeAt(index));
    }
    return (
      btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "") ===
      value
    );
  } catch {
    return false;
  }
}
