"""Real installed-product privacy and lifecycle acceptance phase."""

from __future__ import annotations

from collections.abc import Mapping

from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.web_shell.acceptance.phase_contracts import (
    AcceptanceContext,
    phase_evidence,
)
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.browser import (
    BROWSER_COMMAND_SECONDS,
    BrowserPhase,
    require_authority_state,
    require_scrubbed_url,
    safari_phase,
)
from tools.web_shell.runtime_harness.http import redeem_command_handoff, request
from tools.web_shell.runtime_harness.privacy_probe import (
    CATEGORY_IDS,
    MarkerCustody,
    artifact_payloads,
    digest,
    exercise_lifecycle,
    process_argument_scan,
    record_digest,
    scan_payloads,
    scan_tree,
)
from tools.web_shell.runtime_harness.runtime import (
    InstalledWebShellWorkspace,
    installed_web_shell_workspace,
)

_BROWSER_PRIVACY_SCRIPT = "".join(
    (
        "const done=arguments[arguments.length-1];",
        "const markers=arguments[0];const bearer=arguments[1];",
        "(async()=>{const sources=[];",
        "const add=value=>{if(typeof value==='string')sources.push(value);",
        "else{try{sources.push(JSON.stringify(value));}catch{sources.push('[opaque]');}}};",
        "const payload={};for(let index=0;index<markers.length;index+=1){",
        "payload['category_'+index]=markers[index];}",
        "const response=await fetch('/api/v1/agent-sessions?privacy-probe=1',{method:'POST',",
        "headers:{Authorization:'Bearer '+bearer,'Content-Type':'application/json',",
        "Accept:'application/json','Idempotency-Key':'00000000-0000-4000-8000-000000000002'},",
        "body:JSON.stringify(payload)+' trailing-invalid-json'});",
        "add(await response.text());for(const [key,value] of response.headers)add(key+':'+value);",
        "add(location.href);add(document.cookie);add(document.documentElement.outerHTML);",
        "add(document.body?.innerText??'');",
        "for(let index=0;index<localStorage.length;index+=1){const key=localStorage.key(index);",
        "add(key);add(localStorage.getItem(key));}",
        "for(let index=0;index<sessionStorage.length;index+=1){",
        "const key=sessionStorage.key(index);add(key);add(sessionStorage.getItem(key));}",
        "const resourceEntries=performance.getEntriesByType('resource');",
        "for(const entry of performance.getEntries())add(entry.name);",
        "const requestEntryCount=resourceEntries.filter(entry=>{",
        "try{const url=new URL(entry.name);return url.pathname==='/api/v1/agent-sessions'",
        "&&url.search==='?privacy-probe=1';}",
        "catch{return false;}}).length;",
        "const databases=await indexedDB.databases();",
        "for(const item of databases){if(typeof item.name!=='string')continue;add(item.name);",
        "const values=await new Promise(resolve=>{const found=[];",
        "const opened=indexedDB.open(item.name,item.version);opened.onerror=()=>resolve(found);",
        "opened.onsuccess=()=>{const database=opened.result;const stores=[...database.objectStoreNames];",
        "if(stores.length===0){database.close();resolve(found);return;}",
        "let pending=stores.length;for(const store of stores){found.push(store);",
        "const transaction=database.transaction(store,'readonly');",
        "const get=transaction.objectStore(store).getAll();",
        "get.onsuccess=()=>found.push(get.result);get.onerror=()=>found.push('[unreadable]');",
        "const finish=()=>{pending-=1;if(pending===0){database.close();resolve(found);}};",
        "transaction.oncomplete=finish;transaction.onabort=finish;}};});",
        "for(const value of values)add(value);}",
        "const cacheNames=await caches.keys();for(const name of cacheNames){add(name);",
        "const cache=await caches.open(name);for(const cached of await cache.keys()){",
        "add(cached.url);const cachedResponse=await cache.match(cached);",
        "if(cachedResponse)add(await cachedResponse.text());}}",
        "let exact=0;let structural=0;for(const source of sources){",
        "for(const marker of markers){if(source.includes(marker))exact+=1;}",
        "if(source.includes(bearer))exact+=1;",
        "if(/branespace_(?:presenter_)?handoff=[A-Za-z0-9_-]{43}/.test(source))structural+=1;",
        "if(/Bearer [A-Za-z0-9._~+\\/-]{16,}/.test(source))structural+=1;",
        "if(/hmac-sha256:[0-9a-f]{64}/.test(source))structural+=1;}",
        "return {requestStatus:response.status,sourceCount:sources.length,",
        "scannedCharacterCount:sources.reduce((total,value)=>total+value.length,0),",
        "exactMarkerHitCount:exact,structuralSecretHitCount:structural,",
        "requestEntryCount,",
        "databaseCount:databases.length,cacheCount:cacheNames.length,",
        "serviceWorkerCount:(await navigator.serviceWorker.getRegistrations()).length};",
        "})().then(done,()=>done({failed:true}));",
    )
)


