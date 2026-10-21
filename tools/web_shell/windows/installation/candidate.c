/* Authenticated native candidate custody, before any ordinary-user handoff. */
#define _WIN32_WINNT 0x0A00
#include "candidate.h"
#include "extract.h"
#include "application_files.h"
#include <strsafe.h>
#include <string.h>
#ifndef BRANESPACE_WINDOWS_INSTALLER
#error Candidate admission belongs only to the native installation owner.
#endif

static const wchar_t *const directories[] = {L"bin", L"runtime", L"release"};
static const wchar_t *const inputs[] = {L"bin\\Branespace.exe", L"bin\\BranespaceService.exe",
    L"runtime\\python.exe", L"release\\shell-compatibility.json"};
struct bw_verified_candidate {
    BwVerifiedPayload *payload; /* Borrowed; caller retains its original custody. */
    struct bw_principals principals;
    struct bw_namespace space;
    HANDLE directories[3], files[4];
    BY_HANDLE_FILE_INFORMATION facts[4];
};
#ifdef BRANESPACE_CANDIDATE_TRACE
#include <stdio.h>
#define REQUIRE(value) do { if (!(value)) { fprintf(stderr, "candidate-line=%d error=%lu\n", __LINE__, (unsigned long)GetLastError()); goto done; } } while (0)
#else
#define REQUIRE(value) do { if (!(value)) goto done; } while (0)
#endif

/* Reading PE headers is inert. Native chain verification separately admits
 * Branespace's publisher; the authenticated archive covers third-party Python. */
static int x64_image(HANDLE file) {
    IMAGE_DOS_HEADER dos;
    IMAGE_NT_HEADERS64 pe;
    LARGE_INTEGER at = {0}, size;
    DWORD received = 0;
    if (!GetFileSizeEx(file, &size) || !SetFilePointerEx(file, at, NULL, FILE_BEGIN) ||
        !ReadFile(file, &dos, sizeof(dos), &received, NULL) || received != sizeof(dos) ||
        dos.e_magic != IMAGE_DOS_SIGNATURE || dos.e_lfanew < (LONG)sizeof(dos) ||
        (LONGLONG)dos.e_lfanew > size.QuadPart - (LONGLONG)sizeof(pe)) return 0;
    at.QuadPart = dos.e_lfanew;
    return SetFilePointerEx(file, at, NULL, FILE_BEGIN) &&
        ReadFile(file, &pe, sizeof(pe), &received, NULL) && received == sizeof(pe) &&
        pe.Signature == IMAGE_NT_SIGNATURE && pe.FileHeader.Machine == IMAGE_FILE_MACHINE_AMD64 &&
        (pe.FileHeader.Characteristics & IMAGE_FILE_EXECUTABLE_IMAGE) &&
        !(pe.FileHeader.Characteristics & IMAGE_FILE_DLL) &&
        pe.FileHeader.SizeOfOptionalHeader == sizeof(IMAGE_OPTIONAL_HEADER64) &&
        pe.OptionalHeader.Magic == IMAGE_NT_OPTIONAL_HDR64_MAGIC;
}

static int same(const BY_HANDLE_FILE_INFORMATION *a, const BY_HANDLE_FILE_INFORMATION *b) {
    return a->dwVolumeSerialNumber == b->dwVolumeSerialNumber &&
        a->nFileIndexHigh == b->nFileIndexHigh && a->nFileIndexLow == b->nFileIndexLow &&
        a->nFileSizeHigh == b->nFileSizeHigh && a->nFileSizeLow == b->nFileSizeLow &&
        !CompareFileTime(&a->ftLastWriteTime, &b->ftLastWriteTime);
}

