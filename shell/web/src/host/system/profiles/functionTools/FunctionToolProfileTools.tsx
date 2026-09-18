import { For, Show, createSignal, createUniqueId } from "solid-js";
import type { FunctionToolProfile, FunctionToolProfileOperations } from "../../../../contracts/functionTools/functionTools";
import { FunctionToolLeafDependents } from "./FunctionToolLeafDependents";
import { toolDefinitionLabel, toolEffectLabel } from "./FunctionToolSelectionFields";

/** Saved tool metadata, separate from the permissions that currently need action. */
export function FunctionToolProfileTools(props: {
  readonly profile: FunctionToolProfile;
  readonly operations?: FunctionToolProfileOperations;
}) {
  const [expanded, setExpanded] = createSignal<string>();
  const detailsId = createUniqueId();
  return (
    <details class="profile-selected-tools">
      <summary>Selected tools · {props.profile.functionToolBindings.length}</summary>
      <div class="profile-selected-tools__scroll">
        <table aria-label="Selected profile tools">
          <thead><tr><th>Tool</th><th>Risk</th><th><span class="profile-selected-tools__sr">Details</span></th></tr></thead>
          <tbody>
            <For each={props.profile.functionToolBindings}>
              {(tool) => (
                <>
                  <tr>
                    <td><strong>{tool.publicName}</strong><small>{toolEffectLabel(tool)}</small></td>
                    <td class="profile-selected-tools__risk">{tool.riskClass}</td>
                    <td>
                      <button type="button" class="system-action system-action--quiet"
                        aria-label={`Details for ${tool.publicName}`}
                        aria-expanded={expanded() === tool.bindingId}
                        aria-controls={`${detailsId}-${tool.bindingId}`}
                        onClick={() => setExpanded(expanded() === tool.bindingId ? undefined : tool.bindingId)}>
                        {expanded() === tool.bindingId ? "Hide details" : "Details"}
                      </button>
                    </td>
                  </tr>
                  <Show when={expanded() === tool.bindingId}>
                    <tr><td colSpan={3}>
                      <section id={`${detailsId}-${tool.bindingId}`} aria-label={`${tool.publicName} details`}>
                        <dl>
                          <div><dt>Source ID</dt><dd>{tool.sourceId}</dd></div>
                          <div><dt>Definition</dt><dd>{toolDefinitionLabel(tool)}</dd></div>
                        </dl>
                        <Show when={tool.sourceClass === "remote_mcp"}>
                          <FunctionToolLeafDependents profile={props.profile} tool={tool} operations={props.operations} />
                        </Show>
                      </section>
                    </td></tr>
                  </Show>
                </>
              )}
            </For>
          </tbody>
        </table>
      </div>
    </details>
  );
}
