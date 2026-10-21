/* Native directory share/rename regression in a fresh disposable fixture. */
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <stdio.h>
#include <wchar.h>
#include <strsafe.h>
#include "application_files.h"
#include "application_guard.h"
#include <sddl.h>
#include <string.h>

static int check(int ok, const char *step) {
    if (!ok) fprintf(stderr, "directory-custody step=%s native=%lu\n", step, GetLastError());
    return ok;
}

static HANDLE move_access(const wchar_t *path) {
    return CreateFileW(path, DELETE | READ_CONTROL | FILE_READ_ATTRIBUTES,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, NULL);
}


/* These guard tests deliberately use inert bytes. Authenticated real-entry
 * publication is exercised separately by the ordinary-owner integration. */
static const char reservation[] = "branespace.windows_package_reservation.v1\nb9e6149a-8324-4fab-aa59-037e3fe1a955\n0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef\n";
static const wchar_t identity[] = L"b9e6149a-8324-4fab-aa59-037e3fe1a955";

static int sealed_directory(const wchar_t *path) {
    PSECURITY_DESCRIPTOR descriptor = NULL;
    if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(
        L"O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)(A;;FRFX;;;BU)", SDDL_REVISION_1, &descriptor, NULL)) return 0;
    SECURITY_ATTRIBUTES attributes = {sizeof(attributes), descriptor, FALSE};
    int ok = CreateDirectoryW(path, &attributes) != 0;
    LocalFree(descriptor); return ok;
}

static int fixture_file(const wchar_t *path, const char *body) {
    PSECURITY_DESCRIPTOR descriptor = NULL;
    if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(
        L"O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)(A;;FR;;;BU)", SDDL_REVISION_1, &descriptor, NULL)) return 0;
    SECURITY_ATTRIBUTES attributes = {sizeof(attributes), descriptor, FALSE};
    HANDLE file = CreateFileW(path, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ,
        &attributes, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
    DWORD written = 0, length = (DWORD)strlen(body);
    int ok = file != INVALID_HANDLE_VALUE && WriteFile(file, body, length, &written, NULL) && written == length;
    if (file != INVALID_HANDLE_VALUE) CloseHandle(file);
    LocalFree(descriptor); return ok;
}

