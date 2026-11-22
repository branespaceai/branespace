import { Button, Icon, type IconName } from "@brane-uikit";
import { For, Show } from "solid-js";
import {
  UiAlert,
  UiKeyValueTable,
  UiLoadingIndicator,
  UiTooltip,
} from "../../../ui/UiPrimitives";
import { createRegistryManagerController, type RegistryManagerProps } from "./registryManagerController";
import {
  InfoIcon,
  RefreshIcon,
  RegistryIcon,
  RegistrySubdialog,
  RegistryCatalogDialog,
  RegistryPriorityField,
} from "./RegistryPresentation";

import { OnboardingRegistryTable } from "./OnboardingRegistryTable";

function RegistryRowAction(props: {
  readonly label: string;
  readonly registryName: string;
  readonly icon: IconName;
  readonly primary?: boolean;
  readonly destructive?: boolean;
  readonly disabled: boolean;
  readonly onClick: () => void;
}) {
  return <UiTooltip label={props.label}>
    {(descriptionId) => <Button variant={props.primary ? "primary" : "quiet"} size="small"
      class={`br-icon-button${props.destructive ? " registry-inventory__delete" : ""}`}
      aria-label={`${props.label}: ${props.registryName}`} aria-describedby={descriptionId}
      disabled={props.disabled} onClick={props.onClick}>
      <Icon name={props.icon} />
    </Button>}
  </UiTooltip>;
}

