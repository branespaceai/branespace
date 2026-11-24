import { Button } from "@brane-uikit";
import { For, Show, createEffect, createSignal, onCleanup } from "solid-js";
import type { ManagedContext, ManagedContextOperations } from "../../../contracts/onboarding/managedContexts";
import { UiAlert, UiLoadingIndicator } from "../../ui/UiPrimitives";

export function SystemBraneIdPanel(props: {
  operations?: ManagedContextOperations; active: boolean; refreshKey?: number;
  onOpenHosts: () => void; onOpenRegistries: () => void;
}) {
  const [contexts, setContexts] = createSignal<readonly ManagedContext[]>();
  const [error, setError] = createSignal(false);
  let generation = 0;
  createEffect(() => {
    const active = props.active, operations = props.operations; props.refreshKey;
    const current = ++generation; setContexts(undefined); setError(false);
    if (!active || !operations) return;
    void operations.list().then(value => {
      if (generation === current) setContexts(value.filter(context => context.state === "active"));
    }).catch(() => { if (generation === current) setError(true); });
  });
  onCleanup(() => { generation++; });
  return <section class="managed-hosts__section" aria-label="braneID">
    <header class="managed-hosts__bar">
      <div><h3>Workspace sign-in</h3><p>Personal Branespace works without a braneID account.</p></div>
      <Button variant="secondary" size="small" onClick={props.onOpenHosts}>Manage workspaces</Button>
    </header>
    <section class="managed-hosts__identities" aria-label="Connected identity services">
      <Show when={props.operations && contexts() === undefined && !error()}><UiLoadingIndicator label="Loading connected identity services…" /></Show>
      <Show when={error() || !props.operations}><UiAlert severity="warning">Identity services could not be loaded. Check your workspace connections.</UiAlert></Show>
      <Show when={contexts()?.length === 0}><p>No workspaces connected to an identity service.</p></Show>
      <For each={contexts()}>{context => {
        const issuer = safeIssuer(context.configuration.issuer);
        return <div class="managed-hosts__identity">
          <div><strong>{context.configuration.service_origin}</strong><small>{issuer ?? "Identity service unavailable"}</small></div>
          <Show when={issuer}>{url => <a class="br-button" data-variant="secondary" href={url()} target="_blank" rel="noopener noreferrer">Open identity service</a>}</Show>
        </div>;
      }}</For>
    </section>
    <nav class="managed-hosts__links" aria-label="Related settings">
      <a class="br-button" data-variant="quiet" href="https://id.branespace.ai" target="_blank" rel="noopener noreferrer">Official braneID site</a>
      <Button variant="quiet" onClick={props.onOpenRegistries}>Plugin registries</Button>
    </nav>
  </section>;
}

function safeIssuer(value: string): string | undefined {
  try {
    const url = new URL(value);
    if (url.username || url.password || url.search || url.hash) return;
    const loopback = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
    if (url.protocol !== "https:" && !(loopback && url.protocol === "http:")) return;
    return url.href;
  } catch { return; }
}
