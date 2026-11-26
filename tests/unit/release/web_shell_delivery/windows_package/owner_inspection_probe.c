/* Disposable elevated peer and hostile child for real owner-entry inspection. */
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <bcrypt.h>
#include <stdio.h>
#include <strsafe.h>
#include "application_files.h"
#include <stdlib.h>
#include <string.h>
#include "owner_channel.h"
#include "consumer_registry.h"
#include "owner_launch.h"
#include "owner_inspection.h"
#include "owner_preparation.h"
#include "../removal/files.h"
#include "application_guard.h"
#include "application_lease.h"

static int digest(const char *body, size_t length, char output[67]) {
    BCRYPT_ALG_HANDLE algorithm = NULL; BCRYPT_HASH_HANDLE hash = NULL;
    BYTE raw[32]; int ok = 0;
    if (BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, NULL, 0) < 0 ||
        BCryptCreateHash(algorithm, &hash, NULL, 0, NULL, 0, 0) < 0 ||
        BCryptHashData(hash, (PUCHAR)body, (ULONG)length, 0) < 0 ||
        BCryptFinishHash(hash, raw, sizeof(raw), 0) < 0) goto done;
    memcpy(output,"1\n",2);
    const char hex[]="0123456789abcdef";
    for (unsigned i=0;i<32;++i) { output[2+i*2]=hex[raw[i]>>4]; output[3+i*2]=hex[raw[i]&15]; }
    output[66]='\n';ok=1;
done:
    if (hash) BCryptDestroyHash(hash);
    if (algorithm) BCryptCloseAlgorithmProvider(algorithm,0);
    return ok;
}

/* Deliberate control-plane interference in a disposable task, never an instance
 * service. Parent PowerShell changes only the freshly registered test task. */
static int launch_control(const wchar_t *app, const wchar_t *sid,
                          const wchar_t *id, const wchar_t *scenario) {
    BwOwnerLaunch *launch=bw_owner_launch_prepare(app,sid,id), *collision=NULL;
    int code=1, finished=0;
    if (!wcscmp(scenario,L"reject")) {
        if (!launch) { puts("control-verified");return 0; }
        bw_owner_launch_release(launch);return 1;
    }
    ULONGLONG until = GetTickCount64() + 10000;
    if (!launch || !bw_owner_launch_start(launch, until)) goto done;
    puts("started");fflush(stdout);
    if (!wcscmp(scenario,L"repeat")) {
        if (bw_owner_launch_start(launch, until)) goto done;
    } else if (!wcscmp(scenario,L"collision")) {
        collision=bw_owner_launch_prepare(app,sid,id);
        if (!collision || bw_owner_launch_start(collision, until) || bw_owner_launch_finish(collision,1000)) goto done;
    } else if (!wcscmp(scenario,L"changed") || !wcscmp(scenario,L"missing")) {
        char instruction[32];
        if (!fgets(instruction,sizeof(instruction),stdin) || strcmp(instruction,"finish\n")) goto done;
        finished=1;
        if (bw_owner_launch_finish(launch,1000)) goto done;
    } else goto done;
    if (!finished) {
        finished=1;
        if (!bw_owner_launch_finish(launch,5000)) goto done;
    }
    puts("control-verified");code=0;
done:
    if (launch && !finished) bw_owner_launch_finish(launch,5000);
    bw_owner_launch_release(collision);bw_owner_launch_release(launch);
    return code;
}

/* Positive native-launch probe needs no private registration: a real native
 * entry connects under the requested unelevated identity, then rejects the
 * intentionally invalid public request before Python/private-state access. */
static int launch_native(const wchar_t *app, const wchar_t *owner, const wchar_t *id) {
    char sid[184],request_id[37],response[8];size_t length=0;
    if (!WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,owner,-1,sid,sizeof(sid),NULL,NULL) ||
        !WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,id,-1,request_id,sizeof(request_id),NULL,NULL)) return 2;
    BwOwnerLaunch *launch=bw_owner_launch_prepare(app,owner,id);
    BwOwnerChannel *channel=bw_owner_listen(sid,request_id);
    int code=5;
    if (!launch || !channel) goto done;
    puts("ready");fflush(stdout);
    if (!bw_owner_launch_start(launch, GetTickCount64() + 10000)) goto done;
    code=4;
    if (!bw_owner_accept(channel,10000)) goto done;
    code=7;
    if (!bw_owner_send(channel,"not-an-inspection-request",25,1000) ||
        !bw_owner_receive(channel,response,sizeof(response),&length,10000) ||
        length!=3 || memcmp(response,"-1\n",3)) goto done;
    puts("native-owner-launched-and-rejected-malformed-request");code=0;
