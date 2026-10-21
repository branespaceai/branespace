/* Disposable elevated peer and hostile child for real owner-entry inspection. */
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <bcrypt.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "owner_channel.h"
#include "consumer_registry.h"
#include "owner_launch.h"
#include "owner_inspection.h"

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
    if (!launch || !bw_owner_launch_start(launch)) goto done;
    puts("started");fflush(stdout);
    if (!wcscmp(scenario,L"repeat")) {
        if (bw_owner_launch_start(launch)) goto done;
    } else if (!wcscmp(scenario,L"collision")) {
        collision=bw_owner_launch_prepare(app,sid,id);
        if (!collision || bw_owner_launch_start(collision) || bw_owner_launch_finish(collision,1000)) goto done;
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
    if (!bw_owner_launch_start(launch)) goto done;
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

int wmain(int argc,wchar_t **argv) {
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
        if (!launch || !bw_owner_launch_start(launch)) { code=5;goto done; }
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
