import { redeemShellAuthorityHandoff } from "../bridge/shellAuthorityClient";

const HANDOFF_FRAGMENT_KEY = "branespace_handoff";

let commandAuthorityToken: string | undefined;

export type ShellAuthorityBootstrapState = "absent" | "redeemed" | "failed";

export interface ShellAuthorityBootstrapResult {
  state: ShellAuthorityBootstrapState;
}

export function getCommandAuthorityToken(): string | undefined {
  return commandAuthorityToken;
}

export async function bootstrapShellAuthorityFromLocation(): Promise<ShellAuthorityBootstrapResult> {
  const hasHandoff = hasHandoffFragment(window.location);
  const handoffCode = readHandoffCodeFromLocation(window.location);
  if (handoffCode === undefined) {
    if (hasHandoff) {
      clearHandoffFragment(window.location, window.history);
      return { state: "failed" };
    }
    return { state: "absent" };
  }

  try {
    const response = await redeemShellAuthorityHandoff(handoffCode);
    commandAuthorityToken = response.authorityToken;
    return { state: "redeemed" };
  } catch {
    return { state: "failed" };
  } finally {
    clearHandoffFragment(window.location, window.history);
  }
}

export function hasHandoffFragment(location: Location): boolean {
  const params = handoffFragmentParams(location);
  return params !== undefined && params.has(HANDOFF_FRAGMENT_KEY);
}

export function readHandoffCodeFromLocation(location: Location): string | undefined {
  const params = handoffFragmentParams(location);
  const value = params?.get(HANDOFF_FRAGMENT_KEY);
  if (value === undefined || value === null) {
    return undefined;
  }
  if (value.length === 0 || value !== value.trim() || /\s/.test(value)) {
    return undefined;
  }
  return value;
}

export function clearHandoffFragment(location: Location, history: History): void {
  const replacement = `${location.pathname}${location.search}`;
  history.replaceState(history.state, document.title, replacement);
}

function handoffFragmentParams(location: Location): URLSearchParams | undefined {
  const hash = location.hash.startsWith("#") ? location.hash.slice(1) : location.hash;
  if (hash.length === 0) {
    return undefined;
  }

  try {
    return new URLSearchParams(hash);
  } catch {
    return undefined;
  }
}
