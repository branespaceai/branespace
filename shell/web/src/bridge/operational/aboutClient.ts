import { fetchJson } from "../transport/apiClient";

export async function fetchAbout(signal: AbortSignal) {
  const data = await fetchJson<unknown>("/api/v1/about", { signal, maxResponseBytes: 512 });
  if (typeof data !== "object" || data === null
    || !("version" in data) || !isVersionLabel(data.version)
    || !("package_version" in data) || !(data.package_version === null || isVersionLabel(data.package_version))) {
    throw new Error("Invalid Branespace version information.");
  }
  return { version: data.version, packageVersion: data.package_version };
}

function isVersionLabel(value: unknown): value is string {
  return typeof value === "string" && value.length <= 64
    && /^[0-9][0-9A-Za-z._+,~-]*(?: \(build [1-9][0-9]*\))?$/.test(value);
}