export function RegistryManager(props: RegistryManagerProps) {
  const manager = createRegistryManagerController(props);
  const {
    listing,
    selection,
    customUrl,
    allowInsecureHttp,
    checked,
    busy,
    loadingSources,
    checking,
    localOnly,
    error,
    status,
    editDisplayName,
    setEditDisplayName,
    editPriority,
    setEditPriority,
    editEnabled,
    setEditEnabled,
    dialogKind,
    recommendedUrl,
    candidateUrl,
    sources,
    dialogSource,
    checkedSource,
    refreshSources,
    chooseSelection,
    editCustomUrl,
    editInsecure,
    continueWithLocalSources,
    checkRegistry,
    confirmRegistry,
    toggleSource,
    beginSourceEdit,
    saveSourceEdit,
    removeSource,
    openDialog,
    closeDialog,
    openCatalog,
  } = manager;

  if (props.context === "system") {
    return (
      <section
        class="registry-agenda"
        aria-label="Plugin registries"
        aria-busy={busy()}
      >
        <div class="registry-agenda-toolbar">
          <div class="registry-agenda-toolbar__primary">
            <UiTooltip label="Add an official or private registry. Core performs no network request until you explicitly check the source.">
              {(descriptionId) => (
                <Button variant="primary"
                  class="system-action"
                  type="button"
                  aria-describedby={descriptionId}
                  disabled={props.operations === undefined || busy()}
                  onClick={() => openDialog("add")}
                >
                  Add registry
                </Button>
              )}
            </UiTooltip>
          </div>
          <div class="registry-agenda-toolbar__actions">
            <UiTooltip
              label={listing()?.acquisitionUnavailableReason ??
                "Core validates registry identity before saving a source. Catalog browsing never implies plugin acquisition or installation."}
            >
              {(descriptionId) => (
                <Button variant="quiet" size="small"
                  class="br-icon-button"
                  type="button"
                  aria-label="About plugin registries"
                  aria-describedby={descriptionId}
                >
                  <InfoIcon />
                </Button>
              )}
            </UiTooltip>
            <UiTooltip label="Reload registry sources from Core">
              {(descriptionId) => (
                <Button variant="quiet" size="small"
                  class="br-icon-button"
                  type="button"
                  aria-label="Refresh registry sources"
                  aria-describedby={descriptionId}
                  disabled={props.operations === undefined || busy()}
                  onClick={() => void refreshSources()}
                >
                  <RefreshIcon />
                </Button>
              )}
            </UiTooltip>
          </div>
        </div>

        <Show when={props.operations === undefined}>
          <UiAlert severity="error" role="alert">
            Trusted command authority is required to manage registry sources.
          </UiAlert>
        </Show>
        <Show when={dialogKind() === undefined && error()}>
          {(text) => <UiAlert severity="error" role="alert">{text()}</UiAlert>}
        </Show>
        <Show when={dialogKind() === undefined && status()}>
          {(text) => <UiAlert severity="success" role="status">{text()}</UiAlert>}
        </Show>

        <div class="registry-inventory">
          <Show when={loadingSources()}>
            <UiLoadingIndicator
              class="registry-inventory__empty"
              label="Loading registry sources from Core…"
              variant="linear"
            />
          </Show>
          <Show
            when={sources().length > 0}
            fallback={
              <Show when={!loadingSources()}>
                <div class="registry-inventory__empty">
                  <strong>No registry sources</strong>
                  <span>Add and verify a source to browse its plugin catalog.</span>
                </div>
              </Show>
            }
          >
            <div
              class="system-inventory__scroll registry-inventory__scroll"
              aria-label="Configured registry sources"
              tabIndex={0}
            >
              <table class="system-inventory__table registry-inventory__table">
                <caption class="system-visually-hidden">
                  Configured registry sources
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Registry</th>
                    <th scope="col">Endpoint</th>
                    <th scope="col">Priority</th>
                    <th scope="col">Status</th>
                    <th scope="col" class="registry-inventory__actions-heading">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  <For each={sources()}>
                    {(source) => (
                      <tr data-registry-source-id={source.sourceId}>
                        <td>
                          <div class="registry-inventory__identity">
                            <div>
                              <strong title={source.displayName}>{source.displayName}</strong>
                              <code title={source.registryId}>{source.registryId}</code>
                            </div>
                          </div>
                        </td>
                        <td>
                          <code class="registry-inventory__endpoint" title={source.baseUrl}>
                            {source.baseUrl}
                          </code>
                        </td>
                        <td>{source.priority}</td>
                        <td>
                          <span class={`registry-state ${source.enabled ? "is-enabled" : ""}`}>
                            {source.enabled ? "Enabled" : "Disabled"}
                          </span>
                        </td>
                        <td>
                          <div class="registry-inventory__row-actions">
                            <RegistryRowAction label="Registry details" icon="info" registryName={source.displayName}
                              disabled={busy()} onClick={() => openDialog("details", source)} />
                            <RegistryRowAction label="Edit registry" icon="edit" registryName={source.displayName} primary
                              disabled={busy()} onClick={() => beginSourceEdit(source)} />
                            <RegistryRowAction label={source.enabled ? "Disable registry" : "Enable registry"}
                              icon={source.enabled ? "stop" : "play"} registryName={source.displayName}
                              disabled={busy()} onClick={() => void toggleSource(source)} />
                            <RegistryRowAction label="Browse catalog" icon="grid" registryName={source.displayName}
                              disabled={busy() || !source.enabled} onClick={() => openCatalog(source)} />
                            <RegistryRowAction label="Delete registry" icon="trash" registryName={source.displayName} destructive
                              disabled={busy()} onClick={() => openDialog("delete", source)} />
                          </div>
                        </td>
                      </tr>
                    )}
                  </For>
                </tbody>
              </table>
            </div>
          </Show>
        </div>
        <div class="registry-agenda-summary" aria-label={`${sources().length} registry sources`}>
          <span>Registry sources:</span>
          <strong>{sources().length}</strong>
        </div>

        <Show when={dialogKind() === "add"}>
          <RegistrySubdialog
            title="Add plugin registry"
            description="Choose a Core-recommended source or enter a private registry, then verify its exact identity before saving it."
            onClose={closeDialog}
          >
            <fieldset class="registry-choice" disabled={busy() || props.operations === undefined}>
              <legend>Registry source</legend>
              <label>
                <input class="br-native-choice"
                  type="radio"
                  name="registry-kind-system-dialog"
                  value="recommended"
                  checked={selection() === "recommended"}
                  onChange={() => chooseSelection("recommended")}
                />
                <span>
                  <strong>{listing()?.recommended.displayName ?? "Official Branespace Registry"}</strong>
                  <Show
                    when={recommendedUrl()}
                    fallback={<small>Waiting for Core's recommendation…</small>}
                  >
                    {(url) => <code>{url()}</code>}
                  </Show>
                </span>
              </label>
              <label>
                <input class="br-native-choice"
                  type="radio"
                  name="registry-kind-system-dialog"
                  value="custom"
                  checked={selection() === "custom"}
                  onChange={() => chooseSelection("custom")}
                />
                <span>
                  <strong>Custom registry</strong>
                  <small>Corporate LAN, private network, or another compatible source</small>
                </span>
              </label>
            </fieldset>

            <Show when={selection() === "custom"}>
              <div class="registry-custom-fields">
                <label>
                  <span>Custom registry base URL</span>
                  <input class="br-input"
                    type="url"
                    placeholder="https://registry.company.example"
                    value={customUrl()}
                    disabled={busy()}
                    onInput={(event) => editCustomUrl(event.currentTarget.value)}
                  />
                </label>
                <label class="registry-checkbox">
                  <input class="br-native-choice"
                    type="checkbox"
                    checked={allowInsecureHttp()}
                    disabled={busy()}
                    onChange={(event) => editInsecure(event.currentTarget.checked)}
                  />
                  Allow insecure HTTP for this private or local registry
                </label>
              </div>
            </Show>

            <Show when={error()}>
              {(text) => <UiAlert severity="error" role="alert">{text()}</UiAlert>}
            </Show>
            <Show when={checking()}>
              <UiLoadingIndicator
                class="registry-catalog__loading"
                label="Checking registry identity with Core…"
                variant="linear"
              />
            </Show>
            <Show when={checked()}>
              {(candidate) => (
                <div class="registry-proof" aria-label="Checked registry identity">
                  <h4>{candidate().probe.registryName}</h4>
                  <dl>
                    <div><dt>Registry ID</dt><dd><code>{candidate().probe.registryId}</code></dd></div>
                    <div><dt>Identity digest</dt><dd><code>{candidate().probe.identityDigest}</code></dd></div>
                    <div><dt>Validated endpoint</dt><dd><code>{candidate().probe.baseUrl}</code></dd></div>
                    <div><dt>Catalog API</dt><dd><code>{candidate().probe.apiBaseUrl}</code></dd></div>
                    <div><dt>Protocol</dt><dd>{candidate().probe.protocolVersion}</dd></div>
                    <div><dt>Anonymous catalog</dt><dd>{candidate().probe.anonymousAccess ? "yes" : "no"}</dd></div>
                  </dl>
                  <UiAlert severity="warning">
                    {candidate().kind === "official"
                      ? "Core has no out-of-band release pin for this registry. Confirmation trusts this exact presented identity for metadata browsing only."
                      : "Confirmation pins this custom registry's exact presented identity for metadata browsing only. This is trust on first use."}
                  </UiAlert>
                </div>
              )}
            </Show>

            <div class="registry-subdialog__actions">
              <Button variant="quiet"
                class="system-action system-action--quiet"
                type="button"
                disabled={busy()}
                onClick={closeDialog}
              >
                Cancel
              </Button>
              <Show
                when={checked()}
                fallback={
                  <Button variant="secondary"
                    class="system-action"
                    type="button"
                    disabled={props.operations === undefined || busy() || !candidateUrl()}
                    onClick={() => void checkRegistry()}
                  >
                    Check registry
                  </Button>
                }
              >
                {(candidate) => (
                  <Button variant="secondary"
                    class="system-action"
                    type="button"
                    disabled={
                      busy() ||
                      !candidate().probe.anonymousAccess ||
                      checkedSource()?.enabled === true
                    }
                    onClick={() => void confirmRegistry()}
                  >
                    {checkedSource() === undefined
                      ? "Confirm and add"
                      : checkedSource()?.enabled
                        ? "Already added and enabled"
                        : "Enable existing registry"}
                  </Button>
                )}
              </Show>
            </div>
          </RegistrySubdialog>
        </Show>

        <Show when={dialogKind() === "details" && dialogSource()}>
          {(source) => (
            <RegistrySubdialog
              title={source().displayName}
              description="Core-owned registry source details."
              onClose={closeDialog}
            >
              <UiKeyValueTable label="Registry source details" compact>
                <tr><th scope="row">Registry ID</th><td><code>{source().registryId}</code></td></tr>
                <tr><th scope="row">Kind</th><td>{source().kind}</td></tr>
                <tr><th scope="row">Endpoint</th><td><code>{source().baseUrl}</code></td></tr>
                <tr><th scope="row">Catalog API</th><td><code>{source().apiBaseUrl}</code></td></tr>
                <tr><th scope="row">Protocol</th><td>{source().protocolVersion}</td></tr>
                <tr><th scope="row">Identity digest</th><td><code>{source().identityDigest}</code></td></tr>
                <tr><th scope="row">Anonymous catalog</th><td>{source().anonymousAccess ? "Allowed" : "Authentication required"}</td></tr>
                <tr><th scope="row">Priority</th><td>{source().priority}</td></tr>
                <tr><th scope="row">Revision</th><td><code>{source().revision}</code></td></tr>
                <tr><th scope="row">Status</th><td>{source().enabled ? "Enabled" : "Disabled"}</td></tr>
                <tr><th scope="row">Acquisition</th><td>{source().acquisitionUnavailableReason}</td></tr>
                <Show when={source().trustedKeys.length > 0}>
                  <tr><th scope="row">Presented key fingerprints</th><td>
                    <div class="registry-details-keys">
                      <For each={source().trustedKeys}>
                        {(key) => <code>{key.keyId} · {key.algorithm} · {key.fingerprint}</code>}
                      </For>
                    </div>
                  </td></tr>
                </Show>
              </UiKeyValueTable>
              <div class="registry-subdialog__actions">
                <Button variant="secondary" class="system-action" type="button" onClick={closeDialog}>Close</Button>
              </div>
            </RegistrySubdialog>
          )}
        </Show>

        <Show when={dialogKind() === "edit" && dialogSource()}>
          {(source) => (
            <RegistrySubdialog
              title="Edit registry source"
              description={`Update ${source().displayName} at its current Core revision.`}
              onClose={closeDialog}
            >
              <div class="registry-source-edit" aria-label={`Edit ${source().displayName}`}>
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
              </div>
              <Show when={error()}>
                {(text) => <UiAlert severity="error" role="alert">{text()}</UiAlert>}
              </Show>
              <div class="registry-subdialog__actions">
                <Button variant="quiet" class="system-action system-action--quiet" type="button" disabled={busy()} onClick={closeDialog}>Cancel</Button>
                <Button variant="secondary" class="system-action" type="button" disabled={busy()} onClick={() => void saveSourceEdit(source())}>Save changes</Button>
              </div>
            </RegistrySubdialog>
          )}
        </Show>

        <Show when={dialogKind() === "delete" && dialogSource()}>
          {(source) => (
            <RegistrySubdialog
              title="Delete registry source?"
              description="This removes the source from active catalog selection. It does not erase previously installed plugins."
              danger
              onClose={closeDialog}
            >
              <div class="registry-delete-summary">
                <RegistryIcon />
                <div><strong>{source().displayName}</strong><code>{source().baseUrl}</code></div>
              </div>
              <Show when={error()}>
                {(text) => <UiAlert severity="error" role="alert">{text()}</UiAlert>}
              </Show>
              <div class="registry-subdialog__actions">
                <Button variant="quiet" class="system-action system-action--quiet" type="button" disabled={busy()} onClick={closeDialog}>Cancel</Button>
                <Button variant="danger" class="system-action system-action--danger" type="button" disabled={busy()} onClick={() => void removeSource(source())}>Delete registry</Button>
              </div>
            </RegistrySubdialog>
          )}
        </Show>

        <RegistryCatalogDialog manager={manager} />
      </section>
    );
  }

  return (
    <section
      class={`registry-manager registry-manager--${props.context}`}
      aria-labelledby={`registry-manager-title-${props.context}`}
      aria-busy={busy()}
    >
      <div class="registry-manager__heading">
        <div>
          <p class="system-eyebrow">
            {props.context === "onboarding" ? "Step 1" : "Discovery sources"}
          </p>
          <h3 id={`registry-manager-title-${props.context}`}>
            {props.context === "onboarding"
              ? "Choose a plugin registry"
              : "Plugin registries"}
          </h3>
        </div>
        <Button variant="quiet"
          class="system-action system-action--quiet"
          type="button"
          disabled={props.operations === undefined || busy()}
          onClick={() => void refreshSources()}
        >
          Refresh sources
        </Button>
      </div>

      <Show when={props.operations === undefined}>
        <UiAlert severity="error" role="alert">
          Trusted command authority is required to manage registry sources.
        </UiAlert>
      </Show>

      <Show when={loadingSources()}>
        <UiLoadingIndicator
          class="registry-catalog__loading"
          label="Loading registry sources from Core…"
          variant="linear"
        />
      </Show>

      <fieldset class="registry-choice" disabled={busy() || props.operations === undefined}>
        <legend>Registry source</legend>
        <label>
          <input class="br-native-choice"
            type="radio"
            name={`registry-kind-${props.context}`}
            value="recommended"
            checked={!localOnly() && selection() === "recommended"}
            onChange={() => chooseSelection("recommended")}
          />
          <span>
            <strong>{listing()?.recommended.displayName ?? "Official Branespace Registry"}</strong>
            <Show
              when={recommendedUrl()}
              fallback={<small>Waiting for Core's local recommendation…</small>}
            >
              {(url) => <code>{url()}</code>}
            </Show>
          </span>
        </label>
        <label>
          <input class="br-native-choice"
            type="radio"
            name={`registry-kind-${props.context}`}
            value="custom"
            checked={!localOnly() && selection() === "custom"}
            onChange={() => chooseSelection("custom")}
          />
          <span>
            <strong>Custom registry</strong>
            <small>Corporate LAN, private network, or another compatible source</small>
          </span>
        </label>
      </fieldset>

      <Show when={selection() === "custom"}>
        <div class="registry-custom-fields">
          <label>
            <span>Custom registry base URL</span>
            <input class="br-input"
              type="url"
              placeholder="https://registry.company.example"
              value={customUrl()}
              disabled={busy()}
              onInput={(event) => editCustomUrl(event.currentTarget.value)}
            />
          </label>
          <label class="registry-checkbox">
            <input class="br-native-choice"
              type="checkbox"
              checked={allowInsecureHttp()}
              disabled={busy()}
              onChange={(event) => editInsecure(event.currentTarget.checked)}
            />
            Allow insecure HTTP for this private or local registry
          </label>
        </div>
      </Show>

      <div class="registry-manager__actions">
        <Show when={props.onContinueActionChange === undefined}>
        <Button variant="secondary"
          class="system-action"
          type="button"
          disabled={props.operations === undefined || busy() || !candidateUrl()}
          onClick={() => void checkRegistry()}
        >
          Check registry
        </Button>
        </Show>
        <Show when={props.context === "onboarding" && !localOnly()}>
          <Button variant="quiet"
            class="system-action system-action--quiet"
            type="button"
            disabled={checking() || (busy() && listing() !== undefined)}
            onClick={continueWithLocalSources}
          >
            Continue with local plugin sources only
          </Button>
        </Show>
        <UiTooltip material="glass" label="Next checks the registry you selected. You can review its endpoint and identity before confirming it for catalog browsing. Plugin downloads are not available yet; setup uses plugin files already supplied to this Branespace installation. The local-only option skips registry contact for this session.">
          {(tooltipId) => <Button variant="quiet" class="br-icon-button"
            aria-label="About plugin sources" aria-describedby={tooltipId}><InfoIcon /></Button>}
        </UiTooltip>
      </div>

      <Show when={checking()}>
        <UiLoadingIndicator
          class="registry-catalog__loading"
          label="Checking registry identity with Core…"
          variant="linear"
        />
      </Show>

      <Show when={checked()}>
        {(candidate) => (
          <div class="registry-proof" aria-label="Checked registry identity">
            <h4>{candidate().probe.registryName}</h4>
            <dl>
              <div><dt>Registry ID</dt><dd><code>{candidate().probe.registryId}</code></dd></div>
              <div><dt>Identity digest</dt><dd><code>{candidate().probe.identityDigest}</code></dd></div>
              <div><dt>Core-validated endpoint</dt><dd><code>{candidate().probe.baseUrl}</code></dd></div>
              <div><dt>Core-validated catalog API</dt><dd><code>{candidate().probe.apiBaseUrl}</code></dd></div>
              <div><dt>Protocol</dt><dd>{candidate().probe.protocolVersion}</dd></div>
              <div><dt>Anonymous catalog</dt><dd>{candidate().probe.anonymousAccess ? "yes" : "no"}</dd></div>
            </dl>
            <h5>Presented key fingerprints</h5>
            <Show
              when={candidate().probe.trustedKeys.length > 0}
              fallback={<p>No registry keys were presented.</p>}
            >
              <ul class="registry-keys">
                <For each={candidate().probe.trustedKeys}>
                  {(key) => (
                    <li>
                      <span>{key.keyId} · {key.algorithm} · {key.status}</span>
                      <code>{key.fingerprint}</code>
                    </li>
                  )}
                </For>
              </ul>
            </Show>
            <UiAlert severity="warning">
              {candidate().probe.acquisitionUnavailableReason}
            </UiAlert>
            <Show
              when={candidate().kind === "official"}
              fallback={
                <UiAlert severity="warning">
                  Confirming pins this custom registry's exact presented identity
                  for metadata browsing only. This is trust on first use; it is
                  not publisher, release, or package authentication.
                </UiAlert>
              }
            >
              <UiAlert severity="warning">
                Core has no out-of-band release pin for this official registry.
                Confirmation trusts the exact presented identity for metadata
                browsing only; it is not publisher, release, or package
                authentication.
              </UiAlert>
            </Show>
            <Show when={props.onContinueActionChange === undefined}>
            <Button variant="secondary"
              class="system-action"
              type="button"
              disabled={
                busy() ||
                !candidate().probe.anonymousAccess ||
                checkedSource()?.enabled === true
              }
              onClick={() => void confirmRegistry()}
            >
              {checkedSource() === undefined
                ? "Confirm and add registry"
                : checkedSource()?.enabled
                  ? "Registry already added and enabled"
                  : "Enable existing registry"}
            </Button>
            </Show>
          </div>
        )}
      </Show>

      <Show when={error()}>
        {(text) => <UiAlert severity="error" title="Registry could not be prepared" role="alert">
          <p>{text()}</p>
          <p>Check that the selected registry is running and its address is correct, then retry.
            You can also choose another registry or continue with local plugin sources only.</p>
        </UiAlert>}
      </Show>
      <Show when={status()}>
        {(text) => <UiAlert severity="success" role="status">{text()}</UiAlert>}
      </Show>

      <OnboardingRegistryTable manager={manager} />

      <RegistryCatalogDialog manager={manager} />
    </section>
  );
}
