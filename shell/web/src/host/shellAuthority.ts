import { redeemShellAuthorityHandoff } from "../bridge/shellAuthorityClient";

const HANDOFF_FRAGMENT_KEY = "branespace_handoff";
const HANDOFF_CODE_PATTERN = /^[A-Za-z0-9_-]+$/;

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

  clearHandoffFragment(window.location, window.history);

  try {
    const response = await redeemShellAuthorityHandoff(handoffCode);
    commandAuthorityToken = response.authorityToken;
    return { state: "redeemed" };
  } catch {
    return { state: "failed" };
  }
}

export function hasHandoffFragment(location: Location): boolean {
  const params = handoffFragmentParams(location);
  return params !== undefined && params.has(HANDOFF_FRAGMENT_KEY);
}

export function readHandoffCodeFromLocation(location: Location): string | undefined {
  const params = handoffFragmentParams(location);
  const rawValue = rawHandoffFragmentValue(location);
  const value = params?.get(HANDOFF_FRAGMENT_KEY);
  if (rawValue === undefined || value === undefined || value === null) {
    return undefined;
  }
  if (!HANDOFF_CODE_PATTERN.test(rawValue) || value !== rawValue) {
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

function rawHandoffFragmentValue(location: Location): string | undefined {
  const hash = location.hash.startsWith("#") ? location.hash.slice(1) : location.hash;
  if (hash.length === 0) {
    return undefined;
  }

  for (const part of hash.split("&")) {
    const separatorIndex = part.indexOf("=");
    const key = separatorIndex === -1 ? part : part.slice(0, separatorIndex);
    const value = separatorIndex === -1 ? "" : part.slice(separatorIndex + 1);
    if (key === HANDOFF_FRAGMENT_KEY) {
      return value;
    }
  }

  return undefined;
}
