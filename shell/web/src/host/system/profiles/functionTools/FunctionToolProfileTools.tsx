import { ProfileDisclosure, ProfileIconAction } from "../configuration/ProfileControls";
import { UiKeyValueTable } from "../../../ui/UiPrimitives";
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
    <ProfileDisclosure class="profile-selected-tools" title={`Selected tools · ${props.profile.functionToolBindings.length}`}>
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
                      <ProfileIconAction icon="info" label={`Details for ${tool.publicName}`}
                        aria-expanded={expanded() === tool.bindingId}
                        aria-controls={`${detailsId}-${tool.bindingId}`}
                        onClick={() => setExpanded(expanded() === tool.bindingId ? undefined : tool.bindingId)} />
                    </td>
                  </tr>
                  <Show when={expanded() === tool.bindingId}>
                    <tr><td colSpan={3}>
                      <section id={`${detailsId}-${tool.bindingId}`} aria-label={`${tool.publicName} details`}>
                        <UiKeyValueTable label="Tool details" compact>
                          <tr><th scope="row">Source ID</th><td>{tool.sourceId}</td></tr>
                          <tr><th scope="row">Definition</th><td>{toolDefinitionLabel(tool)}</td></tr>
                        </UiKeyValueTable>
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
    </ProfileDisclosure>
  );
}
