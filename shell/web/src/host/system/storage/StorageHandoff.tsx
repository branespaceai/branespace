import { Button } from "@brane-uikit";
import { createSignal, onCleanup, onMount } from "solid-js";
import { fetchAbout } from "../../../bridge/operational/aboutClient";

// Setup has acknowledged Continue and retired its authority. Only the replacement
// Core serves About on this same origin. Checking it never repeats Continue.
export function StorageHandoff() {
  const [phase, setPhase] = createSignal<"starting" | "ready" | "waiting" | "opening">("starting");
  let probe: AbortController | undefined;
  let timer: number | undefined;
  let deadline: number | undefined;

  function stopChecking() {
    probe?.abort();
    window.clearTimeout(timer);
    window.clearTimeout(deadline);
  }
  function check() {
    stopChecking();
    setPhase("starting");
    const request = probe = new AbortController();
    deadline = window.setTimeout(() => { stopChecking(); setPhase("waiting"); }, 120_000);
    async function read() {
      try {
        await fetchAbout(request.signal);
        if (request.signal.aborted) return;
        window.clearTimeout(deadline);
        setPhase("ready");
      } catch {
        if (!request.signal.aborted) timer = window.setTimeout(() => void read(), 1_500);
      }
    }
    void read();
  }
  function activate() {
    if (phase() === "waiting") { check(); return; }
    if (phase() !== "ready") return;
    setPhase("opening");
    // A user can cancel navigation while the old document stays mounted.
    timer = window.setTimeout(() => setPhase("ready"), 10_000);
    try { window.location.assign("/"); }
    catch { stopChecking(); setPhase("ready"); }
  }
  onMount(() => {
    check();
    const restored = (event: PageTransitionEvent) => { if (event.persisted) check(); };
    window.addEventListener("pageshow", restored);
    onCleanup(() => { stopChecking(); window.removeEventListener("pageshow", restored); });
  });
  const pending = () => phase() === "starting" || phase() === "opening";
  return <>
    <p role="status" aria-live="polite">{{ starting: "Storage setup is complete. Starting your workspace…",
      ready: "Your workspace is ready. You can also open it in this tab.",
      waiting: "Your database is ready. The workspace has not answered yet. Check again or open Branespace from the desktop app.",
      opening: "Opening your workspace in this tab…" }[phase()]}</p>
    <Button variant="primary" class="ui-async-button" disabled={pending()} aria-busy={pending()} onClick={activate}>
      {{ starting: "Opening Branespace…", opening: "Opening Branespace…", ready: "Open Branespace", waiting: "Check workspace status" }[phase()]}
      <span class="ui-async-button__spinner" aria-hidden="true" hidden={!pending()} />
    </Button>
  </>;
}
