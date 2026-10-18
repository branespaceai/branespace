import { describe, expect, test, vi } from "vitest";

import { DomainRecordMutationOutcomeUnknownError } from "../../contracts/records/domainRecords";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createDomainRecordOperations } from "./domainRecordClient";

const ACTION_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const PLUGIN_ID = "ai.example.records";
const RECORD_TYPE_ID = "example.record.v1";
const RECORD_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const VERSION_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
const DECLARATION_DIGEST =
  "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
const REQUEST_DIGEST = `sha256:${"c".repeat(64)}`;
const AUTHORITY_SCOPE_DIGEST = `sha256:${"d".repeat(64)}`;

describe("trusted domain-record bridge", () => {
  test("fences host reads and replacements to the observed full authority coordinate", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(catalog());
    const post = vi.fn<TrustedRouteClient["post"]>()
      .mockResolvedValueOnce(record()).mockResolvedValueOnce(mutation("updated"));
    const operations = createDomainRecordOperations({ get, post } as unknown as TrustedRouteClient);
    await operations.listDomainRecordTypes();
    const reference = {
      declaringPluginId: PLUGIN_ID, recordTypeId: RECORD_TYPE_ID,
      declarationDigest: DECLARATION_DIGEST, recordId: RECORD_ID,
      expectedAuthority: {
        modeId: "local", settingsRevision: null, scopeDigest: AUTHORITY_SCOPE_DIGEST,
      },
    };
    await operations.readDomainRecord(reference);
    await operations.replaceDomainRecord({
      ...reference, actionId: ACTION_ID, expectedRevision: 1,
      document: { label: "Example", tags: ["alpha"], status: "open" },
    });
    for (const [, options] of post.mock.calls) {
      expect(options?.body).toMatchObject({ expected_authority: {
        mode_id: "local", settings_revision: null, scope_digest: AUTHORITY_SCOPE_DIGEST,
      } });
    }
  });

  test("authority conflicts are proven refusals without recovery or retry", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(catalog());
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue({
      detail: "Domain-record authority changed. Reopen the record.",
    });
    const operations = createDomainRecordOperations({ get, post } as unknown as TrustedRouteClient);
    await operations.listDomainRecordTypes();
    await expect(operations.readDomainRecord({
      declaringPluginId: PLUGIN_ID, recordTypeId: RECORD_TYPE_ID,
      declarationDigest: DECLARATION_DIGEST, recordId: RECORD_ID,
      expectedAuthority: {
        modeId: "local", settingsRevision: null, scopeDigest: AUTHORITY_SCOPE_DIGEST,
      },
    })).rejects.toMatchObject({ outcome: "conflict" });
    await expect(operations.replaceDomainRecord({
      declaringPluginId: PLUGIN_ID, recordTypeId: RECORD_TYPE_ID,
      declarationDigest: DECLARATION_DIGEST, recordId: RECORD_ID,
      actionId: ACTION_ID, expectedRevision: 1,
      document: { label: "Example", tags: ["alpha"], status: "open" },
    })).rejects.toMatchObject({ outcome: "conflict" });
    expect(post).toHaveBeenCalledTimes(2);
  });

  test("parses one cross-validated activated catalog with four inert operations", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(catalog());
    const operations = createDomainRecordOperations(
      { get } as unknown as TrustedRouteClient,
    );

    await expect(operations.listDomainRecordTypes()).resolves.toMatchObject({
      schemaVersion: 1,
      recordTypes: [
        {
          declaringPluginId: PLUGIN_ID,
          recordTypeId: RECORD_TYPE_ID,
          presentations: [
            { operation: "create", actionLabel: "Create record" },
            { operation: "read" },
            { operation: "update", actionLabel: "Save changes" },
            {
              operation: "delete",
              actionLabel: "Remove record",
              confirmation: "This removes the record from active use.",
            },
          ],
        },
      ],
    });
    expect(get).toHaveBeenCalledWith("/api/v1/domain-record-types", {
      signal: undefined,
      maxResponseBytes: 1_048_576,
    });
  });

  test("fences CRUD to the observed catalog and sends exact typed routes", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValueOnce(catalog());
    const post = vi
      .fn<TrustedRouteClient["post"]>()
      .mockResolvedValueOnce(page())
      .mockResolvedValueOnce(record())
      .mockResolvedValueOnce(mutation("created"))
      .mockResolvedValueOnce(mutation("updated"))
      .mockResolvedValueOnce(mutation("tombstoned"));
    const operations = createDomainRecordOperations(
      { get, post } as unknown as TrustedRouteClient,
    );
    await operations.listDomainRecordTypes();

    await expect(
      operations.queryDomainRecords({
        declaringPluginId: PLUGIN_ID,
        recordTypeId: RECORD_TYPE_ID,
        declarationDigest: DECLARATION_DIGEST,
        limit: 10,
      }),
    ).resolves.toMatchObject({ records: [{ recordId: RECORD_ID }] });
    await expect(
      operations.readDomainRecord({
        declaringPluginId: PLUGIN_ID,
        recordTypeId: RECORD_TYPE_ID,
        declarationDigest: DECLARATION_DIGEST,
        recordId: RECORD_ID,
      }),
    ).resolves.toMatchObject({
      recordId: RECORD_ID,
      versionBraneId: VERSION_ID,
      revision: 1,
    });
    await operations.createDomainRecord({
      declaringPluginId: PLUGIN_ID,
      recordTypeId: RECORD_TYPE_ID,
      declarationDigest: DECLARATION_DIGEST,
      actionId: ACTION_ID,
      document: {
        label: "Example",
        tags: ["alpha"],
        status: "open",
        opaque: { preserved: true },
      },
    });
    await operations.replaceDomainRecord({
      declaringPluginId: PLUGIN_ID,
      recordTypeId: RECORD_TYPE_ID,
      declarationDigest: DECLARATION_DIGEST,
      actionId: ACTION_ID,
      recordId: RECORD_ID,
      expectedRevision: 1,
      document: {
        label: "Revised",
        tags: [],
        status: "closed",
        opaque: { preserved: true },
      },
    });
    await operations.tombstoneDomainRecord({
      declaringPluginId: PLUGIN_ID,
      recordTypeId: RECORD_TYPE_ID,
      declarationDigest: DECLARATION_DIGEST,
      actionId: ACTION_ID,
      recordId: RECORD_ID,
      expectedRevision: 2,
    });

    expect(post.mock.calls.map(([path]) => path)).toEqual([
      "/api/v1/domain-records/query",
      "/api/v1/domain-records/read",
      "/api/v1/domain-records/create",
      "/api/v1/domain-records/replace",
      "/api/v1/domain-records/tombstone",
    ]);
    expect(post.mock.calls[2]?.[1]).toMatchObject({
      headers: { "Idempotency-Key": ACTION_ID },
      body: {
        declaring_plugin_id: PLUGIN_ID,
        record_type_id: RECORD_TYPE_ID,
        declaration_digest: DECLARATION_DIGEST,
        action_id: ACTION_ID,
        document: {
          label: "Example",
          tags: ["alpha"],
          status: "open",
          opaque: { preserved: true },
        },
      },
      acceptedStatuses: [200, 201, 202, 404, 409, 503],
    });
    expect(post.mock.calls[3]?.[1].body).toMatchObject({ record_id: RECORD_ID });
    expect(post.mock.calls[4]?.[1].body).toMatchObject({ record_id: RECORD_ID });
  });

  test("rejects unobserved types, undeclared fields, and invalid select values before transport", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(catalog());
    const post = vi.fn<TrustedRouteClient["post"]>();
    const operations = createDomainRecordOperations(
      { get, post } as unknown as TrustedRouteClient,
    );

    await expect(
      operations.queryDomainRecords({
        declaringPluginId: PLUGIN_ID,
        recordTypeId: RECORD_TYPE_ID,
        declarationDigest: DECLARATION_DIGEST,
        limit: 1,
      }),
    ).rejects.toThrow("current activated catalog");
    await operations.listDomainRecordTypes();
    await expect(
      operations.createDomainRecord({
        declaringPluginId: PLUGIN_ID,
        recordTypeId: RECORD_TYPE_ID,
        declarationDigest: DECLARATION_DIGEST,
        actionId: ACTION_ID,
        document: { status: "open" },
      }),
    ).rejects.toThrow("Label is missing");
    await expect(
      operations.createDomainRecord({
        declaringPluginId: PLUGIN_ID,
        recordTypeId: RECORD_TYPE_ID,
        declarationDigest: DECLARATION_DIGEST,
        actionId: ACTION_ID,
        document: { label: "Example", status: "unsupported" },
      }),
    ).rejects.toThrow("enum");
    expect(post).not.toHaveBeenCalled();
  });

  test("rejects executable or drifting presentation metadata", async () => {
    const withScript = catalog();
    Object.assign(withScript.record_types[0].presentations[0], {
      script: "alert(1)",
    });
    const operations = createDomainRecordOperations({
      get: vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(withScript),
    } as unknown as TrustedRouteClient);
    await expect(operations.listDomainRecordTypes()).rejects.toThrow(
      "response shape",
    );

    const drifted = catalog();
    drifted.record_types[0].presentations[1].domain_record_type_id =
      "another.type";
    const driftedOperations = createDomainRecordOperations({
      get: vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(drifted),
    } as unknown as TrustedRouteClient);
    await expect(driftedOperations.listDomainRecordTypes()).rejects.toThrow(
      "identity is inconsistent",
    );
  });

  test("accepts host-derived padded labels and newline-separated summaries", async () => {
    const catalogValue = catalog();
    const pageValue = page();
    pageValue.records[0]!.label = " Padded printable label ";
    pageValue.records[0]!.summary = "first\nsecond";
    const operations = createDomainRecordOperations({
      get: vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(catalogValue),
      post: vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(pageValue),
    } as unknown as TrustedRouteClient);
    await operations.listDomainRecordTypes();

    await expect(operations.queryDomainRecords({
      declaringPluginId: PLUGIN_ID,
      recordTypeId: RECORD_TYPE_ID,
      declarationDigest: DECLARATION_DIGEST,
      limit: 1,
    })).resolves.toMatchObject({
      records: [{
        label: " Padded printable label ",
        summary: "first\nsecond",
      }],
    });
  });

  test("requires the canonical current version brane on every record read", async () => {
    const value = record() as Record<string, unknown>;
    delete value.version_brane_id;
    const operations = createDomainRecordOperations({
      get: vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(catalog()),
      post: vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(value),
    } as unknown as TrustedRouteClient);
    await operations.listDomainRecordTypes();

    await expect(operations.readDomainRecord({
      declaringPluginId: PLUGIN_ID,
      recordTypeId: RECORD_TYPE_ID,
      declarationDigest: DECLARATION_DIGEST,
      recordId: RECORD_ID,
    })).rejects.toThrow();
  });

  test("retains exact historical paths without making them editable stable references", async () => {
    const base = catalog().record_types[0];
    const record = {
      ...base, presentations: [],
      record_schema: { ...base.record_schema, properties: {
        ...base.record_schema.properties,
        captures: { type: "array", maxItems: 5, items: {
          type: "object", additionalProperties: false,
          properties: {
            record_id: { type: "string", maxLength: 36 },
            revision: { type: "integer", minimum: 1 },
          }, required: ["record_id", "revision"],
        } },
      } },
      record_references: [{
        record_id_path: ["captures", null, "record_id"],
        revision_path: ["captures", null, "revision"],
        target_record_type_id: RECORD_TYPE_ID,
        relation_type: "example.record.captures_version",
      }],
    };
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue({ schema_version: 1, record_types: [record] });
    const parse = () => createDomainRecordOperations({ get } as unknown as TrustedRouteClient).listDomainRecordTypes();
    const parsed = await parse();
    expect(parsed.recordTypes[0].references).toEqual([]);
    expect(parsed.recordTypes[0].historicalReferences).toEqual([{
      recordIdPath: ["captures", null, "record_id"],
      revisionPath: ["captures", null, "revision"],
      targetRecordTypeId: RECORD_TYPE_ID,
      relationType: "example.record.captures_version",
    }]);
    record.record_references[0].target_record_type_id = "example.absent.v1";
    await expect(parse()).rejects.toThrow();
    record.record_references[0].target_record_type_id = RECORD_TYPE_ID;
    record.record_schema.properties.captures.items.required = ["record_id"];
    await expect(parse()).rejects.toThrow();
    record.record_schema.properties.captures.items.required = ["record_id", "revision"];
    record.record_references[0].revision_path = ["elsewhere", null, "revision"];
    await expect(parse()).rejects.toThrow();
  });

  test("validates exact historical pairs declared at the root", async () => {
    const base = catalog().record_types[0];
    const record = {
      ...base, presentations: [],
      record_schema: { ...base.record_schema, properties: {
        ...base.record_schema.properties,
        target_id: { type: "string", maxLength: 36 },
        target_revision: { type: "integer", minimum: 1 },
      }, required: [...base.record_schema.required, "target_id", "target_revision"] },
      record_references: [{
        record_id_path: ["target_id"], revision_path: ["target_revision"],
        target_record_type_id: RECORD_TYPE_ID,
        relation_type: "example.record.captures_version",
      }],
    };
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue({ schema_version: 1, record_types: [record] });
    const parse = () => createDomainRecordOperations({ get } as unknown as TrustedRouteClient).listDomainRecordTypes();
    expect((await parse()).recordTypes[0].historicalReferences).toEqual([{
      recordIdPath: ["target_id"], revisionPath: ["target_revision"],
      targetRecordTypeId: RECORD_TYPE_ID,
      relationType: "example.record.captures_version",
    }]);
    record.record_schema.required = [...base.record_schema.required, "target_id"];
    await expect(parse()).rejects.toThrow();
  });

  test("cross-validates record references and bounded integer controls", async () => {
    const value = relationalCatalog();
    const operations = createDomainRecordOperations({
      get: vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(value),
    } as unknown as TrustedRouteClient);

    const parsed = await operations.listDomainRecordTypes();
    expect(parsed.recordTypes[0]).toMatchObject({
      recordTypeId: RECORD_TYPE_ID,
      references: [{
        fieldId: "account_id",
        targetRecordTypeId: "example.account.v1",
        relationType: "example.record.belongs_to_account",
      }],
      fields: expect.arrayContaining([{
        fieldId: "score",
        valueKind: "integer",
        required: false,
        minLength: 0,
        maxLength: 0,
        minimum: 0,
        maximum: 100,
      }]),
    });

    value.record_types.pop();
    const invalid = createDomainRecordOperations({
      get: vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(value),
    } as unknown as TrustedRouteClient);
    await expect(invalid.listDomainRecordTypes()).rejects.toThrow(
      "unavailable reference target",
    );
  });

  test("inspects one exact Core-issued recovery custody without redispatching the mutation", async () => {
    const post = vi
      .fn<TrustedRouteClient["post"]>()
      .mockResolvedValueOnce(outcomeUnknown())
      .mockResolvedValueOnce(completedInspection());
    const operations = createDomainRecordOperations({
      get: vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(catalog()),
      post,
    } as unknown as TrustedRouteClient);
    await operations.listDomainRecordTypes();

    const result = await operations.createDomainRecord({
      declaringPluginId: PLUGIN_ID,
      recordTypeId: RECORD_TYPE_ID,
      declarationDigest: DECLARATION_DIGEST,
      actionId: ACTION_ID,
      document: { label: "Example", status: "open" },
    });

    expect(result).toEqual({
      schemaVersion: 1,
      declaringPluginId: PLUGIN_ID,
      recordTypeId: RECORD_TYPE_ID,
      declarationDigest: DECLARATION_DIGEST,
      actionId: ACTION_ID,
      resultState: "created",
      recordId: RECORD_ID,
      revision: 1,
      lifecycleState: "active",
      corpusRevision: 7,
      replayed: false,
    });
    expect(result).not.toHaveProperty("requestDigest");
    expect(result).not.toHaveProperty("authorityScopeDigest");
    expect(post.mock.calls.map(([path]) => path)).toEqual([
      "/api/v1/domain-records/create",
      "/api/v1/domain-records/inspect-action",
    ]);
    expect(post.mock.calls[1]?.[1]).toEqual({
      body: {
        declaring_plugin_id: PLUGIN_ID,
        action_id: ACTION_ID,
        request_digest: REQUEST_DIGEST,
        authority_scope_digest: AUTHORITY_SCOPE_DIGEST,
      },
      signal: undefined,
      maxResponseBytes: 1_048_576,
    });
  });

  test("maps a proven recovered tombstone from minimal record identity", async () => {
    const post = vi
      .fn<TrustedRouteClient["post"]>()
      .mockResolvedValueOnce(outcomeUnknown())
      .mockResolvedValueOnce(completedInspection({
        original_operation: "tombstone",
        result_state: "tombstoned",
        record: {
          record_id: RECORD_ID,
          revision: 3,
          lifecycle_state: "tombstoned",
        },
      }));
    const operations = createDomainRecordOperations({
      get: vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(catalog()),
      post,
    } as unknown as TrustedRouteClient);
    await operations.listDomainRecordTypes();

    await expect(operations.tombstoneDomainRecord({
      declaringPluginId: PLUGIN_ID,
      recordTypeId: RECORD_TYPE_ID,
      declarationDigest: DECLARATION_DIGEST,
      actionId: ACTION_ID,
      recordId: RECORD_ID,
      expectedRevision: 2,
    })).resolves.toMatchObject({
      resultState: "tombstoned",
      recordId: RECORD_ID,
      revision: 3,
      lifecycleState: "tombstoned",
    });
    expect(post.mock.calls.map(([path]) => path)).toEqual([
      "/api/v1/domain-records/tombstone",
      "/api/v1/domain-records/inspect-action",
    ]);
  });

  test.each(["missing", "pending", "failed"] as const)(
    "keeps a %s one-shot inspection outcome unknown",
    async (inspectionState) => {
      const post = vi
        .fn<TrustedRouteClient["post"]>()
        .mockResolvedValueOnce(outcomeUnknown())
        .mockResolvedValueOnce(unresolvedInspection(inspectionState));
      const operations = createDomainRecordOperations({
        get: vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(catalog()),
        post,
      } as unknown as TrustedRouteClient);
      await operations.listDomainRecordTypes();

      const mutation = operations.createDomainRecord({
        declaringPluginId: PLUGIN_ID,
        recordTypeId: RECORD_TYPE_ID,
        declarationDigest: DECLARATION_DIGEST,
        actionId: ACTION_ID,
        document: { label: "Example", status: "open" },
      });

      await expect(mutation).rejects.toMatchObject({
        name: "DomainRecordMutationOutcomeUnknownError",
        outcome: "outcome_unknown",
      });
      expect(post).toHaveBeenCalledTimes(2);
      expect(post.mock.calls.filter(([path]) =>
        path === "/api/v1/domain-records/create"
      )).toHaveLength(1);
    },
  );

  test("keeps an unavailable one-shot inspection outcome unknown", async () => {
    const post = vi
      .fn<TrustedRouteClient["post"]>()
      .mockResolvedValueOnce(outcomeUnknown())
      .mockRejectedValueOnce(new Error("unavailable"));
    const operations = createDomainRecordOperations({
      get: vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(catalog()),
      post,
    } as unknown as TrustedRouteClient);
    await operations.listDomainRecordTypes();

    await expect(operations.createDomainRecord({
      declaringPluginId: PLUGIN_ID,
      recordTypeId: RECORD_TYPE_ID,
      declarationDigest: DECLARATION_DIGEST,
      actionId: ACTION_ID,
      document: { label: "Example", status: "open" },
    })).rejects.toBeInstanceOf(DomainRecordMutationOutcomeUnknownError);
    expect(post).toHaveBeenCalledTimes(2);
  });

  test.each([
    { label: "missing custody", response: { ...outcomeUnknown(), recovery: undefined } },
    {
      label: "wrong action",
      response: outcomeUnknown({ action_id: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee" }),
    },
    {
      label: "wrong scope digest",
      response: outcomeUnknown({ authority_scope_digest: "not-a-digest" }),
    },
    { label: "ordinary 503", response: { detail: "Domain-record mutation is unavailable." } },
  ])("does not inspect $label", async ({ response }) => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(response);
    const operations = createDomainRecordOperations({
      get: vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(catalog()),
      post,
    } as unknown as TrustedRouteClient);
    await operations.listDomainRecordTypes();

    await expect(operations.createDomainRecord({
      declaringPluginId: PLUGIN_ID,
      recordTypeId: RECORD_TYPE_ID,
      declarationDigest: DECLARATION_DIGEST,
      actionId: ACTION_ID,
      document: { label: "Example", status: "open" },
    })).rejects.toThrow();
    expect(post).toHaveBeenCalledTimes(1);
  });
});

