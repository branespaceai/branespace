import { Show, createSignal, onCleanup } from "solid-js";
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
export async function startStorageSetup(launch: CapturedStorageSetupFragment): Promise<() => void> {
  applyShellAppearance(savedShellAppearance());
  const root = document.getElementById("root");
  if (!(root instanceof HTMLElement)) throw new Error("Branespace setup root was not found.");
  let operations: StorageSetupOperations | undefined;
  const [active, setActive] = createSignal<StorageSetupOperations>();
  const [handoffConfirmed, setHandoffConfirmed] = createSignal(false);
  let retired = false;
  const retire = () => { if (!retired) { retired = true; operations?.dispose(); } };
  const pagehide = () => { retire(); setActive(undefined); };
  // Fence the page before a one-use exchange can be in flight. A response
  // arriving after navigation must never restore setup custody in browser history.
  window.addEventListener("pagehide", pagehide);
  try {
    const authority = await redeemStorageSetupAuthority(launch);
    if (retired) authority.dispose();
    else {
      try { operations = createStorageSetupOperations(authority); setActive(operations); }
      catch { authority.dispose(); }
    }
  } catch { /* A lost exchange is not replayed; native re-open issues new authority. */ }
  root.replaceChildren();
  try {
    return render(() => {
      // The page owns session custody. Replacing a presentation (including a
      // development hot update) must not revoke the shared setup credentials.
      onCleanup(() => { window.removeEventListener("pagehide", pagehide); retire(); });

      // Once pagehide clears the setup view, a confirmed handoff needs no new link.
      return <Show when={active()} keyed fallback={handoffConfirmed()
        ? <main class="storage-setup-launcher"><h1>Storage setup is complete</h1><p>You can close this tab.</p></main>
        : <StorageSetup />}>
        {session => <StorageSetup operations={session} onHandoffConfirmed={() => setHandoffConfirmed(true)} />}
      </Show>;
    }, root);
  } catch (error) {
    window.removeEventListener("pagehide", pagehide); retire(); throw error;
  }
}
