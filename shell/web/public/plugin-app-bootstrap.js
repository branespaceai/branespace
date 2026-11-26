/* Trusted, hash-pinned bootstrap for an opaque installed application frame. */
(function () {
  "use strict";

  var HOST_PROTOCOL = "branespace.sandbox_view.host.v1";
  var APPLICATION_PROTOCOL = "branespace.sandbox_view.bridge.v5";
  var AGENT_PROTOCOL = "branespace.sandbox_view.bridge.v6";
  var MAX_SCRIPT_BYTES = 16 * 1024 * 1024;
  var MAX_STYLE_BYTES = 1024 * 1024;
  var MAX_PENDING = 16;
  var NONCE = /^[A-Za-z0-9_-]{32}$/;
  var VIEW_TYPE = /^(?=.{1,255}$)[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*\.v[1-9][0-9]*$/;
  var initialLocation = window.location.href;
  var expectedParentOrigin = new URL(initialLocation).origin;
  var workerDocument = window.location.pathname === "/plugin-worker-app-host.html";
  var validDocument = workerDocument || window.location.pathname === "/plugin-app-host.html";
  // The hash admits this fixed external bootstrap only during initial loading.
  // Retire that script-fetch allowance before any installed code executes.
  // An applied meta policy stays effective even if plugin code removes its DOM node.
  var executionPolicy = document.createElement("meta");
  executionPolicy.httpEquiv = "Content-Security-Policy";
  executionPolicy.content = "script-src 'unsafe-eval'; worker-src " + (workerDocument ? "blob:" : "'none'");
  document.head.appendChild(executionPolicy);
  var evaluate = (0, eval);
  var NativeBlob = window.Blob;
  var NativeWorker = window.Worker;
  var terminateWorker = NativeWorker && NativeWorker.prototype.terminate;
  var createObjectURL = URL.createObjectURL.bind(URL);
  var revokeObjectURL = URL.revokeObjectURL.bind(URL);
  // Read this frame's browser-owned activation through its original getter.
  var activation = navigator.userActivation;
  var activeProperty = activation && Object.getOwnPropertyDescriptor(Object.getPrototypeOf(activation), "isActive");
  var frameHasActivation = activeProperty && activeProperty.get ? activeProperty.get.bind(activation) : function () { return false; };
  var controlPort = null;
  var sendControl = null;
  var closeControl = null;
  var challenge = null;
  var installed = false;

  function exactObject(value, required, optional) {
    if (!value || typeof value !== "object" || Array.isArray(value)) return false;
    var allowed = required.concat(optional || []);
    return required.every(function (key) { return Object.prototype.hasOwnProperty.call(value, key); }) &&
      Object.keys(value).every(function (key) { return allowed.indexOf(key) !== -1; });
  }

  function decodeUtf8(value, maximumBytes) {
    if (typeof value !== "string" || value.length === 0 || value.length % 4 !== 0 ||
      value.length > Math.ceil(maximumBytes / 3) * 4 || /[^A-Za-z0-9+/=]/.test(value)) {
      throw new TypeError("Installed application bytes are invalid.");
    }
    var binary = atob(value);
    if (binary.length < 1 || binary.length > maximumBytes || btoa(binary) !== value) {
      throw new TypeError("Installed application bytes exceed their bound.");
    }
    var bytes = new Uint8Array(binary.length);
    for (var index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  }

  function postControl(kind, message) {
    if (!controlPort || !challenge) return;
    var value = { protocol: HOST_PROTOCOL, kind: kind, challenge: challenge };
    if (message !== undefined) value.message = message;
    try { sendControl(value); } catch (_error) { /* Parent owns teardown. */ }
  }

  function createApi(port, configuration) {
    var protocol = configuration.protocol;
    var post = port.postMessage.bind(port);
    var close = port.close.bind(port);
    var pending = new Map();
    var agentDocument = null;
    var documentEpoch = 0;
    var workers = new Set();
    var urls = new Set();
    var appearanceListeners = new Set();
    var sequence = 0;
    var retired = false;
    var resolveReady;
    var rejectReady;
    var ready = new Promise(function (resolve, reject) { resolveReady = resolve; rejectReady = reject; });
    // A synchronous plugin failure may occur before it has attached a consumer.
    ready.catch(function () {});

    function error(code, message) {
      var failure = new Error(message);
      failure.code = code;
      return failure;
    }
    function retire(notifyHost) {
      if (retired) return;
      retired = true;
      if (notifyHost) {
        try { post({ protocol: protocol, kind: "terminate", mount_nonce: configuration.mount_nonce }); }
        catch (_error) { /* No effect is retried when transport is lost. */ }
      }
      close();
      var failure = error("view_closed", "The application view closed. Pending outcomes were not confirmed.");
      rejectReady(failure);
      pending.forEach(function (entry) { entry.reject(failure); });
      pending.clear();
      workers.forEach(function (worker) { terminateWorker.call(worker); });
      workers.clear();
      urls.forEach(function (url) { revokeObjectURL(url); });
      urls.clear();
      appearanceListeners.clear();
      retireDocument();
    }
    function discard(doc, id) {
      if (id) {
        try { doc.handlers.discardPreview(id); } catch (_error) { /* The app owns its preview. */ }
      }
    }
    function retireDocument() {
      var doc = agentDocument;
      if (!doc) return;
      agentDocument = null;
      if (doc.active) doc.active.abort();
      discard(doc, doc.preview);
    }
    function announceDocument() {
      var epoch = documentEpoch;
      ready.then(function () {
        if (!retired && epoch === documentEpoch) post({ protocol: protocol, kind: "agent_document", mount_nonce: configuration.mount_nonce,
          epoch: epoch, label: agentDocument ? agentDocument.label : null });
      }).catch(function () {});
    }
    function openConversation() {
      if (retired || !agentDocument || !frameHasActivation()) return;
      var epoch = documentEpoch;
      ready.then(function () {
        if (!retired && agentDocument && documentEpoch === epoch && frameHasActivation()) {
          post({ protocol: protocol, kind: "agent_conversation", mount_nonce: configuration.mount_nonce, epoch: epoch });
        }
      }).catch(function () {});
    }
    function openDocument(handlers) {
      if (retired || !handlers || typeof handlers.label !== "string" || !handlers.label.trim() ||
          handlers.label.length > 128 || /[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/.test(handlers.label) ||
          ["revision", "describe", "propose", "discardPreview"].some(function (name) { return typeof handlers[name] !== "function"; })) {
        throw new TypeError("A named live document and complete Agent handlers are required.");
      }
      retireDocument();
      var doc = { handlers: handlers, label: handlers.label, active: null, preview: null };
      agentDocument = doc;
      documentEpoch++;
      announceDocument();
      return Object.freeze({
        finishPreview: function (id) { if (agentDocument === doc && doc.preview === id) doc.preview = null; },
        close: function () {
          if (agentDocument !== doc) return;
          retireDocument();
          documentEpoch++;
          announceDocument();
        },
      });
    }
    async function answerAgent(value, reply) {
      var doc = agentDocument;
      var controller = new AbortController();
      var result = { status: "unavailable" };
      var proposing = value.operation === "propose";
      var invoked = false;
      try {
        if (!doc || value.epoch !== documentEpoch || doc.active || (!proposing && value.operation !== "describe")) return;
        var revision = doc.handlers.revision();
        if (typeof revision !== "string" || !revision.length || revision.length > 128) return;
        if ((value.revision !== null && value.revision !== revision) ||
            (proposing && (!value.revision || (value.replaces || null) !== doc.preview))) {
          result = { status: "stale" };
          return;
        }
        doc.active = controller;
        reply.onmessage = function () { controller.abort(); };
        reply.start();
        var call = Object.freeze({ revision: revision, signal: controller.signal,
          ...(proposing ? { previewId: value.call_id } : {}), ...(value.replaces ? { replacesPreviewId: value.replaces } : {}) });
        invoked = true;
        var response = await doc.handlers[value.operation](JSON.parse(value.payload), call);
        if (controller.signal.aborted || agentDocument !== doc) {
          if (proposing) discard(doc, value.call_id);
          result = { status: proposing ? "outcome_unknown" : "unavailable" };
          return;
        }
        if (doc.handlers.revision() !== revision) {
          if (proposing) discard(doc, value.call_id);
          result = { status: "stale" };
          return;
        }
        if (!proposing) {
          if (!response || typeof response !== "object" || Array.isArray(response)) return;
          var encoded = JSON.stringify(response);
          if (typeof encoded !== "string" || encoded.length > 65536 || new TextEncoder().encode(encoded).byteLength > 65536) return;
          result = { status: "described", revision: revision, payload: encoded, preview_id: doc.preview };
        } else if (response && response.status === "invalid" && typeof response.reason === "string" &&
                   response.reason.length && response.reason.length <= 512 && new TextEncoder().encode(response.reason).byteLength <= 512) {
          discard(doc, value.call_id);
          result = { status: "invalid", reason: response.reason };
        } else if (response && response.status === "previewed") {
          discard(doc, doc.preview);
          doc.preview = value.call_id;
          result = { status: "previewed", revision: revision, preview_id: doc.preview };
        } else {
          discard(doc, value.call_id);
          result = { status: "outcome_unknown" };
        }
      } catch (_error) {
        if (invoked && proposing) { discard(doc, value.call_id); result = { status: "outcome_unknown" }; }
      } finally {
        if (doc && doc.active === controller) doc.active = null;
        try { reply.postMessage(result); } finally { reply.close(); }
      }
    }
    window.addEventListener("pagehide", function () { retire(false); }, { once: true });
    port.onmessageerror = function () { retire(true); };
    port.onmessage = function (event) {
      var value = event.data;
      if (retired || !value || value.protocol !== protocol || value.mount_nonce !== configuration.mount_nonce) return;
      if (protocol === AGENT_PROTOCOL && value.kind === "agent_call" && event.ports && event.ports.length === 1) {
        void answerAgent(value, event.ports[0]);
        return;
      }
      if (protocol === AGENT_PROTOCOL && value.kind === "agent_detach" && agentDocument && value.epoch === documentEpoch) {
        if (agentDocument.active) agentDocument.active.abort();
        discard(agentDocument, agentDocument.preview);
        agentDocument.preview = null;
        return;
      }
      if (value.kind === "host_appearance_changed") {
        appearanceListeners.forEach(function (listener) { listener(value.appearance); });
        return;
      }
      if (typeof value.request_id !== "string") return;
      var entry = pending.get(value.request_id);
      if (!entry) return;
      if (value.kind === "error") {
        pending.delete(value.request_id);
        entry.reject(error(value.code, value.message));
      } else if (value.kind === "response" && value.method === entry.method) {
        pending.delete(value.request_id);
        entry.resolve(value.outcome === "completed" ? value.result : { outcome: value.outcome });
      }
    };
    port.start();

    async function request(method, parameters) {
      await ready;
      if (retired) throw error("view_closed", "The application view is closed.");
      if (pending.size >= MAX_PENDING) throw error("rate_limited", "Too many application requests are pending.");
      var values = parameters === undefined ? {} : parameters;
      if (!values || typeof values !== "object" || Array.isArray(values)) throw new TypeError("Request parameters must be an object.");
      var reserved = ["protocol", "kind", "mount_nonce", "request_id", "method"];
      if (reserved.some(function (key) { return Object.prototype.hasOwnProperty.call(values, key); })) {
        throw new TypeError("Request parameters cannot replace the application envelope.");
      }
      if (!Number.isSafeInteger(sequence + 1)) {
        retire(true);
        throw error("view_closed", "The application request sequence is exhausted.");
      }
      var requestId = String(++sequence);
      var envelope = Object.assign({}, values, {
        protocol: protocol, kind: "request", mount_nonce: configuration.mount_nonce,
        request_id: requestId, method: method,
      });
      return new Promise(function (resolve, reject) {
        pending.set(requestId, { method: method, resolve: resolve, reject: reject });
        try { post(envelope); }
        catch (_error) {
          pending.delete(requestId);
          reject(error("transport_unavailable", "The request could not be sent."));
          retire(true);
        }
      });
    }

    function fileRequest(action, input) {
      if (configuration.file_access.indexOf(action) === -1) return Promise.reject(error("not_authorized", "This application did not declare that file action."));
      if (action === "open") return request("files.open");
      if (!input || !(input.blob instanceof NativeBlob)) return Promise.reject(new TypeError("File contents must be a Blob."));
      var parameters = { name: input.name, media_type: input.mediaType || input.blob.type || "application/octet-stream", blob: input.blob };
      if (action === "save" && input.target !== undefined) parameters.target = input.target;
      return request("files." + action, parameters);
    }
    async function readAsset(resourceId) {
      var result = await request("assets.read", { resource_id: resourceId });
      if (!result || result.resourceId !== resourceId || (result.kind !== "worker" && result.kind !== "data") || !(result.blob instanceof NativeBlob)) {
        retire(true);
        throw error("invalid_response", "The application asset could not be verified.");
      }
      return result;
    }
    async function createWorker(resourceId) {
      if (!configuration.worker_access || !workerDocument || !NativeWorker) throw error("not_authorized", "Dedicated workers are unavailable for this application.");
      var resource = await readAsset(resourceId);
      if (retired) throw error("view_closed", "The application view is closed.");
      if (resource.kind !== "worker") throw new TypeError("The selected resource is not a declared worker.");
      var url = createObjectURL(new NativeBlob([resource.blob], { type: "text/javascript" }));
      urls.add(url);
      try {
        var worker = new NativeWorker(url);
        workers.add(worker);
        Object.defineProperty(worker, "terminate", { value: function () {
          workers.delete(worker);
          terminateWorker.call(worker);
        } });
        return worker;
      } finally {
        revokeObjectURL(url);
        urls.delete(url);
      }
    }
    var api = Object.freeze({
      ...(protocol === AGENT_PROTOCOL ? { agent: Object.freeze({ openDocument: openDocument, openConversation: openConversation }) } : {}),
      ready: ready,
      viewTypeId: configuration.view_type_id,
      fileAccess: Object.freeze(configuration.file_access.slice()),
      workerAccess: configuration.worker_access,
      request: request,
      files: Object.freeze({
        open: function () { return fileRequest("open"); },
        save: function (input) { return fileRequest("save", input); },
        export: function (input) { return fileRequest("export", input); },
        release: function (target) {
          if (configuration.file_access.indexOf("save") === -1) return Promise.reject(error("not_authorized", "This application did not declare file saving."));
          return request("files.release", { target: target });
        },
      }),
      readAsset: readAsset,
      createWorker: createWorker,
      subscribeAppearance: async function (listener) {
        if (typeof listener !== "function") throw new TypeError("An appearance listener is required.");
        appearanceListeners.add(listener);
        try { listener(await request("host.appearance.subscribe")); }
        catch (failure) { appearanceListeners.delete(listener); throw failure; }
        return function () { appearanceListeners.delete(listener); };
      },
      dispose: function () { retire(true); },
    });
    return {
      api: api, retire: retire,
      start: function () {
        if (retired) throw error("view_closed", "The application closed during installation.");
        post({ protocol: protocol, kind: "ready", mount_nonce: configuration.mount_nonce });
        resolveReady();
      },
    };
  }

  function install(event) {
    var value = event.data;
    if (installed || event.ports.length !== 1 ||
      !exactObject(value, ["protocol", "kind", "challenge", "mount_nonce", "view_type_id", "script_bytes_base64", "application_protocol", "file_access", "worker_access"], ["style_bytes_base64"]) ||
      value.protocol !== HOST_PROTOCOL || value.kind !== "install" || value.challenge !== challenge ||
      (value.application_protocol !== APPLICATION_PROTOCOL && value.application_protocol !== AGENT_PROTOCOL) || !NONCE.test(value.mount_nonce) || !VIEW_TYPE.test(value.view_type_id) ||
      value.worker_access !== workerDocument || !Array.isArray(value.file_access) || value.file_access.length > 3 ||
      value.file_access.some(function (action, index, actions) { return ["open", "save", "export"].indexOf(action) === -1 || actions.indexOf(action) !== index; })) return;
    installed = true;
    var runtime;
    try {
      var source = decodeUtf8(value.script_bytes_base64, MAX_SCRIPT_BYTES);
      var style = value.style_bytes_base64 === undefined ? null : decodeUtf8(value.style_bytes_base64, MAX_STYLE_BYTES);
      runtime = createApi(event.ports[0], {
        protocol: value.application_protocol, mount_nonce: value.mount_nonce, view_type_id: value.view_type_id,
        file_access: value.file_access.slice(), worker_access: value.worker_access,
      });
      Object.defineProperty(window, "braneView", { value: runtime.api, configurable: false, writable: false });
      if (style !== null) {
        var element = document.createElement("style");
        element.textContent = style;
        document.head.appendChild(element);
      }
      evaluate(source);
      source = "";
      style = null;
      if (window.location.href !== initialLocation) throw new Error("Installed application navigated.");
      runtime.start();
      postControl("installed");
    } catch (_error) {
      if (runtime) runtime.retire(false); else event.ports[0].close();
      postControl("failed", "Installed application execution failed.");
    } finally {
      closeControl();
      controlPort = null;
    }
  }
  function acceptChallenge(event) {
    var value = event.data;
    if (!validDocument || controlPort || event.source !== window.parent || event.origin !== expectedParentOrigin || event.ports.length !== 1 ||
      !exactObject(value, ["protocol", "kind", "challenge"]) || value.protocol !== HOST_PROTOCOL || value.kind !== "challenge" || !NONCE.test(value.challenge)) return;
    window.removeEventListener("message", acceptChallenge);
    challenge = value.challenge;
    controlPort = event.ports[0];
    sendControl = controlPort.postMessage.bind(controlPort);
    closeControl = controlPort.close.bind(controlPort);
    controlPort.onmessage = install;
    controlPort.onmessageerror = function () { closeControl(); controlPort = null; };
    controlPort.start();
    postControl("ready");
  }
  window.addEventListener("message", acceptChallenge);
})();
