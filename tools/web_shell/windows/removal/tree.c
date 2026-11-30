#define _WIN32_WINNT 0x0A00
#include "tree.h"
#include <strsafe.h>
#include <wchar.h>

struct walk {
    wchar_t path[PATH_CAPACITY], scratch[PATH_CAPACITY];
    const struct bw_principals *principals;
    const BY_HANDLE_FILE_INFORMATION *root;
    int remove;
};

static int same(const BY_HANDLE_FILE_INFORMATION *a, const BY_HANDLE_FILE_INFORMATION *b) {
    return a->dwVolumeSerialNumber == b->dwVolumeSerialNumber &&
        a->nFileIndexHigh == b->nFileIndexHigh && a->nFileIndexLow == b->nFileIndexLow;
}

static HANDLE metadata(struct walk *w, int directory, DWORD extra) {
    if (FAILED(StringCchPrintfW(w->scratch, PATH_CAPACITY, L"\\\\?\\%s", w->path))) return INVALID_HANDLE_VALUE;
    HANDLE file = CreateFileW(w->scratch, READ_CONTROL | FILE_READ_ATTRIBUTES | extra,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, NULL);
    if (file != INVALID_HANDLE_VALUE && (!bw_facts(file, directory) ||
        bw_access_profile(file, w->principals, 2, directory) != 2 ||
        !bw_canonical(file, w->scratch) || wcscmp(w->scratch, w->path))) {
        CloseHandle(file); file = INVALID_HANDLE_VALUE;
    }
    return file;
}

static int discard(struct walk *w, int directory, const BY_HANDLE_FILE_INFORMATION *before) {
    HANDLE file = metadata(w, directory, DELETE | FILE_WRITE_ATTRIBUTES);
    if (file == INVALID_HANDLE_VALUE) return 0;
    BY_HANDLE_FILE_INFORMATION after;
    FILE_BASIC_INFO basic = {0};
    FILE_DISPOSITION_INFO disposition = {TRUE};
    int ok = GetFileInformationByHandle(file, &after) && same(before, &after) &&
        GetFileInformationByHandleEx(file, FileBasicInfo, &basic, sizeof(basic));
    if (ok && basic.FileAttributes & FILE_ATTRIBUTE_READONLY) {
        basic.FileAttributes &= ~(DWORD)FILE_ATTRIBUTE_READONLY;
        if (!basic.FileAttributes) basic.FileAttributes = FILE_ATTRIBUTE_NORMAL;
        ok = SetFileInformationByHandle(file, FileBasicInfo, &basic, sizeof(basic)) != 0;
    }
    if (ok) ok = SetFileInformationByHandle(file, FileDispositionInfo, &disposition, sizeof(disposition)) != 0;
    if (!CloseHandle(file)) ok = 0;
    if (ok) ok = GetFileAttributesW(w->path) == INVALID_FILE_ATTRIBUTES && GetLastError() == ERROR_FILE_NOT_FOUND;
    return ok;
}

static int visit(struct walk *w, int directory, unsigned depth) {
    if (depth >= MAX_COMPONENTS) return 0;
    HANDLE object = metadata(w, directory, 0), search = INVALID_HANDLE_VALUE;
    if (object == INVALID_HANDLE_VALUE) return 0;
    BY_HANDLE_FILE_INFORMATION before;
    int ok = 0;
    size_t parent_size = wcslen(w->path);
    if (!GetFileInformationByHandle(object, &before) ||
        before.dwVolumeSerialNumber != w->root->dwVolumeSerialNumber ||
        (!depth && !same(&before, w->root))) goto done;
    if (directory) {
        WIN32_FIND_DATAW found;
        if (FAILED(StringCchPrintfW(w->scratch, PATH_CAPACITY, L"\\\\?\\%s\\*", w->path))) goto done;
        search = FindFirstFileW(w->scratch, &found);
        if (search == INVALID_HANDLE_VALUE) {
            if (GetLastError() != ERROR_FILE_NOT_FOUND) goto done;
        } else {
            for (;;) {
                if (wcscmp(found.cFileName, L".") && wcscmp(found.cFileName, L"..")) {
                    if (found.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DEVICE) ||
                        FAILED(StringCchCatW(w->path, PATH_CAPACITY, L"\\")) ||
                        FAILED(StringCchCatW(w->path, PATH_CAPACITY, found.cFileName)) ||
                        !bw_normal_path(w->path, w->scratch) ||
                        !visit(w, !!(found.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY), depth+1)) goto done;
                    w->path[parent_size] = L'\0';
                }
                if (!FindNextFileW(search, &found)) {
                    if (GetLastError() != ERROR_NO_MORE_FILES) goto done;
                    break;
                }
            }
            if (!FindClose(search)) { search = INVALID_HANDLE_VALUE; goto done; }
            search = INVALID_HANDLE_VALUE;
        }
    }
    if (!CloseHandle(object)) { object = INVALID_HANDLE_VALUE; goto done; }
    object = INVALID_HANDLE_VALUE;
    ok = !w->remove || discard(w, directory, &before);
done:
    w->path[parent_size] = L'\0';
    if (search != INVALID_HANDLE_VALUE) FindClose(search);
    if (object != INVALID_HANDLE_VALUE) CloseHandle(object);
    return ok;
}

int bw_removal_tree(const wchar_t *application, const BY_HANDLE_FILE_INFORMATION *root,
    const struct bw_principals *principals, int remove_files) {
    struct walk *w = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*w));
    int result = 0;
    if (!w || !application || !root || !principals || (remove_files != 0 && remove_files != 1)) goto done;
    if (!bw_normal_path(application, w->path) || wcscmp(application, w->path)) goto done;
    w->principals = principals; w->root = root; w->remove = remove_files;
    result = visit(w, 1, 0);
done:
    if (w) HeapFree(GetProcessHeap(), 0, w);
    return result;
}