function relationalCatalog() {
  const value = catalog();
  const records = value.record_types as unknown as Array<Record<string, unknown>>;
  const record = records[0];
  if (record === undefined) throw new TypeError("Missing record fixture.");
  const schema = record.record_schema as {
    properties: Record<string, unknown>;
  };
  Object.assign(schema.properties, {
    account_id: { type: "string", minLength: 36, maxLength: 36 },
    score: { type: "integer", minimum: 0, maximum: 100 },
  });
  Object.assign(record, {
    record_references: [{
      field: "account_id",
      target_record_type_id: "example.account.v1",
      relation_type: "example.record.belongs_to_account",
    }],
  });
  const presentations = record.presentations as Array<{
    fields: Array<Record<string, string>>;
  }>;
  const readPresentation = presentations[1];
  if (readPresentation === undefined) throw new TypeError("Missing read fixture.");
  readPresentation.fields.push(
    { name: "account_id", label: "Account", control: "record_reference" },
    { name: "score", label: "Score", control: "integer" },
  );
  records.push({
    ...record,
    record_type_id: "example.account.v1",
    declaration_digest:
      "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    record_schema_id: "example.account.schema.v1",
    record_schema: {
      type: "object",
      additionalProperties: false,
      properties: { name: { type: "string", minLength: 1, maxLength: 160 } },
      required: ["name"],
    },
    display: { label_field: "/name", summary_fields: [] },
    semantic_fields: ["/name"],
    record_references: [],
    presentations: [],
  });
  return value;
}

