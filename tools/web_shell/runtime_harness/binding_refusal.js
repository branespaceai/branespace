// Issue one disposable renewal challenge. No private key, bearer or valid proof is read or produced.
const done = arguments[arguments.length - 1];
(async () => {
    const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
    const prefix = "/api/v2/shell/browser-bindings/";
    const bindings = new Set();
    for (const entry of performance.getEntriesByType("resource")) {
        const url = new URL(entry.name);
        if (url.origin !== location.origin || url.search || url.hash || !url.pathname.startsWith(prefix)) continue;
        const parts = url.pathname.slice(prefix.length).split("/");
        if (parts.length === 2 && parts[1] === "renewals" && uuid.test(parts[0])) bindings.add(parts[0]);
    }
    if (bindings.size !== 1) return false;
    const [binding] = bindings;
    const renewal = crypto.randomUUID();
    const post = (operation, payload) => fetch(prefix + binding + "/" + operation, {
        method: "POST", cache: "no-store", credentials: "omit", redirect: "error", mode: "same-origin",
        headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload),
    });
    const response = await post("renewal-challenges", {
        schema: "shell.browser_binding.renewal_challenge_request.v2", version: 2,
        binding_id: binding, page_instance_id: crypto.randomUUID(), renewal_request_id: renewal,
    });
    if (response.status !== 201 || response.headers.get("Cache-Control") !== "no-store") return false;
    const data = await response.json();
    if (Object.keys(data).sort().join() !==
        "binding_id,challenge_id,expires_at,issued_at,renewal_request_id,schema,signing_input_base64url,version" ||
        data.schema !== "shell.browser_binding.renewal_challenge_result.v2" || data.version !== 2 ||
        data.binding_id !== binding || data.renewal_request_id !== renewal || !uuid.test(data.challenge_id)) return false;
    const invalid = {
        schema: "shell.browser_binding.renewal_proof.v2", version: 2,
        binding_id: binding, challenge_id: data.challenge_id,
        ecdsa_signature_base64url: btoa("\x01".repeat(64)).replace(/=+$/, ""),
    };
    for (const [status, code, message] of [
        [401, "proof_invalid", "The browser-binding proof is invalid."],
        [409, "challenge_consumed", "The browser-binding challenge was already consumed."],
    ]) {
        const result = await post("renewals", invalid);
        if (result.status !== status || result.headers.get("Cache-Control") !== "no-store") return false;
        const error = await result.json();
        if (Object.keys(error).sort().join() !== "code,message,retryable,schema,version" ||
            error.schema !== "shell.browser_binding.error.v2" || error.version !== 2 ||
            error.code !== code || error.message !== message || error.retryable !== false) return false;
    }
    return true;
})().then(done, () => done(false));
