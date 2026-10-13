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
  return <section class="managed-hosts__section" aria-label="braneID and ecosystem">
    <header class="managed-hosts__heading">
      <h3>Your identity, when you need it</h3>
      <p>Personal Branespace works without a braneID account. A managed host uses the identity service chosen by its administrator, which may run on your organization’s network.</p>
    </header>
    <section class="managed-hosts__group" aria-label="Managed sign-in">
      <h4>Managed host sign-in</h4>
      <p>Import your administrator’s host configuration to sign in or reconnect. Account access is currently provisioned by the ID administrator; public self-registration is not enabled.</p>
      <Button variant="primary" onClick={props.onOpenHosts}>Connect or sign in to a host</Button>
      <Show when={props.operations && contexts() === undefined && !error()}><UiLoadingIndicator label="Loading connected identity services…" /></Show>
      <Show when={error() || !props.operations}><UiAlert severity="info">Connected identity services could not be loaded. Open Hosts to check your connections.</UiAlert></Show>
      <Show when={contexts()?.length === 0}><p class="br-caption">No managed identity connections saved on this device.</p></Show>
      <For each={contexts()}>{context => <div class="managed-hosts__identity">
        <span>{context.configuration.service_origin}</span>
        <span class="br-caption">Identity service: {context.configuration.issuer}</span>
        <Show when={safeIssuer(context.configuration.issuer)}>{url => <a class="br-button" data-variant="secondary" href={url()} target="_blank" rel="noopener noreferrer">Open identity service</a>}</Show>
      </div>}</For>
    </section>
    <section class="managed-hosts__group" aria-label="Global ecosystem">
      <h4>Branespace ecosystem</h4>
      <p>The official braneID service is planned at id.branespace.ai. Opening an ID website does not link this Personal Core or grant access to its data.</p>
      <div class="managed-hosts__actions">
        <a class="br-button" data-variant="secondary" href="https://id.branespace.ai" target="_blank" rel="noopener noreferrer">Open official braneID</a>
        <Button variant="secondary" onClick={props.onOpenRegistries}>Manage plugin registries</Button>
      </div>
      <p class="br-caption">Public plugin publishing and future communication between people and agents will use braneID. These account-linking features are not available in this Shell yet.</p>
    </section>
    <Show when={import.meta.env.DEV}>
      <section class="managed-hosts__group" aria-label="Local ID development">
        <h4>Local development</h4>
        <p>Run the ID application and its backend from the public-web project to use the local account page.</p>
        <a class="br-button" data-variant="secondary" href="http://127.0.0.1:5181/sign-in" target="_blank" rel="noopener noreferrer">Open local braneID</a>
        <p class="br-caption">Requires the local ID servers to be running. Signing in here does not create a managed-host connection.</p>
      </section>
    </Show>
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
