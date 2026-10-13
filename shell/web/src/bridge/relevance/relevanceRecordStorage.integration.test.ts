/** Driven by the disposable Python/HTTP selected-storage rehearsal. */
import { readFileSync, writeFileSync } from "node:fs";
import { expect, test } from "vitest";

import { createDomainRecordAuthorityOperations } from "../records/domainRecordAuthorityClient";
import { createDomainRecordOperations } from "../records/domainRecordClient";
import { fetchJson, postJson } from "../transport/apiClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { queryRelevanceSemanticRecordNeighborhood } from "./relevanceSemanticRecordClient";

const fixturePath = process.env.BRANESPACE_TEST_RECORD_PRESENTATION;

test.skipIf(fixturePath === undefined)("selected storage through the real HTTP record presenter", async () => {
  const fixture = JSON.parse(readFileSync(fixturePath!, "utf8")) as {
    apiBase: string; focusSessionId: string; anchor: string; recordId: string; label: string;
    expected: "ready" | "withheld"; output: string;
  };
  const requests: string[] = [];
  const headers = { Authorization: "Bearer relevance-test" };
  const client = {
    async get(path, options) {
      requests.push(`GET ${path}`);
      return fetchJson(path, { ...options, apiBase: fixture.apiBase, headers });
    },
    async post(path, options) {
      requests.push(`POST ${path}`);
      return postJson(path, { ...options, apiBase: fixture.apiBase, headers });
    },
  } as TrustedRouteClient;
  const result = await queryRelevanceSemanticRecordNeighborhood(
    client, createDomainRecordOperations(client), createDomainRecordAuthorityOperations(client),
    { focusSessionId: fixture.focusSessionId, presentationAnchorBraneId: fixture.anchor, pageSize: 24 },
  );
  expect(requests.filter(path => path === "POST /api/v1/relevance-federations/query")).toHaveLength(1);
  expect(requests.filter(path => path === "POST /api/v1/domain-records/read")).toHaveLength(1);
  expect(requests.some(path => path.includes("spatial-semantic-record-neighborhoods"))).toBe(false);
  expect(requests.filter(path => path.startsWith("GET /api/v1/domain-record-authorities/"))).toHaveLength(2);
  if (fixture.expected === "ready") {
    expect(result.state).toBe("ready");
    expect(result.records).toHaveLength(1);
    expect(result.records[0]).toMatchObject({ recordId: fixture.recordId, label: fixture.label });
    expect(result.edges[0]?.rank).toBe(1);
    expect(result.edges[0]?.relevanceScores?.[0]?.metric).toBe("cosine_similarity");
  } else {
    expect(result.state).toBe("empty");
    expect(result.federationState).toBe("unavailable");
    expect(result.records).toEqual([]);
    expect(result.edges).toEqual([]);
  }
  writeFileSync(fixture.output, JSON.stringify({ result, requests }), { mode: 0o600 });
}, 45_000);
