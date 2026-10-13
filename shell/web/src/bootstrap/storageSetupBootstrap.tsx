import { render } from "solid-js/web";
import { redeemStorageSetupAuthority } from "../bridge/onboarding/storageSetupAuthority";
import { createStorageSetupOperations } from "../bridge/onboarding/storageSetupClient";
import { applyShellAppearance, savedShellAppearance } from "../host/appearance/appearance";
import { StorageSetup } from "../host/system/storage/StorageSetup";
import type { StorageSetupOperations } from "../contracts/onboarding/storageSetup";
import type { CapturedStorageSetupFragment } from "./launchFragment";
import "../styles/foundation/tokens.css";
import "../styles/chrome/layout.css";

/** Separate entry: no normal Shell session, persisted binding or Core startup. */
export async function startStorageSetup(launch: CapturedStorageSetupFragment): Promise<void> {
  applyShellAppearance(savedShellAppearance());
  const root = document.getElementById("root");
  if (!(root instanceof HTMLElement)) throw new Error("Branespace setup root was not found.");
  let operations: StorageSetupOperations | undefined;
  try { operations = createStorageSetupOperations(await redeemStorageSetupAuthority(launch)); }
  catch { /* A lost exchange is not replayed; native re-open issues new authority. */ }
  root.replaceChildren();
  try { render(() => <StorageSetup operations={operations} />, root); }
  catch (error) { operations?.dispose(); throw error; }
}
