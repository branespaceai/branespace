import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";

import {
  RelevanceAuthorizationMutationError,
  type RelevanceAuthorizationInspection,
  type RelevanceMaintenanceAuthorizationInspection,
  type RelevanceAuthorizationOperations,
} from "../../contracts/relevance/relevanceAuthorizations";
import { SystemRelevancePermissionsPanel } from "./SystemRelevancePermissionsPanel";

const SESSION_ID = "11111111-1111-4111-8111-111111111111";
const SOURCE_PLUGIN_ID = "ai.example.records";
const SCOPE_DIGEST = `sha256:${"a".repeat(64)}`;
const disposers: Array<() => void> = [];

describe("System relevance permissions panel", () => {
  afterEach(() => {
    for (const dispose of disposers.splice(0)) dispose();
    document.body.replaceChildren();
    vi.restoreAllMocks();
  });

  test("discloses the exact route and requires an individual confirmation", async () => {
    const inspectRelevanceAuthorizations = vi
      .fn<RelevanceAuthorizationOperations["inspectRelevanceAuthorizations"]>()
      .mockResolvedValueOnce(inspection("permission_needed", "query_content"))
      .mockResolvedValueOnce(inspection("authorized", "query_content"));
    const grantRelevanceAuthorization = vi
      .fn<RelevanceAuthorizationOperations["grantRelevanceAuthorization"]>()
      .mockResolvedValue(inspection("authorized", "query_content"));
    const onAuthorizationChanged = vi.fn();
    const host = mount(
      operations({
        inspectRelevanceAuthorizations,
        grantRelevanceAuthorization,
      }),
      onAuthorizationChanged,
    );

    await waitFor(() => host.textContent?.includes("Permission needed"));
    expect(host.textContent).toContain("Conversation content leaves for ranking");
    expect(host.textContent).toContain("example.remote_search");
    expect(host.textContent).toContain("user_owned_remote");
    expect(host.textContent).toContain(SCOPE_DIGEST);
    expect(host.textContent).not.toContain("Authorize all");

    button(host, "Authorize exact route").click();
    expect(grantRelevanceAuthorization).not.toHaveBeenCalled();
    expect(host.textContent).toContain("Only this source and the scope shown above");
    button(host, "Confirm authorization").click();

    await waitFor(() => grantRelevanceAuthorization.mock.calls.length === 1);
    expect(grantRelevanceAuthorization).toHaveBeenCalledWith({
      focus: { sessionId: SESSION_ID },
      sourcePluginId: SOURCE_PLUGIN_ID,
      authorityScopeDigest: SCOPE_DIGEST,
      authorizeExactScope: true,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => inspectRelevanceAuthorizations.mock.calls.length === 2);
    expect(onAuthorizationChanged).toHaveBeenCalledTimes(1);
    await waitFor(() => host.textContent?.includes("Authorized"));
    expect(host.textContent).toContain(
      "The exact relevance route is authorized for this conversation.",
    );
  });

  test("keeps an unknown mutation visible and never retries it", async () => {
    const inspectRelevanceAuthorizations = vi
      .fn<RelevanceAuthorizationOperations["inspectRelevanceAuthorizations"]>()
      .mockResolvedValue(inspection("authorized", "query_vector"));
    const revokeRelevanceAuthorization = vi
      .fn<RelevanceAuthorizationOperations["revokeRelevanceAuthorization"]>()
      .mockRejectedValue(
        new RelevanceAuthorizationMutationError(
          "outcome_unknown",
          "The relevance-authorization outcome is unknown. The command was not retried; refresh the current route before deciding again.",
        ),
      );
    const host = mount(
      operations({
        inspectRelevanceAuthorizations,
        revokeRelevanceAuthorization,
      }),
    );

    await waitFor(() => host.textContent?.includes("Authorized"));
    expect(host.textContent).toContain("A derived query vector leaves for ranking");
    expect(host.textContent).toContain("not raw conversation content");
    button(host, "Revoke exact route").click();
    button(host, "Confirm revocation").click();

    await waitFor(() => revokeRelevanceAuthorization.mock.calls.length === 1);
    await waitFor(() =>
      host.textContent?.includes("outcome is unknown"),
    );
    expect(revokeRelevanceAuthorization).toHaveBeenCalledTimes(1);
    expect(inspectRelevanceAuthorizations).toHaveBeenCalledTimes(1);

    buttonByLabel(host, "Refresh relevance permissions").click();
    await waitFor(() => inspectRelevanceAuthorizations.mock.calls.length === 2);
    expect(revokeRelevanceAuthorization).toHaveBeenCalledTimes(1);
  });

  test("inspects host-managed indexing without an active conversation", async () => {
    const inspectRelevanceAuthorizations = vi
      .fn<RelevanceAuthorizationOperations["inspectRelevanceAuthorizations"]>();
    const inspectRelevanceMaintenanceAuthorizations = vi
      .fn<
        RelevanceAuthorizationOperations["inspectRelevanceMaintenanceAuthorizations"]
      >()
      .mockResolvedValue(maintenanceInspection("permission_needed"));
    const host = mount(
      operations({
        inspectRelevanceAuthorizations,
        inspectRelevanceMaintenanceAuthorizations,
      }),
      undefined,
      false,
    );

    await waitFor(
      () => inspectRelevanceMaintenanceAuthorizations.mock.calls.length === 1,
    );
    expect(host.textContent).toContain("No active conversation");
    expect(host.textContent).toContain("Host-managed semantic indexing");
    expect(host.textContent).toContain("Authorize host-managed indexing");
    expect(host.textContent).toContain("external_provider");
    expect(inspectRelevanceAuthorizations).not.toHaveBeenCalled();
    expect(buttonByLabel(host, "Refresh relevance permissions").disabled).toBe(
      false,
    );
  });

  test("keeps host-managed indexing usable when conversation inspection fails", async () => {
    const inspectRelevanceAuthorizations = vi
      .fn<RelevanceAuthorizationOperations["inspectRelevanceAuthorizations"]>()
      .mockRejectedValue(new Error("query inspection unavailable"));
    const inspectRelevanceMaintenanceAuthorizations = vi
      .fn<
        RelevanceAuthorizationOperations["inspectRelevanceMaintenanceAuthorizations"]
      >()
      .mockResolvedValue(maintenanceInspection("permission_needed"));
    const host = mount(
      operations({
        inspectRelevanceAuthorizations,
        inspectRelevanceMaintenanceAuthorizations,
      }),
    );

    await waitFor(() => host.textContent?.includes("Conversation relevance unavailable"));
    expect(host.textContent).toContain("Host-managed semantic indexing");
    expect(host.textContent).toContain("Authorize host-managed indexing");
    expect(inspectRelevanceMaintenanceAuthorizations).toHaveBeenCalledTimes(1);
  });
});

function mount(
  operationsValue: RelevanceAuthorizationOperations,
  onAuthorizationChanged?: () => void,
  withFocus = true,
): HTMLElement {
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(
    render(
      () => (
        <SystemRelevancePermissionsPanel
          active
          authorityAvailable
          operations={operationsValue}
          focus={withFocus ? { sessionId: SESSION_ID } : undefined}
          moduleName={() => "Example Records"}
          onAuthorizationChanged={onAuthorizationChanged}
        />
      ),
      host,
    ),
  );
  return host;
}

function operations(
  overrides: Partial<RelevanceAuthorizationOperations>,
): RelevanceAuthorizationOperations {
  return {
    inspectRelevanceAuthorizations: vi.fn().mockResolvedValue({ routes: [] }),
    grantRelevanceAuthorization: vi.fn(),
    revokeRelevanceAuthorization: vi.fn(),
    inspectRelevanceMaintenanceAuthorizations: vi
      .fn()
      .mockResolvedValue({ routes: [] }),
    grantRelevanceMaintenanceAuthorization: vi.fn(),
    revokeRelevanceMaintenanceAuthorization: vi.fn(),
    ...overrides,
  };
}

function inspection(
  state: "permission_needed" | "authorized",
  disclosureClass: "query_content" | "query_vector",
): RelevanceAuthorizationInspection {
  return {
    routes: [
      {
        sourcePluginId: SOURCE_PLUGIN_ID,
        authorityId: `${SOURCE_PLUGIN_ID}/remote`,
        authorityModeId: "remote",
        routeKind: "authority_local_provider",
        state,
        authorityScopeDigest: SCOPE_DIGEST,
        disclosureClass,
        destinationId: "example.remote_search",
        dataEgressClass: "user_owned_remote",
      },
    ],
  };
}

function maintenanceInspection(
  state: "permission_needed" | "authorized",
): RelevanceMaintenanceAuthorizationInspection {
  return {
    routes: [
      {
        sourcePluginId: SOURCE_PLUGIN_ID,
        state,
        authorityId: `${SOURCE_PLUGIN_ID}/core_local`,
        authorityModeId: "core_local",
        authorityScopeDigest: SCOPE_DIGEST,
        destinationId: "ai.branespace.relevance.local_vector.query",
        dataEgressClass: "local_process",
        embeddingRecipientId: "ai.branespace.models.openai",
        embeddingDataEgressClass: "external_provider",
        embeddingTargetDigest: `sha256:${"b".repeat(64)}`,
        embeddingBindingDigest: `sha256:${"c".repeat(64)}`,
      },
    ],
  };
}

function button(root: ParentNode, label: string): HTMLButtonElement {
  const match = Array.from(root.querySelectorAll("button")).find(
    (candidate) => candidate.textContent?.trim() === label,
  );
  if (!(match instanceof HTMLButtonElement)) {
    throw new Error(`Missing button: ${label}`);
  }
  return match;
}

function buttonByLabel(root: ParentNode, label: string): HTMLButtonElement {
  const match = root.querySelector(`[aria-label="${label}"]`);
  if (!(match instanceof HTMLButtonElement)) {
    throw new Error(`Missing labelled button: ${label}`);
  }
  return match;
}

async function waitFor(predicate: () => boolean | undefined): Promise<void> {
  for (let index = 0; index < 80; index += 1) {
    if (predicate()) return;
    await new Promise<void>((resolve) => window.setTimeout(resolve, 0));
  }
  throw new Error("Condition was not reached.");
}