def run(context: AcceptanceContext) -> Mapping[str, object]:
    markers = MarkerCustody.create()
    try:
        with installed_web_shell_workspace(context) as workspace:
            browser_scan, argv_scan, browser_session = _browser_probe(
                context,
                workspace,
                markers,
            )
            lifecycle = exercise_lifecycle(context, workspace, markers.needles())
            home_scan = scan_tree("home", workspace.home, markers.needles())
            logs_scan = scan_tree("logs", workspace.home / "logs", markers.needles())
            settled = workspace.require_quiescent()
            if settled.orphan_child_count or settled.orphan_listener_count:
                raise WebShellAcceptanceError("installed Web Shell workspace did not settle")

        artifact_scan = scan_payloads(
            "artifacts",
            artifact_payloads(context),
            markers.needles(),
        )
        diagnostics_scan = scan_tree(
            "diagnostics",
            context.diagnostics.root,
            markers.needles(),
        )
        lifecycle_digest = digest(canonical_json_bytes(lifecycle))
        failed_start_digest = lifecycle.get("failed_start_output_scan_sha256")
        if type(failed_start_digest) is not str:
            raise WebShellAcceptanceError("installed lifecycle scan digest was unavailable")
        component_digests = {
            "artifact_scan_sha256": record_digest(artifact_scan),
            "browser_scan_sha256": record_digest(browser_scan),
            "diagnostics_scan_sha256": record_digest(diagnostics_scan),
            "home_scan_sha256": record_digest(home_scan),
            "logs_scan_sha256": record_digest(logs_scan),
            "process_argv_scan_sha256": record_digest(argv_scan),
        }
        lifecycle_observations = {
            "browser_closure_clean": True,
            "core_loss_clean": True,
            "failed_start_output_scan_sha256": failed_start_digest,
            "failed_startup_clean": True,
            "forced_shutdown_clean": True,
            "lifecycle_evidence_sha256": lifecycle_digest,
            "lifecycle_scenario_count": 5,
            "orphan_child_count": 0,
            "orphan_listener_count": 0,
            "private_home_reused": True,
            "shell_loss_clean": True,
            "unauthorized_retry_count": 0,
        }
        projection = phase_evidence(
            "privacy_and_recovery",
            {
                **component_digests,
                **lifecycle_observations,
                "marker_category_count": len(CATEGORY_IDS),
            },
            webdriver_sessions=(browser_session,),
        )
        projection_scan = scan_payloads(
            "evidence_projection",
            (canonical_json_bytes(projection),),
            markers.needles(),
        )
        projection_digest = record_digest(projection_scan)
        privacy_record = {
            "schema_id": "branespace.web_shell_privacy_scan.v1",
            "schema_version": 1,
            "category_ids": list(CATEGORY_IDS),
            "surface_scan_sha256": component_digests,
            "evidence_projection_scan_sha256": projection_digest,
            "final_evidence_additions": [
                "evidence_projection_scan_sha256",
                "final_evidence_field_policy_enforced",
                "privacy_scan_sha256",
            ],
        }
        privacy_digest = digest(canonical_json_bytes(privacy_record))
        evidence = phase_evidence(
            "privacy_and_recovery",
            {
                **component_digests,
                **lifecycle_observations,
                "evidence_projection_scan_sha256": projection_digest,
                "final_evidence_field_policy_enforced": True,
                "marker_category_count": len(CATEGORY_IDS),
                "privacy_scan_sha256": privacy_digest,
            },
            webdriver_sessions=(browser_session,),
        )
        scan_payloads(
            "final_evidence",
            (canonical_json_bytes(evidence),),
            markers.needles(),
        )
        return evidence
    finally:
        markers.close()


