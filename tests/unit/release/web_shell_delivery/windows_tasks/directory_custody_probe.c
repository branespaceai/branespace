/* Native directory share/rename regression in a fresh disposable fixture. */
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <stdio.h>
#include <wchar.h>
#include <strsafe.h>
#include "application_files.h"

static int check(int ok, const char *step) {
    if (!ok) fprintf(stderr, "directory-custody step=%s native=%lu\n", step, GetLastError());
    return ok;
}

static HANDLE move_access(const wchar_t *path) {
    return CreateFileW(path, DELETE | READ_CONTROL | FILE_READ_ATTRIBUTES,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, NULL);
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
    if (!check(CreateDirectoryW(argv[1], NULL), "fresh-root") ||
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
    result = 0;
done:
    if (observed != INVALID_HANDLE_VALUE) CloseHandle(observed);
    if (file != INVALID_HANDLE_VALUE) CloseHandle(file);
    if (directory != INVALID_HANDLE_VALUE) CloseHandle(directory);
    if (parent != INVALID_HANDLE_VALUE) CloseHandle(parent);
    return result;
}
