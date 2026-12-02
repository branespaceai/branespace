/* Native payload authentication plus data-only materialization; no app starts. */
#define _WIN32_WINNT 0x0A00
#include "extract.h"
#include "candidate.h"
#include "consumer_registry.h"
#include "owner_preparation.h"
#include <strsafe.h>
#include "application_files.h"
#include <stdio.h>
#include <string.h>
static int text(const wchar_t *source, char *target, int capacity) {
    return WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, source, -1, target, capacity, NULL, NULL) > 0;
}
static int candidate_probe(BwVerifiedPayload *payload, const wchar_t *destination, int hold) {
    BwVerifiedCandidate *candidate=bw_candidate_prepare(payload,destination,30000);
    if (!candidate) return 75;
    const wchar_t *path=bw_candidate_application(candidate);
    int result=path && !wcscmp(path,destination) && bw_candidate_current(candidate) ? 0 : 79;
    if (!result && hold) {
        puts("candidate-ready");fflush(stdout);
        char command[32];
        if (!fgets(command,sizeof(command),stdin) || strcmp(command,"release\n") ||
            !bw_candidate_current(candidate)) result=79;
    }
    bw_candidate_release(candidate);
    return result;
}

/* Actual first-install operation plus explicit data-only interruption probes.
 * The fixed ID is scoped by each freshly created disposable destination. */
static const char initial_id[] = "de584783-0a80-4ac6-862f-dd6c9bd5825b";
static int initial_probe(BwVerifiedPayload *payload, const wchar_t *destination, const wchar_t *mode) {
    if (!wcscmp(mode, L"initial-inventory")) return bw_consumer_initialize(destination) == BW_CONSUMERS_OK ? 0 : 79;
    if (!wcscmp(mode, L"initial") || !wcscmp(mode, L"initial-bad-id")) {
        int result = bw_initial_install(payload, destination,
            !wcscmp(mode, L"initial") ? initial_id : "invalid-id", BW_EXTRACT_MAX_MS);
        if (result != BRANESPACE_GUARD_OK) return result;
        BwConsumerSnapshot *inventory = NULL; size_t count = 1;
        int valid = bw_consumers_freeze(destination, 0, &inventory) == BW_CONSUMERS_OK &&
            bw_consumers_records(inventory, &count) && !count && bw_consumers_current(inventory);
        bw_consumers_release(inventory);
        return valid ? 0 : 79;
    }
    int before_files = !wcscmp(mode, L"initial-interrupt");
    char archive[65], compatibility[65], intent[192];
    if (!bw_payload_selection_digests(payload, archive, compatibility) ||
        FAILED(StringCchPrintfA(intent, sizeof(intent), "%s\n%s\n%s\n", before_files ?
            "branespace.windows_initial_install.v1" : "branespace.windows_package_reservation.v1", initial_id, archive))) return 79;
    BranespaceWindowsUpdateGuard *guard = NULL;
    BwConsumerSnapshot *inventory = NULL;
    BwVerifiedCandidate *candidate = NULL;
    HANDLE directory = INVALID_HANDLE_VALUE;
    int ok = branespace_windows_update_guard(destination, intent, (DWORD)strlen(intent),
        BRANESPACE_GUARD_INITIAL, &guard) == BRANESPACE_GUARD_OK;
    if (before_files) {
        ok = ok && bw_consumers_initialize_guarded(guard, &inventory) == BW_CONSUMERS_OK &&
            branespace_windows_initial_complete(guard) == BRANESPACE_GUARD_INVALID;
    } else {
        candidate = ok ? bw_candidate_prepare(payload, destination, 30000) : NULL;
        if (candidate) directory = bw_open_path(destination, 1);
        bw_candidate_release(candidate); candidate = NULL;
        ok = ok && directory != INVALID_HANDLE_VALUE &&
            branespace_windows_update_stage_materialized(guard, &directory) == BRANESPACE_GUARD_OK &&
            branespace_windows_initial_complete(guard) == BRANESPACE_GUARD_INVALID;
    }
    if (directory != INVALID_HANDLE_VALUE) CloseHandle(directory);
    if (guard && branespace_windows_update_guard_close(guard) != BRANESPACE_GUARD_OK) ok = 0;
    bw_consumers_release(inventory);
    return ok ? 0 : 79;
}

/* Real native publication with no consumers, deliberately leaving its original
 * reservation/journal for the generated bootstrap's explicit repair action. */
