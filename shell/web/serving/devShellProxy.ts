import type { IncomingMessage, ServerResponse } from "node:http";
import { validPreparationHeader, validSetupPreference } from "./preparationHeader.mjs";

/** Match the installed proxy's Host boundary before Vite forwards any API call. */
export function validateDevelopmentShellProxy(
  request: IncomingMessage,
  response: ServerResponse,
  next: () => void,
): void {
  // Never forward a browser-supplied claim about the proxy's external Host.
  delete request.headers["branespace-shell-host"];
  if (!validPreparationHeader(request)) {
    response.statusCode = 400;
    response.setHeader("Cache-Control", "no-store");
    response.end("Invalid plugin preparation request.");
    return;
  }
  const target = new URL(request.url ?? "/", "http://127.0.0.1");
  if (target.pathname !== "/api" && !target.pathname.startsWith("/api/")) {
    next();
    return;
  }
  const port = request.socket.localPort;
  const expectedHost = `127.0.0.1:${port}`;
  let hostCount = 0;
  for (let index = 0; index < request.rawHeaders.length; index += 2) {
    if (request.rawHeaders[index].toLowerCase() === "host") hostCount += 1;
  }
  if (port === undefined || hostCount !== 1 || request.headers.host !== expectedHost) {
    response.statusCode = 403;
    response.setHeader("Cache-Control", "no-store");
    response.end("Shell origin is unavailable.");
    return;
  }
  request.headers["branespace-shell-host"] = expectedHost;
  if (!validSetupPreference(request)) delete request.headers.prefer;
  next();
}
