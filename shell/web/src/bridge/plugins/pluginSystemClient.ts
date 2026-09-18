import { fetchJson, type JsonRequestOptions } from "../transport/apiClient";
import type {
  ActivatedSettingsCatalog,
  ContractProfileCatalog,
  PluginInventory,
  PluginInventoryOperations,
} from "../../contracts/plugins/pluginSystem";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import {
  pluginInventoryFromDocuments,
  parseActivatedSettingsCatalog,
  parseContractProfiles,
} from "./pluginSystemProjections";
import { PLUGIN_INVENTORY_RESPONSE_BYTE_LIMIT } from "./pluginSystemResponseValues";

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
): PluginInventoryOperations {
  return Object.freeze({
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