done:
    bw_owner_close(channel);
    if (launch) {
        int clean=bw_owner_launch_finish(launch,5000);
        printf("temporary-task-cleanup=%d\n",clean);
        if (!clean) code=6;
    }
    bw_owner_launch_release(launch);
    return code;
}

/* The real installer coordinator: the fixture controls only the peer's
 * private registration and whether its requested reply should be accepted. */
static int coordinated(const wchar_t *app, const wchar_t *owner, const wchar_t *id,
                       const wchar_t *scenario) {
    BwConsumerSnapshot *snapshot = NULL;
    char sid[184], request_id[37];
    if (wcscmp(scenario,L"valid") && wcscmp(scenario,L"changed")) return 2;
    if (!WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,owner,-1,sid,sizeof(sid),NULL,NULL) ||
        !WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,id,-1,request_id,sizeof(request_id),NULL,NULL) ||
        bw_consumers_freeze(app,0,&snapshot) != BW_CONSUMERS_OK) return 3;
    puts("ready");fflush(stdout);
    int result = bw_inspect_registered_owner(snapshot,sid,request_id);
    printf("inspection-result=%d\n", result);
    bw_consumers_release(snapshot);
    return result == (!wcscmp(scenario,L"valid") ? BW_CONSUMERS_OK : BW_CONSUMERS_UNAVAILABLE) ? 0 : 4;
}

/* The elevated fixture retains only public inventory while the ordinary
 * account exercises private selected-storage preflight. No update is admitted. */
static int hold_inventory(const wchar_t *app) {
    BwConsumerSnapshot *snapshot = NULL;
    char command[32];
    if (bw_consumers_freeze(app,0,&snapshot) != BW_CONSUMERS_OK) return 3;
    puts("ready");fflush(stdout);
    int ok = fgets(command,sizeof(command),stdin) && !strcmp(command,"release\n") &&
        bw_consumers_current(snapshot);
    bw_consumers_release(snapshot);
    if (ok) puts("public-inventory-unchanged");
    return ok ? 0 : 4;
}

/* Read-only observation of rename access. Opening with DELETE does not delete
 * or rename anything; a live directory reader must exclude it before stop. */
static int directory_move_access(const wchar_t *application) {
    HANDLE directory = CreateFileW(application, DELETE | FILE_READ_ATTRIBUTES | READ_CONTROL,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, NULL);
    if (directory == INVALID_HANDLE_VALUE)
        return GetLastError() == ERROR_SHARING_VIOLATION ? 0 : -1;
    return CloseHandle(directory) ? 1 : -1;
}

static int observed_update_phase(const char *phase, int result) {
    fprintf(stderr, "native-update-phase name=%s result=%d\n", phase, result);
    fflush(stderr);
    return result;
}

/* Entire native authentication/materialization/owner-preflight chain. Only the
 * fixture child's portable-release checks are substituted; its storage is real. */
