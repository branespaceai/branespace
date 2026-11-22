import { Button, DropdownMenu, Icon } from "@brane-uikit";
import { For, Show, createSignal, createUniqueId, onMount } from "solid-js";
import type { PluginRegistrySource } from "../../../../contracts/plugins/pluginRegistry";
import { RegistryPriorityField } from "./RegistryPresentation";
import type { RegistryManagerController } from "./registryManagerController";

export function OnboardingRegistryTable(props: { manager: RegistryManagerController }) {
  const {
    sources, busy, editSourceId, editDisplayName, setEditDisplayName,
    editPriority, setEditPriority, editEnabled, setEditEnabled,
    cancelSourceEdit, saveSourceEdit,
  } = props.manager;
  return (
    <Show when={sources().length > 0}>
      <div class="registry-inventory">
        <div class="system-inventory__scroll registry-inventory__scroll" tabIndex={0} aria-label="Found registry sources">
          <table class="system-inventory__table registry-inventory__table onboarding-registry-table">
            <caption class="system-visually-hidden">Found registry sources</caption>
            <thead><tr>
              <th scope="col">Registry</th><th scope="col">Endpoint</th><th scope="col">Priority</th>
              <th scope="col">Status</th><th scope="col" class="onboarding-registry-actions">Actions</th>
            </tr></thead>
            <For each={sources()}>{(source) => (
              <tbody>
                <tr data-registry-source-id={source.sourceId}>
                  <th scope="row"><div class="registry-inventory__identity">
                    <div><strong>{source.displayName}</strong><code title={source.registryId}>{source.registryId}</code></div>
                  </div></th>
                  <td><code class="registry-inventory__endpoint" title={source.baseUrl}>{source.baseUrl}</code></td>
                  <td>{source.priority}</td>
                  <td><span class={`registry-state ${source.enabled ? "is-enabled" : ""}`}>{source.enabled ? "Enabled" : "Disabled"}</span></td>
                  <td class="onboarding-registry-actions">
                    <RegistryRowMenu source={source} manager={props.manager} />
                  </td>
                </tr>
                <Show when={editSourceId() === source.sourceId}>
                  <tr><td colSpan={5}><div class="registry-source-edit" aria-label={`Edit ${source.displayName}`}>
                    <label>
                      <span>Display name</span>
                      <input class="br-input"
                        aria-label="Registry display name"
                        value={editDisplayName()}
                        disabled={busy()}
                        onInput={(event) => setEditDisplayName(event.currentTarget.value)}
                      />
                    </label>
                    <RegistryPriorityField value={editPriority()} onChange={setEditPriority} disabled={busy()} />
                    <label class="registry-checkbox registry-source-edit__wide">
                      <input class="br-native-choice"
                        aria-label="Registry enabled"
                        type="checkbox"
                        checked={editEnabled()}
                        disabled={busy()}
                        onChange={(event) => setEditEnabled(event.currentTarget.checked)}
                      />
                      Enabled for catalog browsing
                    </label>
                    <div class="registry-source-edit__actions">
                      <Button variant="secondary" class="system-action" type="button" disabled={busy()} onClick={() => void saveSourceEdit(source)}>
                        Save source revision
                      </Button>
                      <Button variant="quiet" class="system-action system-action--quiet" type="button" disabled={busy()} onClick={cancelSourceEdit}>
                        Cancel edit
                      </Button>
                    </div>
                  </div></td></tr>
                </Show>
              </tbody>
            )}</For>
          </table>
        </div>
      </div>
    </Show>
  );
}

function RegistryRowMenu(props: { source: PluginRegistrySource; manager: RegistryManagerController }) {
  const { busy, editSourceId, deleteConfirmation, beginSourceEdit, toggleSource, openCatalog, removeSource } = props.manager;
  const [portalOwner, setPortalOwner] = createSignal<HTMLElement>();
  const [menuOpen, setMenuOpen] = createSignal(false);
  const detailsId = `registry-details-${createUniqueId()}`;
  let trigger!: HTMLButtonElement;
  onMount(() => setPortalOwner(trigger.closest<HTMLElement>('[role="dialog"], [role="alertdialog"]') ?? document.body));
  return (
    <DropdownMenu open={menuOpen()} onOpenChange={setMenuOpen} modal={false} placement="bottom-end" gutter={6} fitViewport>
      <DropdownMenu.Trigger as={Button} variant="quiet" size="small" class="br-icon-button"
        ref={trigger} aria-label={`Actions and details for ${props.source.displayName}`}>
        <Icon name="more" />
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal mount={portalOwner()}>
        <DropdownMenu.Content class="br-popup br-menu registry-row-menu" aria-label={`Actions for ${props.source.displayName}`}>
          <DropdownMenu.Item class="br-menu-item" disabled={busy() || editSourceId() === props.source.sourceId}
            onSelect={() => beginSourceEdit(props.source)}>Edit source</DropdownMenu.Item>
          <DropdownMenu.Item class="br-menu-item" disabled={busy()}
            onSelect={() => void toggleSource(props.source)}>{props.source.enabled ? "Disable" : "Enable"}</DropdownMenu.Item>
          <DropdownMenu.Item class="br-menu-item" disabled={busy() || !props.source.enabled} closeOnSelect={false}
            onSelect={() => { setMenuOpen(false); trigger.focus(); openCatalog(props.source); }}>Browse catalog</DropdownMenu.Item>
          <DropdownMenu.Separator class="br-menu-separator" />
          <DropdownMenu.Sub gutter={6} fitViewport overlap>
            <DropdownMenu.SubTrigger class="br-menu-item"><span>Details</span><Icon name="right" /></DropdownMenu.SubTrigger>
            <DropdownMenu.Portal mount={portalOwner()}>
              <DropdownMenu.SubContent class="br-popup br-menu registry-row-details" aria-label="Registry details" aria-describedby={detailsId}>
                <dl id={detailsId}>
                  <div><dt>Registry</dt><dd>{props.source.displayName}</dd></div>
                  <div><dt>Registry ID</dt><dd><code>{props.source.registryId}</code></dd></div>
                  <div><dt>Source</dt><dd><code>{props.source.baseUrl}</code></dd></div>
                  <div><dt>Identity</dt><dd><code>{props.source.identityDigest}</code></dd></div>
                  <div><dt>Priority</dt><dd>{props.source.priority}</dd></div>
                  <div><dt>Revision</dt><dd><code>{props.source.revision}</code></dd></div>
                  <div><dt>Acquisition</dt><dd>{props.source.acquisitionUnavailableReason}</dd></div>
                </dl>
              </DropdownMenu.SubContent>
            </DropdownMenu.Portal>
          </DropdownMenu.Sub>
          <DropdownMenu.Separator class="br-menu-separator" />
          <DropdownMenu.Item class="br-menu-item" disabled={busy()}
            onSelect={() => void removeSource(props.source)}>
            {deleteConfirmation() === props.source.sourceId ? "Confirm removal" : "Remove"}
          </DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu>
  );
}
