import { Button } from "@brane-uikit";
import { For, Show } from "solid-js";
import { UiAlert } from "../ui/UiPrimitives";
import type { OnboardingWizardViewModel } from "./OnboardingWizardView";

export function MissingPluginSources(props: { model: OnboardingWizardViewModel }) {
  const model = props.model;
  return (
    <Show when={model.missingSource().length > 0}>
      <UiAlert severity="warning" title="Required local plugins are unavailable"
        class="onboarding__notice"
        actions={<Button variant="secondary" disabled={model.busy()}
          onClick={() => void model.refreshSources()}>Check again</Button>}
      >
        <p>Setup needs these plugins before you can configure models:</p>
        <ul><For each={model.missingSource()}>{(plugin) => <li>{plugin.label}</li>}</For></ul>
        <p>Restore the plugin sources and restart Branespace with their source directories enabled,
          then check again. If someone manages this installation, ask them to repair it.
          Connecting a registry cannot restore these files; registry downloads are not available yet.</p>
        <details>
          <summary>Source setup details</summary>
          <p>Add the directory containing each plugin folder to the server command with
            {" "}<code>--plugin-source-root /path/to/plugin/catalog</code>.</p>
          <Show when={model.missingSource().some((plugin) => plugin.pluginId === "ai.branespace.provider.computer.local_macos")}>
            <p>The local macOS computer provider is in the
              {" "}<code>agentic_computer_resource_local/plugins</code> directory.</p>
          </Show>
          <ul><For each={model.missingSource()}>{(plugin) => <li><code>{plugin.pluginId}</code></li>}</For></ul>
        </details>
      </UiAlert>
    </Show>
  );
}