static int tree(const wchar_t *root, const char *body) {
    wchar_t path[PATH_CAPACITY];
    if (!sealed_directory(root) || FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\bin", root)) ||
        !sealed_directory(path)) return 0;
    const wchar_t *files[] = {L"body.txt", L"bin\\Branespace.exe", L"bin\\BranespaceService.exe"};
    for (unsigned i = 0; i < 3; ++i)
        if (FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\%s", root, files[i])) || !fixture_file(path, body)) return 0;
    return 1;
}

static int read_matches(const wchar_t *path, const char *expected, int suffix) {
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
        NULL, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    char raw[4096]; DWORD received = 0;
    size_t length = strlen(expected);
    int ok = file != INVALID_HANDLE_VALUE && ReadFile(file, raw, sizeof(raw), &received, NULL) &&
        received >= length && (suffix || received == length) && !memcmp(raw+(suffix ? received-length : 0), expected, length);
    if (file != INVALID_HANDLE_VALUE) CloseHandle(file);
    return ok;
}

static int marker_matches(const wchar_t *application) {
    wchar_t marker[PATH_CAPACITY]; const wchar_t *name = wcsrchr(application, L'\\');
    return name && SUCCEEDED(StringCchCopyNW(marker, PATH_CAPACITY, application, (size_t)(name-application))) &&
        SUCCEEDED(StringCchCatW(marker, PATH_CAPACITY, L"\\.")) &&
        SUCCEEDED(StringCchCatW(marker, PATH_CAPACITY, name+1)) &&
        SUCCEEDED(StringCchCatW(marker, PATH_CAPACITY, L".branespace-update-pending")) &&
        read_matches(marker, reservation, 0);
}

static int publication_case(const wchar_t *parent, const wchar_t *name, int fault) {
    wchar_t app[PATH_CAPACITY], stage[PATH_CAPACITY], previous[PATH_CAPACITY], exchange[PATH_CAPACITY], path[PATH_CAPACITY];
    BranespaceWindowsUpdateGuard *old = NULL, *next = NULL;
    HANDLE root = INVALID_HANDLE_VALUE, child = INVALID_HANDLE_VALUE;
    int ok = 0;
    if (FAILED(StringCchPrintfW(app, PATH_CAPACITY, L"%s\\%s", parent, name)) ||
        FAILED(StringCchPrintfW(previous, PATH_CAPACITY, L"%s.branespace-previous.%s", app, identity)) ||
        FAILED(StringCchPrintfW(exchange, PATH_CAPACITY, L"%s.branespace-exchange.%s", app, identity)) || !tree(app, "old")) goto done;
    if (!check(branespace_windows_update_stage(app, reservation, sizeof(reservation)-1, &next) == 0, "stage-reserve") ||
        FAILED(StringCchCopyW(stage, PATH_CAPACITY, branespace_windows_update_stage_path(next))) ||
        !tree(stage, "new")) goto done;
    root = bw_open_path(stage, 1);
    if (!check(branespace_windows_update_stage_materialized(next, &root) == 0 && root == INVALID_HANDLE_VALUE, "stage-admit") ||
        !check(branespace_windows_update_guard(app, reservation, sizeof(reservation)-1, BRANESPACE_GUARD_RESERVE, &old) == 0, "old-reserve") ||
        !check(branespace_windows_update_guard_publish(old, next) == BRANESPACE_GUARD_INVALID, "publish-before-claim-refused") ||
        !check(branespace_windows_update_guard_claim(old) == 0, "old-claim")) goto done;
    if (fault == 1 && !sealed_directory(previous)) goto done;
    if (fault == 2) {
        if (FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\body.txt", app))) goto done;
        child = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
        if (child == INVALID_HANDLE_VALUE) goto done;
    }
    int published = branespace_windows_update_guard_publish(old, next);
    if (!check(published == (fault ? BRANESPACE_GUARD_REVIEW : BRANESPACE_GUARD_OK), "publication-result") ||
        !check(branespace_windows_update_guard_publish(old, next) == BRANESPACE_GUARD_INVALID, "publication-retry-refused")) goto done;
    if (child != INVALID_HANDLE_VALUE) { CloseHandle(child); child = INVALID_HANDLE_VALUE; }
    branespace_windows_update_guard_close(old); old = NULL;
    branespace_windows_update_guard_close(next); next = NULL;
    if (!check(marker_matches(app) && marker_matches(stage), "installed-and-staged-holds-retained")) goto done;
    if (FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\body.txt", app)) ||
        !check(read_matches(path, fault ? "old" : "new", 0), "installed-body")) goto done;
    if (fault != 1) {
        if (!check(marker_matches(previous), "retained-startup-hold")) goto done;
        if (FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\.%s.branespace-update-pending.files", parent, name)) ||
            !check(read_matches(path, fault == 2 ? "retain-old-tree\n" : "files-published\n", 1), "journal-last-attempt")) goto done;
    }
    const wchar_t *entries[] = {L"Branespace.exe", L"BranespaceService.exe"};
    for (unsigned i = 0; i < 2; ++i) {
        if (fault == 2) {
            if (FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\old-%s", exchange, entries[i])) ||
                !check(read_matches(path, "old", 0), "interrupted-old-entry-retained") ||
                FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\new-%s", exchange, entries[i])) ||
                !check(read_matches(path, "new", 0), "interrupted-new-entry-retained")) goto done;
        } else {
            if (FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\bin\\%s", fault ? app : previous, entries[i])) ||
                !check(read_matches(path, "old", 0), "old-entry-retained") ||
                FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s\\bin\\%s", fault ? stage : app, entries[i])) ||
                !check(read_matches(path, "new", 0), "new-entry-retained")) goto done;
        }
    }
    printf("publication-guard fault=%d exact-files-and-holds-retained\n", fault); ok = 1;
done:
    if (child != INVALID_HANDLE_VALUE) CloseHandle(child);
    if (root != INVALID_HANDLE_VALUE) CloseHandle(root);
    if (old) branespace_windows_update_guard_close(old);
    if (next) branespace_windows_update_guard_close(next);
    return ok;
}

int wmain(int argc, wchar_t **argv) {
    if (argc != 2) return 2;
    wchar_t leaf[PATH_CAPACITY], moved[PATH_CAPACITY], content[PATH_CAPACITY];
    if (FAILED(StringCchPrintfW(leaf, PATH_CAPACITY, L"%s\\original", argv[1])) ||
        FAILED(StringCchPrintfW(moved, PATH_CAPACITY, L"%s\\retained", argv[1])) ||
        FAILED(StringCchPrintfW(content, PATH_CAPACITY, L"%s\\file", leaf))) return 2;
    HANDLE parent = INVALID_HANDLE_VALUE, directory = INVALID_HANDLE_VALUE;
    HANDLE observed = INVALID_HANDLE_VALUE, file = INVALID_HANDLE_VALUE;
    int result = 1;
    if (!check(sealed_directory(argv[1]), "fresh-root") ||
        !check(CreateDirectoryW(leaf, NULL), "fresh-child")) goto done;
    parent = bw_open_path(argv[1], 1);
    if (!check(parent != INVALID_HANDLE_VALUE, "parent-hold")) goto done;
    /* Negative control: the old metadata-only mask permits DELETE admission
     * despite excluding SHARE_DELETE. Keep this separate from the real helper. */
    directory = CreateFileW(leaf, READ_CONTROL | FILE_READ_ATTRIBUTES,
        FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, NULL);
    if (!check(directory != INVALID_HANDLE_VALUE, "metadata-open")) goto done;
    observed = move_access(leaf);
    if (!check(observed != INVALID_HANDLE_VALUE, "metadata-does-not-gate-delete")) goto done;
    CloseHandle(observed); observed = INVALID_HANDLE_VALUE;
    CloseHandle(directory); directory = bw_open_path(leaf, 1);
    if (!check(directory != INVALID_HANDLE_VALUE, "product-open")) goto done;
    observed = move_access(leaf);
    DWORD error = GetLastError();
    if (!check(observed == INVALID_HANDLE_VALUE && error == ERROR_SHARING_VIOLATION,
        "product-gates-delete")) goto done;
    if (!check(!MoveFileW(leaf, moved), "held-child-cannot-move") ||
        !check(GetFileAttributesW(leaf) != INVALID_FILE_ATTRIBUTES &&
            GetFileAttributesW(moved) == INVALID_FILE_ATTRIBUTES, "failed-move-preserves-path")) goto done;
    CloseHandle(directory); directory = INVALID_HANDLE_VALUE;
    /* The future publication path must move gated entry files separately:
     * FILE_SHARE_DELETE on an open child does not allow its parent's rename. */
    file = CreateFileW(content, GENERIC_READ | GENERIC_WRITE | DELETE,
        FILE_SHARE_READ | FILE_SHARE_DELETE, NULL, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
    if (!check(file != INVALID_HANDLE_VALUE, "open-child-image-gate")) goto done;
    if (!check(!MoveFileW(leaf, moved), "open-child-prevents-parent-move")) goto done;
    CloseHandle(file); file = INVALID_HANDLE_VALUE;
    observed = move_access(leaf);
    if (!check(observed != INVALID_HANDLE_VALUE, "released-allows-delete")) goto done;
    CloseHandle(observed); observed = INVALID_HANDLE_VALUE;
    if (!check(MoveFileW(leaf, moved), "released-child-moves-under-held-parent")) goto done;
    puts("directory-custody metadata-does-not-gate-delete product-hold-blocks-move release-allows-move");
    puts("directory-custody shared-delete-child-still-blocks-parent-move");
    if (!publication_case(argv[1], L"publication", 0) ||
        !publication_case(argv[1], L"collision", 1) ||
        !publication_case(argv[1], L"interrupted", 2)) goto done;
    result = 0;
done:
    if (observed != INVALID_HANDLE_VALUE) CloseHandle(observed);
    if (file != INVALID_HANDLE_VALUE) CloseHandle(file);
    if (directory != INVALID_HANDLE_VALUE) CloseHandle(directory);
    if (parent != INVALID_HANDLE_VALUE) CloseHandle(parent);
    return result;
}