int bw_candidate_current(BwVerifiedCandidate *candidate) {
    wchar_t path[PATH_CAPACITY], actual[PATH_CAPACITY];
    if (!candidate || !bw_payload_current(candidate->payload) ||
        !bw_facts(candidate->space.app, 1) ||
        bw_access_profile(candidate->space.app, &candidate->principals, 2, 1) != 2 ||
        !bw_canonical(candidate->space.app, actual) || wcscmp(actual, candidate->space.application)) return 0;
    for (size_t i = 0; i < candidate->space.count; ++i)
        if (!bw_facts(candidate->space.ancestors[i], 1) ||
            bw_access_profile(candidate->space.ancestors[i], &candidate->principals, 3, 1) != 3) return 0;
    for (unsigned i = 0; i < 3; ++i) {
        if (!bw_facts(candidate->directories[i], 1) ||
            bw_access_profile(candidate->directories[i], &candidate->principals, 2, 1) != 2 ||
            FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\%s", candidate->space.application, directories[i])) ||
            !bw_canonical(candidate->directories[i], actual) || wcscmp(path, actual)) return 0;
    }
    for (unsigned i = 0; i < 4; ++i) {
        BY_HANDLE_FILE_INFORMATION observed;
        if (!bw_facts(candidate->files[i], 0) ||
            bw_access_profile(candidate->files[i], &candidate->principals, 2, 0) != 2 ||
            !GetFileInformationByHandle(candidate->files[i], &observed) || !same(&observed, &candidate->facts[i]) ||
            FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\%s", candidate->space.application, inputs[i])) ||
            !bw_canonical(candidate->files[i], actual) || wcscmp(path, actual)) return 0;
    }
    return 1;
}

BwVerifiedCandidate *bw_candidate_prepare(BwVerifiedPayload *payload, const wchar_t *destination, DWORD timeout_ms) {
    BwVerifiedCandidate *candidate = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*candidate));
    wchar_t path[PATH_CAPACITY];
    int ok = 0;
    if (!candidate) return NULL;
    candidate->payload = payload; candidate->space.app = INVALID_HANDLE_VALUE;
    for (unsigned i = 0; i < 3; ++i) candidate->directories[i] = INVALID_HANDLE_VALUE;
    for (unsigned i = 0; i < 4; ++i) candidate->files[i] = INVALID_HANDLE_VALUE;
    REQUIRE(bw_payload_current(payload) &&
        bw_extract_payload(payload, destination, timeout_ms) == BW_EXTRACT_OK &&
        bw_principals(&candidate->principals) &&
        bw_namespace_open(destination, &candidate->principals, &candidate->space, 0));
    for (unsigned i = 0; i < 3; ++i) {
        REQUIRE(SUCCEEDED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\%s", candidate->space.application, directories[i])) &&
            (candidate->directories[i] = bw_open_path(path, 1)) != INVALID_HANDLE_VALUE &&
            bw_access_profile(candidate->directories[i], &candidate->principals, 2, 1) == 2);
    }
    for (unsigned i = 0; i < 4; ++i) {
        REQUIRE(SUCCEEDED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\%s", candidate->space.application, inputs[i])) &&
            (candidate->files[i] = bw_open_path(path, 0)) != INVALID_HANDLE_VALUE &&
            bw_access_profile(candidate->files[i], &candidate->principals, 2, 0) == 2 &&
            GetFileInformationByHandle(candidate->files[i], &candidate->facts[i]));
        if (i < 3) REQUIRE(x64_image(candidate->files[i]));
        if (i < 2) REQUIRE(bw_payload_entry(payload, candidate->files[i], path));
    }
    REQUIRE(bw_payload_compatibility(payload, candidate->files[3]) && bw_candidate_current(candidate));
    ok = 1;
done:
    if (ok) return candidate;
    bw_candidate_release(candidate);
    return NULL;
}

const wchar_t *bw_candidate_application(BwVerifiedCandidate *candidate) {
    return bw_candidate_current(candidate) ? candidate->space.application : NULL;
}

void bw_candidate_release(BwVerifiedCandidate *candidate) {
    if (!candidate) return;
    for (unsigned i = 0; i < 4; ++i)
        if (candidate->files[i] != INVALID_HANDLE_VALUE) CloseHandle(candidate->files[i]);
    for (unsigned i = 0; i < 3; ++i)
        if (candidate->directories[i] != INVALID_HANDLE_VALUE) CloseHandle(candidate->directories[i]);
    bw_namespace_close(&candidate->space); bw_free_principals(&candidate->principals);
    HeapFree(GetProcessHeap(), 0, candidate);
}

int bw_candidate_selection_digests(BwVerifiedCandidate *c, char archive[65], char compatibility[65]) {
    return bw_candidate_current(c) && bw_payload_selection_digests(c->payload, archive, compatibility);
}