static int interrupt_update(BwVerifiedPayload *payload, const wchar_t *application, int released) {
    BwConsumerSnapshot *inventory = NULL;
    BwVerifiedCandidate *candidate = NULL;
    BwOwnerGroup *group = NULL;
    wchar_t worker[PATH_CAPACITY];
    size_t count = 1;
    const char *id = released ? "7c900c15-1556-4378-a164-a71e133d4fcf" : initial_id;
    int ok = 0;
    if (bw_consumers_freeze(application, 0, &inventory) != BW_CONSUMERS_OK ||
        !bw_consumers_records(inventory, &count) || count) goto done;
    if (released) {
        if (FAILED(StringCchPrintfW(worker, PATH_CAPACITY, L"%s.branespace-worker.%hs", application, id))) goto done;
    } else if (FAILED(StringCchPrintfW(worker, PATH_CAPACITY, L"%s.fixture-interrupted-worker", application))) goto done;
    candidate = bw_candidate_prepare(payload, worker, released ? BW_EXTRACT_MAX_MS : 30000U);
    if (!candidate) goto done;
    if (released) { puts("fixture-candidate-verified"); fflush(stdout); }
    ULONGLONG staging_started = GetTickCount64();
    group = bw_owner_group_open(inventory, candidate, id);
    if (!group || !bw_owner_group_prepare(group)) goto done;
    if (released) {
        ULONGLONG elapsed = GetTickCount64() - staging_started;
        printf("fixture-update-prepared: staging and preparation took %llu ms\n", (unsigned long long)elapsed);
        fflush(stdout);
        if (elapsed < 125000) goto done;
    }
    if (!bw_owner_group_stop(group)) goto done;
    if (released) { puts("fixture-update-reserved"); fflush(stdout); }
    ok = bw_owner_group_publish(group);
done:
    /* Do not admit/complete/cancel: retain the actual native pending operation. */
    bw_owner_group_release(group);
    bw_candidate_release(candidate);
    bw_consumers_release(inventory);
    return ok ? 0 : 79;
}

int wmain(int argc, wchar_t **argv) {
    char version[24], architecture[16], compatibility[65], archive[65], pin[65];
    ULONGLONG length = 0;
    int released_update=argc==10 && !wcscmp(argv[9],L"release-interrupt");
    int interrupted_update=released_update || (argc==10 && !wcscmp(argv[9],L"update-interrupt"));
    int candidate=argc==10 && (!wcscmp(argv[9],L"candidate") || !wcscmp(argv[9],L"candidate-hold"));
    int initial=argc==10 && (!wcscmp(argv[9],L"initial") || !wcscmp(argv[9],L"initial-bad-id") ||
        !wcscmp(argv[9],L"initial-inventory") || !wcscmp(argv[9],L"initial-interrupt") ||
        !wcscmp(argv[9],L"initial-stage"));
    if ((argc != 9 && argc != 10) || (argc == 10 && !candidate && !initial && !interrupted_update && wcscmp(argv[9],L"1")) || !text(argv[2],version,sizeof(version)) || !text(argv[3],architecture,sizeof(architecture)) ||
        !text(argv[4],compatibility,sizeof(compatibility)) || !text(argv[5],archive,sizeof(archive)) ||
        !text(argv[7],pin,sizeof(pin)) || !argv[6][0] || argv[6][0] == L'0') return 2;
    for (const wchar_t *p=argv[6]; *p; ++p) {
        if (*p<L'0' || *p>L'9' || length>(0x7fffffffffffffffULL-(unsigned)(*p-L'0'))/10) return 2;
        length=length*10+(unsigned)(*p-L'0');
    }
    const char *pins[] = {pin};
    struct bw_payload_selection selection = {version,architecture,compatibility,archive,length,pins,1};
    BwVerifiedPayload *payload=bw_payload_verify(argv[1],&selection);
    if (!payload) return 76;
    puts("authenticated-payload"); fflush(stdout);
    int result;
    if (interrupted_update) result=interrupt_update(payload,argv[8],released_update);
    else if (initial) result=initial_probe(payload,argv[8],argv[9]);
    else if (candidate) {
        /* Admission must retain the originally captured policy, not these
         * caller buffers after verification. */
        memset(pin,'0',64);memset(compatibility,'0',64);
        result=candidate_probe(payload,argv[8],!wcscmp(argv[9],L"candidate-hold"));
    } else result=bw_extract_payload(payload,argv[8],argc==10 ? 1 : 30000);
    if (!bw_payload_current(payload)) result=77;
    if (!candidate && !initial && !interrupted_update && result==BW_EXTRACT_RETAINED) {
        struct bw_principals principals={0};
        HANDLE root=bw_open_path(argv[8],1);
        if (!bw_principals(&principals) || root==INVALID_HANDLE_VALUE ||
            bw_access_profile(root,&principals,4,1)!=4 ||
            bw_access_profile(root,&principals,0,1)!=0) result=78;
        if (root!=INVALID_HANDLE_VALUE) CloseHandle(root);
        bw_free_principals(&principals);
    }
    bw_payload_release(payload);
    printf("extraction-result=%d\n",result);
    return result;
}
