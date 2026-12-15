const header = "branespace-preparation-token";
const activation = /^\/api\/v1\/plugins\/[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*\/activate$/;
const gatewayOptions = /^\/api\/v1\/agent-tool-remote-sources\/[a-zA-Z0-9][a-zA-Z0-9._-]{0,254}\/remote-client-options\?connection_id=conn_[0-9a-f]{32}$/;

/** Only the setup owner that serves a disclosure receives its preference. */
export function validSetupPreference(request) {
  const prefer = request.headers.prefer;
  return prefer === "include-setup-readiness" && request.method === "POST" && request.url === "/api/v1/update-setup/permissions/review" ||
    prefer === "include-gateway-renewal" && request.method === "GET" && gatewayOptions.test(request.url);
}

/** The browser seeds the monitor once on the reviewed activation. */
export function validPreparationHeader(request) {
  if (request.headers[header] === undefined) return true;
  const values = request.headersDistinct[header];
  return request.method === "POST" && activation.test(request.url)
    && values.length === 1 && /^[A-Za-z0-9_-]{43}$/.test(values[0]);
}