function catalog() {
  return {
    schema_version: 1,
    record_types: [
      {
        declaring_plugin_id: PLUGIN_ID,
        record_type_id: RECORD_TYPE_ID,
        declaration_digest: DECLARATION_DIGEST,
        stable_brane_type: "example.record",
        version_brane_type: "example.record.version",
        has_version_relation_type: "example.record.has_version",
        version_content_relation_type: "example.record.version.content",
        created_event_type: "example.record.created",
        replaced_event_type: "example.record.replaced",
        tombstoned_event_type: "example.record.tombstoned",
        record_schema_id: "example.record.schema.v1",
        record_schema: {
          type: "object",
          additionalProperties: false,
          properties: {
            label: { type: "string", maxLength: 160 },
            tags: {
              type: "array",
              maxItems: 8,
              items: { type: "string", maxLength: 32 },
            },
            status: {
              type: "string",
              maxLength: 16,
              enum: ["open", "closed"],
            },
          },
          required: ["label", "status"],
        },
        display: { label_field: "/label", summary_fields: ["/status"] },
        semantic_fields: ["/label", "/tags"],
        presentations: [
          {
            id: "example.record.create.v1",
            domain_record_type_id: RECORD_TYPE_ID,
            operation: "create",
            title: "Create record",
            description: "Add one record.",
            fields: [
              { name: "label", label: "Label", control: "text" },
              { name: "tags", label: "Tags", control: "tags" },
              { name: "status", label: "Status", control: "select" },
            ],
            action_label: "Create record",
          },
          {
            id: "example.record.read.v1",
            domain_record_type_id: RECORD_TYPE_ID,
            operation: "read",
            title: "Record details",
            description: "Inspect the current record.",
            fields: [
              { name: "label", label: "Label", control: "text" },
              { name: "status", label: "Status", control: "select" },
            ],
          },
          {
            id: "example.record.update.v1",
            domain_record_type_id: RECORD_TYPE_ID,
            operation: "update",
            title: "Update record",
            description: "Replace the current record values.",
            fields: [
              { name: "label", label: "Label", control: "text" },
              { name: "tags", label: "Tags", control: "tags" },
              { name: "status", label: "Status", control: "select" },
            ],
            action_label: "Save changes",
          },
          {
            id: "example.record.delete.v1",
            domain_record_type_id: RECORD_TYPE_ID,
            operation: "delete",
            title: "Remove record",
            description: "Remove this record from active use.",
            action_label: "Remove record",
            confirmation: "This removes the record from active use.",
          },
        ],
      },
    ],
  };
}

