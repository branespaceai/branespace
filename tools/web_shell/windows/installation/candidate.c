/* Authenticated native candidate custody, before any ordinary-user handoff. */
#define _WIN32_WINNT 0x0A00
#include "candidate.h"
#include "consumer_registry.h"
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

#include "../removal/start_menu.h"

/* First installation needs no ordinary-account participant. Materialize inert
 * files under a durable startup hold, with the empty shared inventory frozen.
 * Candidate entrypoints are authenticated but never executed by this operation. */
int bw_initial_install(BwVerifiedPayload *payload, const wchar_t *application,
    const char *request_id, DWORD timeout_ms) {
    char archive[65], compatibility[65], intent[192]; size_t id_length = 0;
    if (!request_id || FAILED(StringCchLengthA(request_id, 37, &id_length)) || id_length != 36 ||
        !timeout_ms || !bw_payload_selection_digests(payload, archive, compatibility)) return BRANESPACE_GUARD_INVALID;
    for (unsigned i = 0; i < 36; ++i) {
        char c = request_id[i];
        if (i == 8 || i == 13 || i == 18 || i == 23) { if (c != '-') return BRANESPACE_GUARD_INVALID; }
        else if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return BRANESPACE_GUARD_INVALID;
    }
    if (FAILED(StringCchPrintfA(intent, sizeof(intent), "branespace.windows_initial_install.v1\n%s\n%s\n",
        request_id, archive))) return BRANESPACE_GUARD_INVALID;
    if (!bw_start_menu_preflight(application)) return BRANESPACE_GUARD_REVIEW;
    BranespaceWindowsUpdateGuard *guard = NULL;
    BwConsumerSnapshot *inventory = NULL;
    BwVerifiedCandidate *candidate = NULL;
    HANDLE directory = INVALID_HANDLE_VALUE;
    int result = branespace_windows_update_guard(application, intent, (DWORD)strlen(intent), BRANESPACE_GUARD_INITIAL, &guard);
    if (result != BRANESPACE_GUARD_OK) return result;
    result = BRANESPACE_GUARD_REVIEW;
    REQUIRE(bw_consumers_initialize_guarded(guard, &inventory) == BW_CONSUMERS_OK);
    const wchar_t *path = branespace_windows_update_stage_path(guard);
    REQUIRE(path && (candidate = bw_candidate_prepare(payload, path, timeout_ms)) != NULL &&
        bw_candidate_current(candidate) && bw_consumers_current(inventory));
    directory = candidate->space.app; candidate->space.app = INVALID_HANDLE_VALUE;
    bw_candidate_release(candidate); candidate = NULL;
    REQUIRE(branespace_windows_update_stage_materialized(guard, &directory) == BRANESPACE_GUARD_OK &&
        bw_payload_current(payload) && bw_consumers_current(inventory) &&
        branespace_windows_initial_complete(guard) == BRANESPACE_GUARD_OK);
    result = BRANESPACE_GUARD_OK;
done:
    if (directory != INVALID_HANDLE_VALUE && !CloseHandle(directory)) result = BRANESPACE_GUARD_REVIEW;
    bw_candidate_release(candidate);
    /* The inventory remains frozen until the entry-image gates close. Successful
     * receipt publication is not successful installation if custody cannot close. */
    if (branespace_windows_update_guard_close(guard) != BRANESPACE_GUARD_OK) result = BRANESPACE_GUARD_REVIEW;
    if (result == BRANESPACE_GUARD_OK && bw_consumers_thaw(inventory) != BW_CONSUMERS_OK) result = BRANESPACE_GUARD_REVIEW;
    bw_consumers_release(inventory);
    if (result == BRANESPACE_GUARD_OK && !bw_start_menu_publish(application)) result = BRANESPACE_GUARD_REVIEW;
    return result;
}

enum publication_phase { PREPARED, CHECKPOINTING, CHECKPOINTED, PLACING, PLACED, COMPLETING, COMPLETED, RELEASING_IMAGES, RUNTIME_ALLOWED };
struct bw_candidate_publication {
    BwVerifiedCandidate *worker;
    BranespaceWindowsUpdateGuard *stage;
    BYTE intent[192];
    DWORD length, thread;
    enum publication_phase phase;
};

void bw_publication_release(BwCandidatePublication *p) {
    if (!p || p->thread != GetCurrentThreadId()) return;
    if (p->stage) branespace_windows_update_guard_close(p->stage);
    HeapFree(GetProcessHeap(), 0, p);
}

