import { fetchJson, type JsonRequestOptions } from "../transport/apiClient";
import type {
  ActivatedSettingsCatalog,
  ContractProfileCatalog,
  PluginInventory,
  PluginInventoryOperations,
  PluginPreviewOperations,
} from "../../contracts/plugins/pluginSystem";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import {
  pluginInventoryFromDocuments,
  parseActivatedSettingsCatalog,
  parseContractProfiles,
} from "./pluginSystemProjections";
import {
  PLUGIN_INVENTORY_RESPONSE_BYTE_LIMIT,
  PLUGIN_PREVIEW_MEDIA_TYPES,
  PLUGIN_PREVIEW_RESPONSE_BYTE_LIMIT,
} from "./pluginSystemResponseValues";

export async function fetchPluginInventory(
  options: JsonRequestOptions = {},
): Promise<PluginInventory> {
  const requestOptions = pluginInventoryRequestOptions(options);
  return pluginInventoryFromDocuments(
    await Promise.all([
      fetchJson<unknown>("/api/v1/plugins", requestOptions),
      fetchJson<unknown>("/api/v1/plugins/preflight", requestOptions),
      fetchJson<unknown>("/api/v1/plugins/runtime", requestOptions),
    ]),
  );
}

export function createPluginInventoryOperations(
  client: TrustedRouteClient,
): PluginInventoryOperations & PluginPreviewOperations {
  return Object.freeze({
    async readPluginPreview(
      request: { readonly pluginId: string; readonly descriptorDigest: string },
      options: { readonly signal?: AbortSignal } = {},
    ) {
      const getBinary = client.getBinary;
      if (getBinary === undefined) {
        throw new TypeError("Plugin preview reads are unavailable.");
      }
      const blob = await getBinary(
        `/api/v1/plugins/${encodeURIComponent(request.pluginId)}/preview` +
          `?descriptor_digest=${encodeURIComponent(request.descriptorDigest)}`,
        { signal: options.signal, maxResponseBytes: PLUGIN_PREVIEW_RESPONSE_BYTE_LIMIT },
      );
      if (
        blob.size === 0 ||
        blob.size > PLUGIN_PREVIEW_RESPONSE_BYTE_LIMIT ||
        !PLUGIN_PREVIEW_MEDIA_TYPES.has(blob.type)
      ) {
        throw new TypeError("Plugin preview is unavailable.");
      }
      return blob;
    },
    async inspectPluginInventory(options = {}) {
      const requestOptions = {
        ...options,
        maxResponseBytes: PLUGIN_INVENTORY_RESPONSE_BYTE_LIMIT,
      };
      return pluginInventoryFromDocuments(
        await Promise.all([
          client.get("/api/v1/plugins", requestOptions),
          client.get("/api/v1/plugins/preflight", requestOptions),
          client.get("/api/v1/plugins/runtime", requestOptions),
        ]),
      );
    },
  });
}

function pluginInventoryRequestOptions(
  options: JsonRequestOptions,
): JsonRequestOptions {
  return {
    ...options,
    maxResponseBytes: Math.min(
      options.maxResponseBytes ?? PLUGIN_INVENTORY_RESPONSE_BYTE_LIMIT,
      PLUGIN_INVENTORY_RESPONSE_BYTE_LIMIT,
    ),
  };
}

export async function fetchActivatedSettingsCatalog(
  options: JsonRequestOptions = {},
): Promise<ActivatedSettingsCatalog> {
  return parseActivatedSettingsCatalog(
    await fetchJson<unknown>("/api/v1/activated-plugin-contracts", options),
  );
}

export async function fetchContractProfiles(
  options: JsonRequestOptions = {},
): Promise<ContractProfileCatalog> {
  return parseContractProfiles(
    await fetchJson<unknown>("/api/v1/plugin-contracts", options),
  );
}