function record() {
  return {
    schema_version: 1,
    declaring_plugin_id: PLUGIN_ID,
    record_type_id: RECORD_TYPE_ID,
    declaration_digest: DECLARATION_DIGEST,
    corpus_revision: 3,
    version_brane_id: VERSION_ID,
    record: display(),
    document: {
      label: "Example",
      tags: ["alpha"],
      status: "open",
      opaque: { preserved: true },
    },
  };
}

function page() {
  return {
    schema_version: 1,
    declaring_plugin_id: PLUGIN_ID,
    record_type_id: RECORD_TYPE_ID,
    declaration_digest: DECLARATION_DIGEST,
    corpus_revision: 3,
    records: [display()],
  };
}

function display() {
  return {
    record_id: RECORD_ID,
    revision: 1,
    lifecycle_state: "active",
    label: "Example",
    summary: "open",
    created_event_sequence: 1,
    created_at: "2026-08-29T10:00:00Z",
    changed_event_sequence: 1,
    changed_at: "2026-08-29T10:00:00Z",
  };
}

function mutation(
  outcome: "created" | "updated" | "tombstoned",
) {
  return {
    schema_version: 1,
    declaring_plugin_id: PLUGIN_ID,
    record_type_id: RECORD_TYPE_ID,
    declaration_digest: DECLARATION_DIGEST,
    action_id: ACTION_ID,
    result_state: outcome,
    record_id: RECORD_ID,
    revision: outcome === "created" ? 1 : outcome === "updated" ? 2 : 3,
    lifecycle_state: outcome === "tombstoned" ? "tombstoned" : "active",
    corpus_revision: outcome === "created" ? 3 : outcome === "updated" ? 4 : 5,
    replayed: false,
  };
}

