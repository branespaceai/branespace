import { Button, DialogWindow, DropdownMenu } from "@brane-uikit";
import { For, Show, createEffect, createSignal, onCleanup, untrack, type JSX } from "solid-js";
import { Portal } from "solid-js/web";
import type { ManagedContext, ManagedContextOperations } from "../../../contracts/onboarding/managedContexts";
import type { ManagedQueueOperations } from "../../../contracts/onboarding/managedQueue";
import type { ManagedConversationOperations } from "../../../contracts/onboarding/managedConversations";
import { UiAlert } from "../../ui/UiPrimitives";
import { ManagedConversationWorkspace } from "./ManagedConversationWorkspace";

/** The local home is always an explicit choice, never a fallback for managed failure. */
export function WorkspaceContextHost(props: {
  contexts?: ManagedContextOperations; conversations?: ManagedConversationOperations; queue?: ManagedQueueOperations;
  selectorMount?: HTMLElement; tabMount?: HTMLElement;
  onContextChange?: (managed: boolean) => void;
  personal: () => JSX.Element;
}) {
  const [rows, setRows] = createSignal<readonly ManagedContext[]>([]);
  const [selectedId, setSelectedId] = createSignal<string>();
  const [target, setTarget] = createSignal<{ id?: string }>();
  const [loading, setLoading] = createSignal(false);
  const [unavailable, setUnavailable] = createSignal(false);
  const [identityUnavailable, setIdentityUnavailable] = createSignal(false);
  let sequence = 0;
  let disposed = false;
  let query: AbortController | undefined;
  const selected = () => rows().find(row => row.context_id === selectedId());
  async function refresh() {
    query?.abort(); const abort = new AbortController(); query = abort;
    const request = ++sequence; const operations = props.contexts;
    if (!operations) { setRows([]); setUnavailable(true); return; }
    setLoading(true);
    try {
      const result = await operations.list({ signal: abort.signal });
      if (disposed || request !== sequence || abort.signal.aborted) return;
      setRows(prior => result.map(row => prior.find(previous => JSON.stringify(previous) === JSON.stringify(row)) ?? row)); setUnavailable(false); setIdentityUnavailable(false);
    } catch (reason) {
      if (!disposed && request === sequence && !abort.signal.aborted) { setRows([]); setUnavailable(true);
        setIdentityUnavailable(!!reason && typeof reason === "object" && "detailCode" in reason && reason.detailCode === "managed_context.identity_unavailable"); }
    } finally { if (!disposed && request === sequence) setLoading(false); }
  }
  createEffect(() => { props.contexts; props.conversations; untrack(() => { setRows([]); void refresh(); }); });
  createEffect(() => props.onContextChange?.(selectedId() !== undefined));
  onCleanup(() => { disposed = true; sequence += 1; query?.abort(); });
  function choose(id?: string) { if (id !== selectedId()) setTarget({ id }); }
  function Selector() {
    return <DropdownMenu onOpenChange={open => { if (open) void refresh(); }} placement="bottom-start">
      <DropdownMenu.Trigger as={Button} variant="secondary" aria-label="Choose workspace">{selectedId() ? selected()?.configuration.context_id ?? "Managed workspace" : "Personal"}</DropdownMenu.Trigger>
      <DropdownMenu.Portal><DropdownMenu.Content class="br-popup br-menu managed-context-menu">
        <DropdownMenu.Item class="br-menu-item" onSelect={() => choose()}>Personal</DropdownMenu.Item>
        <For each={rows()}>{row => <DropdownMenu.Item class="br-menu-item" onSelect={() => choose(row.context_id)}>{row.configuration.context_id} · {row.configuration.service_origin}{row.state === "left" ? " (left)" : ""}</DropdownMenu.Item>}</For>
        <Show when={loading()}><p role="status">Loading workspaces…</p></Show>
        <Show when={unavailable()}><p role="status">{identityUnavailable() ? "Managed sign-in is unavailable in this Core installation." : "Managed workspaces are unavailable."}</p></Show>
      </DropdownMenu.Content></DropdownMenu.Portal>
    </DropdownMenu>;
  }
  return <>
    <Show when={props.selectorMount}>
      {mount => <Portal mount={mount()}><Selector /></Portal>}
    </Show>
    <Show when={!selectedId()} keyed>{_personal => props.personal()}</Show>
    <Show when={selectedId()} keyed>
      {_contextId => <Show when={selected()} keyed fallback={<section class="managed-workspace" aria-label="Managed workspace unavailable">
        <UiAlert severity="warning">This managed workspace cannot currently be opened. Refresh its saved configuration or choose Personal explicitly.</UiAlert>
        <Button variant="secondary" onClick={() => void refresh()}>Refresh workspaces</Button>
      </section>}>
        {context => <ManagedConversationWorkspace context={context} operations={props.conversations} queue={props.queue} tabMount={props.tabMount} />}
      </Show>}
    </Show>
    <Show when={target()}>{destination => <DialogWindow title="Switch workspace?" role="alertdialog" size="small"
      dismissOnOutside={false} onClose={() => setTarget(undefined)}>
      <p>Unsent text in the current view will be cleared. Saved conversations remain in their workspace. Any unfinished sign-in in this view will be cancelled; work already sent may continue.</p>
      <div class="br-dialog__actions"><Button variant="secondary" autofocus onClick={() => setTarget(undefined)}>Cancel</Button><Button onClick={() => { setSelectedId(destination().id); setTarget(undefined); }}>Switch workspace</Button></div>
    </DialogWindow>}</Show>
  </>;
}
