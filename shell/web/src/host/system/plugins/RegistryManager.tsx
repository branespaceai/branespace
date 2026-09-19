import { For, Show } from "solid-js";
import {
  UiAlert,
  UiLoadingIndicator,
  UiPopoverMenu,
  UiTooltip,
} from "../../ui/UiPrimitives";
import { createRegistryManagerController, type RegistryManagerProps } from "./registryManagerController";
import {
  InfoIcon,
  RefreshIcon,
  RegistryIcon,
  RegistrySubdialog,
} from "./RegistryPresentation";

export function RegistryManager(props: RegistryManagerProps) {
  const {
    listing,
    selection,
    customUrl,
    allowInsecureHttp,
    checked,
    catalog,
    catalogSourceId,
    query,
    setQuery,
    busy,
    loadingSources,
    checking,
    localOnly,
    error,
    status,
    deleteConfirmation,
    editSourceId,
    editDisplayName,
    setEditDisplayName,
    editPriority,
    setEditPriority,
    editEnabled,
    setEditEnabled,
    systemDialog,
    recommendedUrl,
    candidateUrl,
    sources,
    systemSource,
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
    cancelSourceEdit,
    saveSourceEdit,
    removeSource,
    browseSource,
    openSystemDialog,
    closeSystemDialog,
    openSystemCatalog,
  } = createRegistryManagerController(props);

  if (props.context === "system") {
    return (
      <section
        class="registry-agenda"
        aria-label="Plugin registries"
        aria-busy={busy()}
      >
        <div class="registry-agenda-toolbar">
          <div class="registry-agenda-toolbar__primary">
            <div class="registry-agenda-summary" aria-label={`${sources().length} registry sources`}>
              <span>Registry sources</span>
              <strong>{sources().length}</strong>
            </div>
            <UiTooltip label="Add an official or private registry. Core performs no network request until you explicitly check the source.">
              {(descriptionId) => (
                <button
                  class="system-action"
                  type="button"
                  aria-describedby={descriptionId}
                  disabled={props.operations === undefined || busy()}
                  onClick={() => openSystemDialog("add")}
                >
                  Add registry
                </button>
              )}
            </UiTooltip>
          </div>
          <div class="registry-agenda-toolbar__actions">
            <UiTooltip
              label={listing()?.acquisitionUnavailableReason ??
                "Core validates registry identity before saving a source. Catalog browsing never implies plugin acquisition or installation."}
            >
              {(descriptionId) => (
                <button
                  class="registry-icon-action"
                  type="button"
                  aria-label="About plugin registries"
                  aria-describedby={descriptionId}
                >
                  <InfoIcon />
                </button>
              )}
            </UiTooltip>
            <UiTooltip label="Reload registry sources from Core">
              {(descriptionId) => (
                <button
                  class="registry-icon-action"
                  type="button"
                  aria-label="Refresh registry sources"
                  aria-describedby={descriptionId}
                  disabled={props.operations === undefined || busy()}
                  onClick={() => void refreshSources()}
                >
                  <RefreshIcon />
                </button>
              )}
            </UiTooltip>
          </div>
        </div>

        <Show when={props.operations === undefined}>
          <UiAlert severity="error" role="alert">
            Trusted command authority is required to manage registry sources.
          </UiAlert>
        </Show>
        <Show when={systemDialog() === undefined && error()}>
          {(text) => <UiAlert severity="error" role="alert">{text()}</UiAlert>}
        </Show>
        <Show when={systemDialog() === undefined && status()}>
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
                            <RegistryIcon />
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
                            <button
                              class="system-action system-action--quiet"
                              type="button"
                              disabled={busy()}
                              onClick={() => openSystemDialog("details", source)}
                            >
                              Details
                            </button>
                            <button
                              class="system-action system-action--quiet"
                              type="button"
                              disabled={busy()}
                              onClick={() => beginSourceEdit(source)}
                            >
                              Edit
                            </button>
                            <button
                              class="system-action system-action--quiet"
                              type="button"
                              disabled={busy()}
                              onClick={() => void toggleSource(source)}
                            >
                              {source.enabled ? "Disable" : "Enable"}
                            </button>
                            <button
                              class="system-action system-action--quiet"
                              type="button"
                              disabled={busy() || !source.enabled}
                              onClick={() => openSystemCatalog(source)}
                            >
                              Browse
                            </button>
                            <button
                              class="system-action system-action--quiet system-action--danger"
                              type="button"
                              disabled={busy()}
                              onClick={() => openSystemDialog("delete", source)}
                            >
                              Delete
                            </button>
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

        <Show when={systemDialog() === "add"}>
          <RegistrySubdialog
            title="Add plugin registry"
            description="Choose a Core-recommended source or enter a private registry, then verify its exact identity before saving it."
            onClose={closeSystemDialog}
          >
            <fieldset class="registry-choice" disabled={busy() || props.operations === undefined}>
              <legend>Registry source</legend>
              <label>
                <input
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
                <input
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
                  <input
                    type="url"
                    placeholder="https://registry.company.example"
                    value={customUrl()}
                    disabled={busy()}
                    onInput={(event) => editCustomUrl(event.currentTarget.value)}
                  />
                </label>
                <label class="registry-checkbox">
                  <input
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
              <button
                class="system-action system-action--quiet"
                type="button"
                disabled={busy()}
                onClick={closeSystemDialog}
              >
                Cancel
              </button>
              <Show
                when={checked()}
                fallback={
                  <button
                    class="system-action"
                    type="button"
                    disabled={props.operations === undefined || busy() || !candidateUrl()}
                    onClick={() => void checkRegistry()}
                  >
                    Check registry
                  </button>
                }
              >
                {(candidate) => (
                  <button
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
                  </button>
                )}
              </Show>
            </div>
          </RegistrySubdialog>
        </Show>

        <Show when={systemDialog() === "details" && systemSource()}>
          {(source) => (
            <RegistrySubdialog
              title={source().displayName}
              description="Core-owned registry source details."
              onClose={closeSystemDialog}
            >
              <dl class="registry-details-grid">
                <div><dt>Registry ID</dt><dd><code>{source().registryId}</code></dd></div>
                <div><dt>Kind</dt><dd>{source().kind}</dd></div>
                <div><dt>Endpoint</dt><dd><code>{source().baseUrl}</code></dd></div>
                <div><dt>Catalog API</dt><dd><code>{source().apiBaseUrl}</code></dd></div>
                <div><dt>Protocol</dt><dd>{source().protocolVersion}</dd></div>
                <div><dt>Identity digest</dt><dd><code>{source().identityDigest}</code></dd></div>
                <div><dt>Anonymous catalog</dt><dd>{source().anonymousAccess ? "Allowed" : "Authentication required"}</dd></div>
                <div><dt>Priority</dt><dd>{source().priority}</dd></div>
                <div><dt>Revision</dt><dd><code>{source().revision}</code></dd></div>
                <div><dt>Status</dt><dd>{source().enabled ? "Enabled" : "Disabled"}</dd></div>
                <div><dt>Acquisition</dt><dd>{source().acquisitionUnavailableReason}</dd></div>
              </dl>
              <Show when={source().trustedKeys.length > 0}>
                <div class="registry-details-keys">
                  <strong>Presented key fingerprints</strong>
                  <For each={source().trustedKeys}>
                    {(key) => (
                      <code>{key.keyId} · {key.algorithm} · {key.fingerprint}</code>
                    )}
                  </For>
                </div>
              </Show>
              <div class="registry-subdialog__actions">
                <button class="system-action" type="button" onClick={closeSystemDialog}>Close</button>
              </div>
            </RegistrySubdialog>
          )}
        </Show>

        <Show when={systemDialog() === "edit" && systemSource()}>
          {(source) => (
            <RegistrySubdialog
              title="Edit registry source"
              description={`Update ${source().displayName} at its current Core revision.`}
              onClose={closeSystemDialog}
            >
              <div class="registry-source-edit" aria-label={`Edit ${source().displayName}`}>
                <label>
                  <span>Display name</span>
                  <input
                    aria-label="Registry display name"
                    value={editDisplayName()}
                    disabled={busy()}
                    onInput={(event) => setEditDisplayName(event.currentTarget.value)}
                  />
                </label>
                <label>
                  <span>Priority</span>
                  <input
                    aria-label="Registry priority"
                    type="number"
                    min="0"
                    max="1000"
                    step="1"
                    value={editPriority()}
                    disabled={busy()}
                    onInput={(event) => setEditPriority(event.currentTarget.value)}
                  />
                </label>
                <label class="registry-checkbox registry-source-edit__wide">
                  <input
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
                <button class="system-action system-action--quiet" type="button" disabled={busy()} onClick={closeSystemDialog}>Cancel</button>
                <button class="system-action" type="button" disabled={busy()} onClick={() => void saveSourceEdit(source())}>Save changes</button>
              </div>
            </RegistrySubdialog>
          )}
        </Show>

        <Show when={systemDialog() === "delete" && systemSource()}>
          {(source) => (
            <RegistrySubdialog
              title="Delete registry source?"
              description="This removes the source from active catalog selection. It does not erase previously installed plugins."
              danger
              onClose={closeSystemDialog}
            >
              <div class="registry-delete-summary">
                <RegistryIcon />
                <div><strong>{source().displayName}</strong><code>{source().baseUrl}</code></div>
              </div>
              <Show when={error()}>
                {(text) => <UiAlert severity="error" role="alert">{text()}</UiAlert>}
              </Show>
              <div class="registry-subdialog__actions">
                <button class="system-action system-action--quiet" type="button" disabled={busy()} onClick={closeSystemDialog}>Cancel</button>
                <button class="system-action system-action--danger" type="button" disabled={busy()} onClick={() => void removeSource(source())}>Delete registry</button>
              </div>
            </RegistrySubdialog>
          )}
        </Show>

        <Show when={systemDialog() === "catalog" && systemSource()}>
          {(source) => (
            <RegistrySubdialog
              title={`${source().displayName} catalog`}
              description="Descriptive registry metadata only; browsing does not acquire or install plugins."
              wide
              onClose={closeSystemDialog}
            >
              <div class="registry-catalog-search">
                <label>
                  <span>Search catalog</span>
                  <input value={query()} onInput={(event) => setQuery(event.currentTarget.value)} />
                </label>
                <button class="system-action" type="button" disabled={busy()} onClick={() => void browseSource(source())}>Search</button>
              </div>
              <Show when={error()}>
                {(text) => <UiAlert severity="error" role="alert">{text()}</UiAlert>}
              </Show>
              <Show when={busy() && catalog() === undefined}>
                <UiLoadingIndicator
                  class="registry-catalog__loading"
                  label="Loading catalog from Core…"
                  variant="linear"
                />
              </Show>
              <Show when={catalog()}>
                {(page) => (
                  <section class="registry-catalog" aria-label="Registry catalog results">
                    <div class="registry-catalog__summary">
                      <strong>{page().total} plugins</strong>
                      <span>Page {page().page} of {page().totalPages}</span>
                    </div>
                    <div class="registry-catalog__grid">
                      <For each={page().items}>
                        {(plugin) => (
                          <article>
                            <header><h4>{plugin.displayName}</h4><span>{plugin.releaseChannel}</span></header>
                            <code>{plugin.pluginId}</code>
                            <p>{plugin.summary}</p>
                            <p>Acquisition unavailable in this release.</p>
                            <p class="registry-categories">{plugin.categories.join(" · ")}</p>
                            <details class="registry-source-details">
                              <summary>Registry metadata</summary>
                              <dl>
                                <div><dt>Version</dt><dd>{plugin.currentVersion}</dd></div>
                                <div><dt>Publisher claim</dt><dd>{plugin.publisherName} · {plugin.publisherVerification}</dd></div>
                                <div><dt>Trust-mode claim</dt><dd>{plugin.trustMode}</dd></div>
                                <div><dt>Verification claim</dt><dd>{plugin.verification}</dd></div>
                              </dl>
                            </details>
                          </article>
                        )}
                      </For>
                    </div>
                  </section>
                )}
              </Show>
              <div class="registry-subdialog__actions">
                <button class="system-action" type="button" onClick={closeSystemDialog}>Close</button>
              </div>
            </RegistrySubdialog>
          )}
        </Show>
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
          <p>
            Core checks registry identity and trust metadata before saving a
            source. No registry is contacted until you select Check registry.
          </p>
        </div>
        <button
          class="system-action system-action--quiet"
          type="button"
          disabled={props.operations === undefined || busy()}
          onClick={() => void refreshSources()}
        >
          Refresh sources
        </button>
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
          <input
            type="radio"
            name={`registry-kind-${props.context}`}
            value="recommended"
            checked={selection() === "recommended"}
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
          <input
            type="radio"
            name={`registry-kind-${props.context}`}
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
            <input
              type="url"
              placeholder="https://registry.company.example"
              value={customUrl()}
              disabled={busy()}
              onInput={(event) => editCustomUrl(event.currentTarget.value)}
            />
          </label>
          <label class="registry-checkbox">
            <input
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
        <button
          class="system-action"
          type="button"
          disabled={props.operations === undefined || busy() || !candidateUrl()}
          onClick={() => void checkRegistry()}
        >
          Check registry
        </button>
        <Show when={props.context === "onboarding" && !localOnly()}>
          <button
            class="system-action system-action--quiet"
            type="button"
            disabled={checking() || (busy() && listing() !== undefined)}
            onClick={continueWithLocalSources}
          >
            Continue with local plugin sources only
          </button>
        </Show>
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
            <button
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
            </button>
          </div>
        )}
      </Show>

      <Show when={error()}>
        {(text) => <UiAlert severity="error" role="alert">{text()}</UiAlert>}
      </Show>
      <Show when={status()}>
        {(text) => <UiAlert severity="success" role="status">{text()}</UiAlert>}
      </Show>
      <Show when={listing()?.acquisitionAvailable === false}>
        <UiAlert severity="info">
          {listing()?.acquisitionUnavailableReason ??
            "Registry catalogs are available for browsing; acquisition remains disabled."}
        </UiAlert>
      </Show>

      <div class="registry-source-list">
        <For each={sources()}>
          {(source) => (
            <article class="registry-source-card">
              <header>
                <div class="registry-source-card__identity">
                  <RegistryIcon />
                  <div><h4>{source.displayName}</h4><code>{source.registryId}</code></div>
                </div>
                <div class="registry-source-card__tools">
                  <span class={`registry-state ${source.enabled ? "is-enabled" : ""}`}>
                    {source.enabled ? "Enabled" : "Disabled"}
                  </span>
                  <UiPopoverMenu
                    class="registry-card-menu"
                    panelClass="registry-card-menu__panel"
                    label={`Actions and details for ${source.displayName}`}
                    tooltip="Registry actions and details"
                  >
                    {(dismiss) => (
                      <>
                        <p class="entity-card-menu__heading">Registry details</p>
                        <dl>
                          <div><dt>Source</dt><dd><code>{source.baseUrl}</code></dd></div>
                          <div><dt>Identity</dt><dd><code>{source.identityDigest}</code></dd></div>
                          <div><dt>Priority</dt><dd>{source.priority}</dd></div>
                          <div><dt>Revision</dt><dd><code>{source.revision}</code></dd></div>
                          <div><dt>Acquisition</dt><dd>{source.acquisitionUnavailableReason}</dd></div>
                        </dl>
                        <div class="entity-card-menu__divider" />
                        <p class="entity-card-menu__heading">Actions</p>
                        <button
                          role="menuitem"
                          type="button"
                          disabled={busy() || editSourceId() === source.sourceId}
                          onClick={() => {
                            dismiss();
                            beginSourceEdit(source);
                          }}
                        >
                          Edit source
                        </button>
                        <button
                          role="menuitem"
                          type="button"
                          disabled={busy()}
                          onClick={() => {
                            dismiss();
                            void toggleSource(source);
                          }}
                        >
                          {source.enabled ? "Disable" : "Enable"}
                        </button>
                        <button
                          role="menuitem"
                          type="button"
                          disabled={busy() || !source.enabled}
                          onClick={() => {
                            dismiss();
                            void browseSource(source);
                          }}
                        >
                          Browse catalog
                        </button>
                        <button
                          role="menuitem"
                          type="button"
                          disabled={busy()}
                          onClick={() => {
                            dismiss();
                            void removeSource(source);
                          }}
                        >
                          {deleteConfirmation() === source.sourceId
                            ? "Confirm removal"
                            : "Remove"}
                        </button>
                      </>
                    )}
                  </UiPopoverMenu>
                </div>
              </header>
              <div class="registry-source-card__primary">
                <code>{source.baseUrl}</code>
                <span>Priority {source.priority}</span>
              </div>
              <Show when={editSourceId() === source.sourceId}>
                <div class="registry-source-edit" aria-label={`Edit ${source.displayName}`}>
                  <label>
                    <span>Display name</span>
                    <input
                      aria-label="Registry display name"
                      value={editDisplayName()}
                      disabled={busy()}
                      onInput={(event) => setEditDisplayName(event.currentTarget.value)}
                    />
                  </label>
                  <label class="registry-checkbox">
                    <input
                      aria-label="Registry enabled"
                      type="checkbox"
                      checked={editEnabled()}
                      disabled={busy()}
                      onChange={(event) => setEditEnabled(event.currentTarget.checked)}
                    />
                    Enabled for catalog browsing
                  </label>
                  <label>
                    <span>Priority</span>
                    <input
                      aria-label="Registry priority"
                      type="number"
                      min="0"
                      max="1000"
                      step="1"
                      value={editPriority()}
                      disabled={busy()}
                      onInput={(event) => setEditPriority(event.currentTarget.value)}
                    />
                  </label>
                  <div class="registry-source-edit__actions">
                    <button class="system-action" type="button" disabled={busy()} onClick={() => void saveSourceEdit(source)}>
                      Save source revision
                    </button>
                    <button class="system-action system-action--quiet" type="button" disabled={busy()} onClick={cancelSourceEdit}>
                      Cancel edit
                    </button>
                  </div>
                </div>
              </Show>
            </article>
          )}
        </For>
      </div>

      <Show when={catalogSourceId() !== undefined}>
        <div class="registry-catalog-search">
          <label><span>Catalog search</span><input value={query()} onInput={(event) => setQuery(event.currentTarget.value)} /></label>
          <button
            class="system-action system-action--quiet"
            type="button"
            disabled={busy()}
            onClick={() => {
              const source = sources().find((item) => item.sourceId === catalogSourceId());
              if (source !== undefined) void browseSource(source);
            }}
          >
            Search
          </button>
        </div>
      </Show>
      <Show when={catalog()}>
        {(page) => (
          <section class="registry-catalog" aria-label="Registry catalog results">
            <div class="registry-catalog__summary">
              <strong>{page().total} plugins</strong>
              <span>Page {page().page} of {page().totalPages}</span>
            </div>
            <div class="registry-catalog__grid">
              <For each={page().items}>
                {(plugin) => (
                  <article>
                    <header><h4>{plugin.displayName}</h4><span>{plugin.releaseChannel}</span></header>
                    <code>{plugin.pluginId}</code>
                    <p>{plugin.summary}</p>
                    <p>Acquisition unavailable in this release.</p>
                    <p class="registry-categories">{plugin.categories.join(" · ")}</p>
                    <details class="registry-source-details">
                      <summary>Registry metadata</summary>
                      <dl>
                        <div><dt>Version</dt><dd>{plugin.currentVersion}</dd></div>
                        <div><dt>Registry publisher claim</dt><dd>{plugin.publisherName} · {plugin.publisherVerification}</dd></div>
                        <div><dt>Registry trust-mode claim</dt><dd>{plugin.trustMode}</dd></div>
                        <div><dt>Registry verification claim</dt><dd>{plugin.verification}</dd></div>
                      </dl>
                    </details>
                  </article>
                )}
              </For>
            </div>
            <UiAlert severity="warning">
              Catalog results are descriptive metadata only. This Shell does
              not offer acquisition or installation from a registry yet.
            </UiAlert>
          </section>
        )}
      </Show>
    </section>
  );
}