function outcomeUnknown(
  requestOverrides: Record<string, unknown> = {},
) {
  return {
    schema_version: 1,
    result_state: "outcome_unknown",
    detail:
      "Domain-record mutation outcome is unknown; inspect the exact action before retrying.",
    recovery: {
      method: "POST",
      path: "/api/v1/domain-records/inspect-action",
      request: {
        declaring_plugin_id: PLUGIN_ID,
        action_id: ACTION_ID,
        request_digest: REQUEST_DIGEST,
        authority_scope_digest: AUTHORITY_SCOPE_DIGEST,
        ...requestOverrides,
      },
    },
  };
}

function completedInspection(
  overrides: Record<string, unknown> = {},
) {
  return {
    schema_version: 1,
    declaring_plugin_id: PLUGIN_ID,
    authority_kind: "external_provider",
    action_id: ACTION_ID,
    request_digest: REQUEST_DIGEST,
    authority_scope_digest: AUTHORITY_SCOPE_DIGEST,
    inspection_state: "completed",
    corpus_revision: 7,
    original_operation: "create",
    record_type_id: RECORD_TYPE_ID,
    declaration_digest: DECLARATION_DIGEST,
    result_state: "created",
    replayed: false,
    record: {
      record_id: RECORD_ID,
      revision: 1,
      lifecycle_state: "active",
    },
    ...overrides,
  };
}

function unresolvedInspection(
  inspectionState: "missing" | "pending" | "failed",
) {
  return {
    schema_version: 1,
    declaring_plugin_id: PLUGIN_ID,
    authority_kind: "external_provider",
    action_id: ACTION_ID,
    request_digest: REQUEST_DIGEST,
    authority_scope_digest: AUTHORITY_SCOPE_DIGEST,
    inspection_state: inspectionState,
    corpus_revision: 7,
  };
}