def _browser_probe(
    context: AcceptanceContext,
    workspace: InstalledWebShellWorkspace,
    markers: MarkerCustody,
) -> tuple[dict[str, object], dict[str, object], Mapping[str, object]]:
    product = workspace.launch()
    try:
        launch = product.launch
        authority = redeem_command_handoff(launch)
        markers.add_sensitive(
            launch.command_handoff,
            launch.presenter_handoff,
            authority.raw(),
        )
        with safari_phase(context) as browser:
            browser.preflight_origin(launch.origin)
            browser.driver.navigate(launch.plain_url(path="/developer"))
            require_authority_state(browser, ready=False)
            require_scrubbed_url(browser, origin=launch.origin)
            browser.require_storage_postcondition(record_required=False)
            state_scan = _browser_state_scan(browser, markers, authority.raw())
            argv_scan = process_argument_scan(markers.needles())
            browser.require_storage_postcondition(record_required=False)
            browser.clear_origin_storage()
            browser_session = browser.evidence()

        status = request(launch.origin, "GET", "/api/v1/status")
        if status.status != 200:
            raise WebShellAcceptanceError("browser closure changed installed product state")
        response_scan = scan_payloads(
            "browser_status_response",
            (
                status.body,
                canonical_json_bytes([list(item) for item in status.headers]),
            ),
            markers.needles(),
        )
        return (
            {
                "schema_id": "branespace.web_shell_browser_privacy_scan.v1",
                "schema_version": 1,
                "browser_state_scan_sha256": record_digest(state_scan),
                "post_browser_close_response_scan_sha256": record_digest(response_scan),
                "product_alive_after_browser_close": True,
            },
            argv_scan,
            browser_session,
        )
    finally:
        product.close()
        workspace.require_quiescent()


def _browser_state_scan(
    browser: BrowserPhase,
    markers: MarkerCustody,
    bearer: str,
) -> dict[str, object]:
    value = browser.driver.execute_async_script(
        _BROWSER_PRIVACY_SCRIPT,
        arguments=(list(markers.marker_strings()), bearer),
        timeout_seconds=BROWSER_COMMAND_SECONDS,
    )
    expected = {
        "requestStatus",
        "sourceCount",
        "scannedCharacterCount",
        "exactMarkerHitCount",
        "structuralSecretHitCount",
        "requestEntryCount",
        "databaseCount",
        "cacheCount",
        "serviceWorkerCount",
    }
    if type(value) is not dict or set(value) != expected:
        raise WebShellAcceptanceError("Safari privacy scan result was invalid")
    if any(type(value[name]) is not int or value[name] < 0 for name in expected):
        raise WebShellAcceptanceError("Safari privacy scan result was invalid")
    if (
        value["requestStatus"] not in {400, 422}
        or value["requestEntryCount"] != 1
        or value["exactMarkerHitCount"] != 0
        or value["structuralSecretHitCount"] != 0
        or value["serviceWorkerCount"] != 0
    ):
        raise WebShellAcceptanceError("Safari privacy scan detected disclosure")
    return {
        "schema_id": "branespace.web_shell_browser_state_scan.v1",
        "schema_version": 1,
        "request_rejected_before_commit": True,
        "request_count": value["requestEntryCount"],
        "source_count": value["sourceCount"],
        "scanned_character_count": value["scannedCharacterCount"],
        "database_count": value["databaseCount"],
        "cache_count": value["cacheCount"],
        "service_worker_count": value["serviceWorkerCount"],
        "exact_marker_hit_count": 0,
        "structural_secret_hit_count": 0,
    }


__all__ = ("run",)
