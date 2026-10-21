/* Native payload authentication plus data-only materialization; no app starts. */
#define _WIN32_WINNT 0x0A00
#include "extract.h"
#include "candidate.h"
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

int wmain(int argc, wchar_t **argv) {
    char version[24], architecture[16], compatibility[65], archive[65], pin[65];
    ULONGLONG length = 0;
    int candidate=argc==10 && (!wcscmp(argv[9],L"candidate") || !wcscmp(argv[9],L"candidate-hold"));
    if ((argc != 9 && argc != 10) || (argc == 10 && !candidate && wcscmp(argv[9],L"1")) || !text(argv[2],version,sizeof(version)) || !text(argv[3],architecture,sizeof(architecture)) ||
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
    if (candidate) {
        /* Admission must retain the originally captured policy, not these
         * caller buffers after verification. */
        memset(pin,'0',64);memset(compatibility,'0',64);
        result=candidate_probe(payload,argv[8],!wcscmp(argv[9],L"candidate-hold"));
    } else result=bw_extract_payload(payload,argv[8],argc==10 ? 1 : 30000);
    if (!bw_payload_current(payload)) result=77;
    if (!candidate && result==BW_EXTRACT_RETAINED) {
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