static int preflight(int argc, wchar_t **argv) {
    if (argc != 13) return 2;
    char version[24], compatibility[65], archive[65], pin[65], sid[184], id[37];
    ULONGLONG bytes = 0;
    for (const wchar_t *p = argv[10]; *p; ++p) {
        if (*p < L'0' || *p > L'9' || bytes > (0x7fffffffffffffffULL - (unsigned)(*p - L'0')) / 10) return 2;
        bytes = bytes * 10 + (unsigned)(*p - L'0');
    }
    if (!bytes ||
        !WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, argv[7], -1, version, sizeof(version), NULL, NULL) ||
        !WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, argv[8], -1, compatibility, sizeof(compatibility), NULL, NULL) ||
        !WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, argv[9], -1, archive, sizeof(archive), NULL, NULL) ||
        !WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, argv[11], -1, pin, sizeof(pin), NULL, NULL) ||
        !WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, argv[3], -1, sid, sizeof(sid), NULL, NULL) ||
        !WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, argv[4], -1, id, sizeof(id), NULL, NULL)) return 2;
    const char *pins[] = {pin};
    struct bw_payload_selection selection = {version, "x86_64", compatibility, archive, bytes, pins, 1};
    BwVerifiedPayload *payload = bw_payload_verify(argv[5], &selection);
    /* Match the product installer: this helper also admits a full Python/Core
     * application, rather than only the small native contract fixtures. */
    BwVerifiedCandidate *candidate = payload ? bw_candidate_prepare(payload, argv[6], 120000) : NULL;
    BwConsumerSnapshot *snapshot = NULL;
    int code = 3;
    if (!candidate || bw_consumers_freeze(argv[2], 0, &snapshot) != BW_CONSUMERS_OK) goto done;
    puts("candidate-ready"); fflush(stdout);
    if (!wcscmp(argv[1], L"prepare")) {
        if (!wcscmp(argv[12], L"unreserved")) {
            BwOwnerPreparation *owner = bw_owner_preparation_open(snapshot, candidate, sid, id, 120000);
            int ready = owner && bw_owner_preparation_prepare(owner, 120000);
            int stopped = ready && bw_owner_preparation_stop(owner, 120000);
            bw_owner_preparation_release(owner);
            printf("preparation-unreserved-stop-refused=%d\n", ready && !stopped);
            code = ready && !stopped ? 0 : 4;
        } else {
            BwOwnerGroup *group = bw_owner_group_open(snapshot, candidate, id);
            int ready = group && bw_owner_group_prepare(group);
            if (!wcscmp(argv[12], L"stop") || !wcscmp(argv[12], L"complete") || !wcscmp(argv[12], L"retain-published") || !wcscmp(argv[12], L"early-stop")) {
                int before_access = ready ? directory_move_access(argv[2]) : -2;
                int excluded_before_stop = before_access == 0;
                int stopped = excluded_before_stop && bw_owner_group_stop(group);
                int after_access = stopped ? directory_move_access(argv[2]) : -2;
                int released_after_stop = after_access == 1;
                int verified = released_after_stop && bw_owner_group_ready(group) &&
                    !bw_owner_group_stop(group) && !bw_owner_group_cancel(group);
                if (!wcscmp(argv[12], L"early-stop")) {
                    verified = excluded_before_stop && !stopped && !bw_owner_group_ready(group) &&
                        !bw_owner_group_stop(group) && !bw_owner_group_cancel(group);
                }
                fprintf(stderr, "stopped-directory-custody before_access=%d after_access=%d\n",
                    before_access, after_access);
                if (!wcscmp(argv[12], L"complete")) {
                    verified = observed_update_phase("publish", verified && bw_owner_group_publish(group) &&
                        !bw_owner_group_publish(group) && !bw_owner_group_ready(group) &&
                        !bw_owner_group_cancel(group) && bw_candidate_current(candidate));
                    verified = observed_update_phase("admit", verified && bw_owner_group_admit(group) &&
                        !bw_owner_group_admit(group));
                    verified = observed_update_phase("select", verified && bw_owner_group_select(group) &&
                        !bw_owner_group_select(group) && !bw_owner_group_cancel(group));
                    verified = observed_update_phase("complete-files", verified && bw_owner_group_complete_files(group) &&
                        !bw_owner_group_complete_files(group));
                    verified = observed_update_phase("public-records", verified && bw_owner_group_publish_registrations(group) &&
                        !bw_owner_group_publish_registrations(group));
                    verified = observed_update_phase("private-completion", verified && bw_owner_group_complete(group) &&
                        !bw_owner_group_complete(group));
                }
                if (!wcscmp(argv[12], L"retain-published")) {
                    verified = verified && bw_owner_group_publish(group) && !bw_owner_group_publish(group);
                }
                /* Stop mode deliberately loses contact and retains private journals.
                 * Complete mode settles the account before releasing the group. */
                bw_owner_group_release(group);
                printf("%s=%d\n", !wcscmp(argv[12], L"complete") ? "stopped-private-update-completed-and-task-settled" :
                    !wcscmp(argv[12], L"retain-published") ? "preparation-published-and-reservation-retained" :
                    !wcscmp(argv[12], L"early-stop") ? "preparation-early-stop-reservation-retained" :
                    "preparation-stopped-and-reservation-retained", verified);
                code = verified ? 0 : 4;
            } else if (!wcscmp(argv[12], L"disconnect")) {
                bw_owner_group_release(group);
                printf("preparation-disconnected-after-ready=%d\n", ready);
                code = ready ? 0 : 4;
            } else {
                int cancelled = ready && bw_owner_group_cancel(group);
                bw_owner_group_release(group);
                printf("preparation-result=%d\n", ready && cancelled);
                code = ready && cancelled ? 0 : 4;
            }
        }
    } else {
        int result = bw_preflight_registered_owner(snapshot, candidate, sid, id);
        printf("preflight-result=%d\n", result);
        code = result == (!wcscmp(argv[12], L"valid") ? BW_CONSUMERS_OK : BW_CONSUMERS_UNAVAILABLE) ? 0 : 4;
    }
