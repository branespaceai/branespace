import { Accordion, Button, Icon } from "@brane-uikit";
import { For, Show, createSignal, createUniqueId, onCleanup } from "solid-js";
import type { StorageSetupChoice } from "../../../contracts/onboarding/storageSetup";
import { UiTooltip } from "../../ui/UiPrimitives";
import { storageSetupGuide } from "./storageSetupGuides";

function SetupScript(props: { title: string; sql: string }) {
  const titleId = createUniqueId();
  const [copyState, setCopyState] = createSignal<"idle" | "copying" | "copied" | "failed">("idle");
  let disposed = false;
  onCleanup(() => { disposed = true; });
  async function copy() {
    if (copyState() === "copying") return;
    setCopyState("copying");
    try {
      await navigator.clipboard.writeText(props.sql);
      if (!disposed) setCopyState("copied");
    } catch { if (!disposed) setCopyState("failed"); }
  }
  return <div class="storage-setup__script">
    <div class="storage-setup__script-toolbar">
      <span id={titleId}>SQL · {props.title}</span>
      <UiTooltip label="Copy SQL to clipboard">{descriptionId =>
        <Button type="button" variant="quiet" class="br-icon-button" aria-label={`Copy SQL: ${props.title}`}
          aria-describedby={descriptionId} aria-busy={copyState() === "copying"} disabled={copyState() === "copying"}
          onClick={() => void copy()}><Icon name="copy" /></Button>
      }</UiTooltip>
    </div>
    <pre tabindex={0} aria-labelledby={titleId}><code>{props.sql}</code></pre>
    <p class="storage-setup__copy-status" role="status" aria-live="polite">
      {copyState() === "copied" ? "Copied SQL to clipboard." : copyState() === "failed" ? "Could not copy. Select the SQL and copy it manually." : ""}
    </p>
  </div>;
}

export function StorageSetupHelp(props: { choice: StorageSetupChoice }) {
  return <Show when={storageSetupGuide(props.choice)} keyed>{guide =>
    <Accordion class="br-accordion storage-setup__help" collapsible>
      <Accordion.Item class="br-accordion__item" value="help-setup">
        <Accordion.Header class="br-accordion__heading">
          <Accordion.Trigger class="br-accordion__trigger">Help &amp; Setup<Icon name="plus" /></Accordion.Trigger>
        </Accordion.Header>
        <Accordion.Content class="br-accordion__content"><div class="storage-setup__help-content">
          <p>{guide.introduction}</p>
          <Show when={guide.formValues}>
            <p>Run these fresh-destination examples as a DBA. Replace all &lt;…&gt; placeholders, use different strong passwords, and adapt the sample names to match your form.</p>
            <p>{guide.formValues}</p>
          </Show>
          <For each={guide.sections}>{section => <section class="storage-setup__help-section">
            <h3>{section.title}</h3>
            <p>{section.description}</p>
            <Show when={section.sql}>{sql => <SetupScript title={section.title} sql={sql()} />}</Show>
          </section>}</For>
          <Show when={guide.formValues}><p>Use verified TLS for network or managed connections. Personal setup can explicitly use Local TCP only for a database on this computer. Test connection checks access; it does not create tables or save passwords.</p></Show>
          <Show when={guide.references?.length}><nav aria-label="Database setup documentation" class="storage-setup__help-links">
            <For each={guide.references}>{reference => <a href={reference.url} target="_blank" rel="noopener noreferrer">{reference.label}</a>}</For>
          </nav></Show>
        </div></Accordion.Content>
      </Accordion.Item>
    </Accordion>
  }</Show>;
}
