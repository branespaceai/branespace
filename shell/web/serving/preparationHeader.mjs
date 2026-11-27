const header = "branespace-preparation-token";
const activation = /^\/api\/v1\/plugins\/[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*\/activate$/;

/** The browser seeds the monitor once on the reviewed activation. */
export function validPreparationHeader(request) {
  if (request.headers[header] === undefined) return true;
  const values = request.headersDistinct[header];
  return request.method === "POST" && activation.test(request.url)
    && values.length === 1 && /^[A-Za-z0-9_-]{43}$/.test(values[0]);
}