done:
    bw_consumers_release(snapshot); bw_candidate_release(candidate); bw_payload_release(payload);
    return code;
}

/* Exact product owner protocol with real private task/record cleanup. The
 * hosted parent manually starts the native peer because it has no GUI login. */
static int removal(const wchar_t *app, const wchar_t *owner_sid,
    const wchar_t *operation, const wchar_t *scenario) {
    char sid[184], id[37], intent[192], observed[192]; DWORD length = 0, observed_size = 0;
    BwConsumerSnapshot *snapshot = NULL, *empty = NULL;
    BwOwnerRemoval *owner = NULL;
    BranespaceWindowsUpdateGuard *guard = NULL;
    int code = 4, stage = 0;
    if (!WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, owner_sid, -1, sid, sizeof(sid), NULL, NULL) ||
        !WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, operation, -1, id, sizeof(id), NULL, NULL) ||
        (wcscmp(scenario, L"cancel") && wcscmp(scenario, L"unreserved") && wcscmp(scenario, L"retire"))) return 2;
    if (bw_consumers_freeze(app, 0, &snapshot) != BW_CONSUMERS_OK ||
        !bw_owner_removal_intent(snapshot, id, intent, &length)) goto done;
    stage = 1; puts("ready"); fflush(stdout);
    owner = bw_owner_removal_open(snapshot, sid, id, 120000);
    if (!owner || !bw_owner_removal_prepare(owner, 120000) ||
        !bw_owner_removal_reservation(owner, observed, &observed_size) ||
        length != observed_size || memcmp(intent, observed, length)) goto done;
    stage = 2;
    if (!wcscmp(scenario, L"cancel")) {
        if (!bw_owner_removal_cancel(owner, 30000) || bw_owner_removal_cancel(owner, 1000) ||
            !bw_consumers_current(snapshot)) goto done;
    } else {
        if (!wcscmp(scenario, L"retire") &&
            branespace_windows_update_guard(app, intent, length, BRANESPACE_GUARD_RESERVE, &guard) != BRANESPACE_GUARD_OK) goto done;
        stage = 3;
        if (bw_consumers_thaw(snapshot) != BW_CONSUMERS_OK) goto done;
        int retired = bw_owner_removal_retire(owner, 120000);
        if (!wcscmp(scenario, L"unreserved")) {
            if (retired || bw_owner_removal_retire(owner, 1000) || bw_owner_removal_cancel(owner, 1000)) goto done;
        } else {
            size_t count = 1;
            if (!retired || bw_owner_removal_retire(owner, 1000) || bw_owner_removal_cancel(owner, 1000) ||
                bw_consumers_freeze(app, 1, &empty) != BW_CONSUMERS_OK ||
                !bw_consumers_records(empty, &count) || count || !bw_consumers_current(empty)) goto done;
        }
    }
    stage = 4; code = 0;
done:
    bw_consumers_release(empty);
    bw_owner_removal_release(owner);
    bw_consumers_release(snapshot);
    if (guard) branespace_windows_update_guard_close(guard); /* Keep the durable hold. */
    fprintf(stderr, "native-removal-stage=%d result=%d\n", stage, code);
    if (!code) puts("native-removal-coordinator-settled");
    return code;
}

