/* Native payload authentication plus data-only materialization; no app starts. */
#define _WIN32_WINNT 0x0A00
#include "extract.h"
#include "application_files.h"
#include <stdio.h>
#include <string.h>
static int text(const wchar_t *source, char *target, int capacity) {
    return WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, source, -1, target, capacity, NULL, NULL) > 0;
}
int wmain(int argc, wchar_t **argv) {
    char version[24], architecture[16], compatibility[65], archive[65], pin[65];
    ULONGLONG length = 0;
    if (argc != 9 || !text(argv[2],version,sizeof(version)) || !text(argv[3],architecture,sizeof(architecture)) ||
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
    int result=bw_extract_payload(payload,argv[8],30000);
    if (!bw_payload_current(payload)) result=77;
    bw_payload_release(payload);
    printf("extraction-result=%d\n",result);
    return result;
}