BwCandidatePublication *bw_publication_prepare(BwVerifiedCandidate *worker,
    const wchar_t *installed, const void *intent, DWORD length, DWORD timeout_ms) {
    if (!bw_candidate_current(worker) || !intent || !length || length > 192 || !timeout_ms) return NULL;
    BwCandidatePublication *p = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*p));
    BwVerifiedCandidate *inert = NULL;
    HANDLE directory = INVALID_HANDLE_VALUE;
    int admitted = 0;
    if (!p) return NULL;
    p->worker = worker; p->thread = GetCurrentThreadId(); p->length = length;
    memcpy(p->intent, intent, length);
    REQUIRE(branespace_windows_update_stage(installed, intent, length, &p->stage) == BRANESPACE_GUARD_OK);
    const wchar_t *path = branespace_windows_update_stage_path(p->stage);
    REQUIRE(path && bw_disjoint_applications(path, worker->space.application));
    inert = bw_candidate_prepare(worker->payload, path, timeout_ms);
    REQUIRE(inert && bw_candidate_current(worker) && bw_candidate_current(inert));
    /* Keep the exact root pinned as candidate readers close; acquire entry-image
     * write gates before releasing the root. No staged candidate code executes. */
    directory = inert->space.app; inert->space.app = INVALID_HANDLE_VALUE;
    bw_candidate_release(inert); inert = NULL;
    REQUIRE(branespace_windows_update_stage_materialized(p->stage, &directory) == BRANESPACE_GUARD_OK &&
        bw_candidate_current(worker));
    admitted = 1;
done:
    if (directory != INVALID_HANDLE_VALUE) CloseHandle(directory);
    bw_candidate_release(inert);
    if (admitted) return p;
    bw_publication_release(p);
    return NULL;
}

BwCandidatePublication *bw_publication_recover(BwVerifiedCandidate *worker,
    const wchar_t *application, const void *intent, DWORD length,
    BranespaceWindowsUpdateGuard **installed) {
    if (!installed || *installed || !bw_candidate_current(worker) ||
        !intent || !length || length > 192) return NULL;
    BwCandidatePublication *p = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*p));
    if (!p) return NULL;
    p->worker = worker; p->thread = GetCurrentThreadId(); p->length = length;
    memcpy(p->intent, intent, length);
    if (branespace_windows_update_recover_files(application, intent, length, installed, &p->stage)
        == BRANESPACE_GUARD_OK && bw_candidate_current(worker)) {
        p->phase = PLACED;
        return p;
    }
    if (*installed) branespace_windows_update_guard_close(*installed);
    *installed = NULL;
    bw_publication_release(p);
    return NULL;
}

int bw_publication_checkpoint(BwCandidatePublication *p, BwVerifiedCandidate *worker,
    BranespaceWindowsUpdateGuard *installed) {
    if (!p || p->thread != GetCurrentThreadId() || p->phase != PREPARED || p->worker != worker ||
        !bw_candidate_current(worker)) return 0;
    p->phase = CHECKPOINTING;
    if (branespace_windows_update_guard_checkpoint(installed, p->stage) != BRANESPACE_GUARD_OK ||
        !bw_candidate_current(worker)) return 0;
    p->phase = CHECKPOINTED;
    return 1;
}

int bw_publication_place(BwCandidatePublication *p, BwVerifiedCandidate *worker,
    BranespaceWindowsUpdateGuard *installed, const void *intent, DWORD length) {
    if (!p || p->thread != GetCurrentThreadId() || p->phase != CHECKPOINTED || p->worker != worker ||
        !intent || length != p->length || memcmp(intent, p->intent, length) ||
        !bw_candidate_current(worker)) return 0;
    p->phase = PLACING;
    if (branespace_windows_update_guard_publish(installed, p->stage) != BRANESPACE_GUARD_OK ||
        !bw_candidate_current(worker)) return 0;
    p->phase = PLACED;
    return 1;
}

int bw_publication_complete(BwCandidatePublication *p, BwVerifiedCandidate *worker,
    BranespaceWindowsUpdateGuard *installed) {
    if (!p || p->thread != GetCurrentThreadId() || p->phase != PLACED || p->worker != worker ||
        !bw_candidate_current(worker)) return 0;
    p->phase = COMPLETING;
    if (branespace_windows_update_guard_complete(installed, p->stage) != BRANESPACE_GUARD_OK ||
        !bw_candidate_current(worker)) return 0;
    p->phase = COMPLETED;
    return 1;
}

int bw_publication_allow_runtime(BwCandidatePublication *p, BwVerifiedCandidate *worker,
    BranespaceWindowsUpdateGuard **installed) {
    if (!p || p->thread != GetCurrentThreadId() || p->phase != COMPLETED || p->worker != worker ||
        !installed || !*installed || !p->stage || !bw_candidate_current(worker)) return 0;
    p->phase = RELEASING_IMAGES;
    /* Verified file completion is durable. Private selected journals and their
     * ordinary owners still exclude instance starts until continuation succeeds.
     * Consume each native handle once, including an uncertain close result. */
    BranespaceWindowsUpdateGuard *old = *installed, *stage = p->stage;
    *installed = NULL; p->stage = NULL;
    int old_result = branespace_windows_update_guard_close(old);
    int stage_result = branespace_windows_update_guard_close(stage);
    if (old_result != BRANESPACE_GUARD_OK || stage_result != BRANESPACE_GUARD_OK ||
        !bw_candidate_current(worker)) return 0;
    p->phase = RUNTIME_ALLOWED;
    return 1;
}