static int removal_group(const wchar_t *app, const wchar_t *operation, const wchar_t *scenario) {
    char id[37];
    BwConsumerSnapshot *snapshot = NULL;
    BwRemovalGroup *group = NULL;
    int code = 4, stage = 0;
    if (!WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, operation, -1, id, sizeof(id), NULL, NULL) ||
        (wcscmp(scenario, L"cancel") && wcscmp(scenario, L"busy") && wcscmp(scenario, L"retire") &&
         wcscmp(scenario, L"files") && wcscmp(scenario, L"receipt-block"))) return 2;
    if (bw_consumers_freeze(app, 0, &snapshot) != BW_CONSUMERS_OK) goto done;
    stage = 1; puts("ready"); fflush(stdout);
    group = bw_removal_group_open(snapshot, id);
    if (!group) goto done;
    stage = 2;
    int prepared = bw_removal_group_prepare(group);
    if (!wcscmp(scenario, L"busy")) {
        if (prepared || bw_removal_group_cancel(group) || bw_removal_group_retire(group) ||
            !bw_consumers_current(snapshot)) goto done;
    } else {
        if (!prepared || bw_removal_group_prepare(group)) goto done;
        stage = 3;
        if (!wcscmp(scenario, L"cancel")) {
            if (!bw_removal_group_cancel(group) || bw_removal_group_cancel(group) ||
                bw_removal_group_retire(group) || !bw_consumers_current(snapshot)) goto done;
        } else if (!bw_removal_group_retire(group) || bw_removal_group_retire(group) ||
            bw_removal_group_cancel(group) || !bw_consumers_thawed(snapshot)) goto done;
    }
    stage = 4;
    if (!wcscmp(scenario, L"files") || !wcscmp(scenario, L"receipt-block")) {
        HANDLE held = INVALID_HANDLE_VALUE;
        if (!wcscmp(scenario, L"receipt-block")) {
            wchar_t *path = HeapAlloc(GetProcessHeap(), 0, PATH_CAPACITY*sizeof(wchar_t));
            if (!path || FAILED(StringCchCopyW(path, PATH_CAPACITY, app))) {
                if (path) HeapFree(GetProcessHeap(), 0, path);
                goto done;
            }
            wchar_t *name = wcsrchr(path, L'\\');
            if (!name) { HeapFree(GetProcessHeap(), 0, path); goto done; }
            *name = L'\0';
            wchar_t *pending = HeapAlloc(GetProcessHeap(), 0, PATH_CAPACITY*sizeof(wchar_t));
            if (pending && SUCCEEDED(StringCchPrintfW(pending, PATH_CAPACITY, L"%s\\.%s.branespace-update-pending", path, name+1)))
                held = CreateFileW(pending, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                    NULL, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, NULL);
            if (pending) HeapFree(GetProcessHeap(), 0, pending);
            HeapFree(GetProcessHeap(), 0, path);
            if (held == INVALID_HANDLE_VALUE) goto done;
        }
        int result = bw_removal_files_begin(group);
        if (held != INVALID_HANDLE_VALUE) CloseHandle(held);
        if (result != (!wcscmp(scenario, L"files") ? 0 : 75) ||
            bw_removal_files_begin(group) != 75) goto done;
        if (GetFileAttributesW(app) != INVALID_FILE_ATTRIBUTES || GetLastError() != ERROR_FILE_NOT_FOUND) goto done;
    }
    code = 0;
done:
    bw_removal_group_release(group);
    bw_consumers_release(snapshot);
    fprintf(stderr, "native-removal-group-stage=%d result=%d\n", stage, code);
    if (!code) puts("native-removal-group-settled");
    return code;
}

static int hold_root(const wchar_t *path) {
    HANDLE directory = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
        NULL, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, NULL);
    if (directory == INVALID_HANDLE_VALUE) return 1;
    puts("root-held"); fflush(stdout);
    char line[16];
    int ok = fgets(line, sizeof(line), stdin) && !strcmp(line, "release\n");
    if (!CloseHandle(directory)) ok = 0;
    return ok ? 0 : 1;
}

int wmain(int argc,wchar_t **argv) {
    if (argc==2 && !wcscmp(argv[1],L"finish-remove")) return bw_removal_files_finish();
    if (argc==3 && !wcscmp(argv[1],L"hold-root")) return hold_root(argv[2]);

    if (argc==5 && !wcscmp(argv[1],L"remove-group")) return removal_group(argv[2],argv[3],argv[4]);
    if (argc==6 && !wcscmp(argv[1],L"remove")) return removal(argv[2],argv[3],argv[4],argv[5]);
    if (argc == 3 && !wcscmp(argv[1], L"lease")) {
        HANDLE lease = INVALID_HANDLE_VALUE;
        int result = branespace_windows_application_lease(argv[2], &lease);
        if (lease != INVALID_HANDLE_VALUE) CloseHandle(lease);
        return result;
    }
    if (argc > 1 && (!wcscmp(argv[1], L"preflight") || !wcscmp(argv[1], L"prepare"))) return preflight(argc, argv);
    /* This PE also stands in for a child that refuses to read its request and
     * emits untrusted output. The parent must close its job/writer and redact it. */
    if (argc>=2 && !wcscmp(argv[1],L"-I")) {
        DWORD count=0; char raw[4096]; memset(raw,'X',sizeof(raw));
        WriteFile(GetStdHandle(STD_OUTPUT_HANDLE),raw,sizeof(raw),&count,NULL);
        Sleep(10000); return 99;
    }
    if (argc==6 && !wcscmp(argv[1],L"coordinate")) return coordinated(argv[2],argv[3],argv[4],argv[5]);
    if (argc==5 && !wcscmp(argv[1],L"launch-native")) return launch_native(argv[2],argv[3],argv[4]);
    if (argc==6 && !wcscmp(argv[1],L"launch-control")) return launch_control(argv[2],argv[3],argv[4],argv[5]);
    if (argc==3 && !wcscmp(argv[1],L"hold")) return hold_inventory(argv[2]);
    if (argc==3 && !wcscmp(argv[1],L"initialize")) return bw_consumer_initialize(argv[2])==1?0:1;
    if (argc!=6 || (wcscmp(argv[1],L"serve") && wcscmp(argv[1],L"schedule"))) return 2;
    int schedule=!wcscmp(argv[1],L"schedule");
    BwOwnerLaunch *launch=NULL;
    char sid[184],id[37],expected[67];
    if (!WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,argv[3],-1,sid,sizeof(sid),NULL,NULL) ||
        !WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,argv[4],-1,id,sizeof(id),NULL,NULL)) return 3;
    BwConsumerSnapshot *snapshot=NULL;
    BwOwnerChannel *channel=NULL;
    char *request=HeapAlloc(GetProcessHeap(),HEAP_ZERO_MEMORY,1024UL*512+8192);
    size_t count=0,used=0,own=0;
    int code=4;
    if (!request || bw_consumers_freeze(argv[2],0,&snapshot)!=1) goto done;
    const struct bw_consumer *records=bw_consumers_records(snapshot,&count);
    const char header[]="branespace.package_owner_inspect.v1\n";
    memcpy(request,header,sizeof(header)-1);used=sizeof(header)-1;
    for (size_t i=0;i<count;++i) if (!strcmp(records[i].sid,sid)) {
        char raw[BW_CONSUMER_RECORD_LIMIT]; int size=bw_consumer_encode(&records[i],raw);
        if (size<=0 || used+(size_t)size>=1024UL*512+8192) goto done;
        memcpy(request+used,raw,(size_t)size);used+=(size_t)size;++own;
    }
    if (own!=1 || !digest(request+sizeof(header)-1,used-(sizeof(header)-1),expected)) goto done;
    if (!wcscmp(argv[5],L"malformed")) request[0]='x';
    if (!wcscmp(argv[5],L"oversized-output")) {
        size_t record=used-(sizeof(header)-1);
        for (unsigned i=1;i<1024;++i) { memcpy(request+used,request+sizeof(header)-1,record);used+=record; }
    }
    channel=bw_owner_listen(sid,id);
    if (!channel) goto done;
    puts("ready");fflush(stdout);
    if (schedule) {
        launch=bw_owner_launch_prepare(argv[2],argv[3],argv[4]);
        if (!launch || !bw_owner_launch_start(launch, GetTickCount64() + 10000)) { code=5;goto done; }
    }
    char response[128];size_t length=0;
    if (!bw_owner_accept(channel,10000) || !bw_owner_send(channel,request,used,10000) ||
        !bw_owner_receive(channel,response,sizeof(response),&length,120000)) goto done;
    int success=!wcscmp(argv[5],L"valid");
    if ((success && (length!=67 || memcmp(response,expected,67))) ||
        (!success && (length!=3 || memcmp(response,"-1\n",3))) || !bw_consumers_current(snapshot)) goto done;
    puts(success?"verified-public-request-only":"closed-failure-no-private-output");code=0;
done:
    bw_owner_close(channel);
    if (launch) {
        int clean=bw_owner_launch_finish(launch,5000);
        printf("temporary-task-cleanup=%d\n",clean);
        bw_owner_launch_release(launch);
        if (!clean) code=6;
    }
    bw_consumers_release(snapshot);
    if (request) HeapFree(GetProcessHeap(),0,request);
    return code;
}
