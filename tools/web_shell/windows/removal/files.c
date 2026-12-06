#define _WIN32_WINNT 0x0A00
#include "files.h"
#include "recovery.h"
#include "start_menu.h"
#include "tree.h"
#include <stdio.h>
#include <strsafe.h>
#include <string.h>

static int empty_current(BwConsumerSnapshot *inventory) {
    size_t count = 1;
    return bw_consumers_records(inventory, &count) && !count && bw_consumers_current(inventory);
}
static int same_root(const BY_HANDLE_FILE_INFORMATION *a, const BY_HANDLE_FILE_INFORMATION *b) {
    return a->dwVolumeSerialNumber == b->dwVolumeSerialNumber &&
        a->nFileIndexHigh == b->nFileIndexHigh && a->nFileIndexLow == b->nFileIndexLow &&
        !CompareFileTime(&a->ftCreationTime, &b->ftCreationTime);
}

static int empty_bound(BwConsumerSnapshot *inventory, const struct bw_removal_record *record) {
    struct bw_consumer_identity identity;
    return record && bw_consumers_empty_identity(inventory, &identity) &&
        same_root(&identity.directory, &record->inventory.directory) &&
        same_root(&identity.lock, &record->inventory.lock);
}

static int remove_files(BranespaceWindowsUpdateGuard *guard, BwConsumerSnapshot **inventory,
    const struct bw_removal_record *record) {
    struct branespace_windows_removal_facts *current = HeapAlloc(GetProcessHeap(), 0, sizeof(*current));
    struct bw_principals principals = {0};
    int result = 75, stage = 1;
    if (!current || !record || !inventory ||
        !branespace_windows_removal_facts(guard, current) ||
        wcscmp(current->application, record->facts.application) ||
        current->intent_size != record->facts.intent_size ||
        memcmp(current->intent, record->facts.intent, current->intent_size) ||
        !bw_principals(&principals)) goto done;
    DWORD attributes = GetFileAttributesW(current->application);
    int present = attributes != INVALID_FILE_ATTRIBUTES;
    if (!present && GetLastError() != ERROR_FILE_NOT_FOUND) goto done;
    stage = 2;
    if (present && (!empty_bound(*inventory, record) || !same_root(&current->root, &record->facts.root) ||
        !bw_removal_tree(current->application, &record->facts.root, &principals, 0))) goto done;
    stage = 3;
    if ((*inventory && !empty_bound(*inventory, record)) ||
        branespace_windows_removal_images(guard) != BRANESPACE_GUARD_OK) goto done;
    stage = 4;
    if (present && !bw_removal_tree(current->application, &record->facts.root, &principals, 1)) goto done;
    stage = 5;
    if (*inventory && !empty_bound(*inventory, record)) goto done;
    bw_consumers_release(*inventory); *inventory = NULL;
    if (bw_consumers_remove_empty(guard, &record->inventory) != BW_CONSUMERS_OK ||
        !bw_consumers_absent(record->facts.application)) goto done;
    stage = 6;
    if (!bw_start_menu_remove(record->facts.application)) goto done;
    if (branespace_windows_removal_complete(guard) != BRANESPACE_GUARD_OK ||
        !bw_consumers_absent(record->facts.application)) goto done;
    result = 0;
done:
    if (result) fprintf(stderr, "Windows application removal retained its recovery record: stage=%d error=%lu.\n",
        stage, GetLastError());
    bw_free_principals(&principals);
    if (current) HeapFree(GetProcessHeap(), 0, current);
    return result;
}

int bw_removal_files_begin(BwRemovalGroup *group) {
    BranespaceWindowsUpdateGuard *guard = NULL;
    BwConsumerSnapshot *inventory = NULL;
    BwRemovalRecovery *recovery = NULL;
    struct branespace_windows_removal_facts *facts = HeapAlloc(GetProcessHeap(), 0, sizeof(*facts));
    int result = 75;
    struct bw_consumer_identity identity;
    if (!facts || !bw_removal_group_take_files(group, &guard, &inventory) ||
        !empty_current(inventory) || !branespace_windows_removal_facts(guard, facts) ||
        !bw_consumers_empty_identity(inventory, &identity) ||
        !(recovery = bw_removal_retain(facts, &identity))) goto done;
    result = remove_files(guard, &inventory, bw_removal_record(recovery));
done:
    bw_removal_recovery_close(recovery);
    if (guard) branespace_windows_update_guard_close(guard);
    bw_consumers_release(inventory);
    if (facts) HeapFree(GetProcessHeap(), 0, facts);
    return result;
}

/* A terminal receipt is observation, never permission to remove a replacement.
 * Require the exact absent application and absent inventory even on repeat. */
static int completed(const struct bw_removal_record *record) {
    struct bw_principals principals = {0};
    wchar_t *path = HeapAlloc(GetProcessHeap(), 0, PATH_CAPACITY*sizeof(wchar_t));
    HANDLE receipt = INVALID_HANDLE_VALUE;
    char id[37], bytes[192]; DWORD received = 0;
    BY_HANDLE_FILE_INFORMATION info;
    int ok = 0;
    if (!path || !bw_removal_operation(&record->facts, id) || !bw_consumers_absent(record->facts.application) ||
        GetFileAttributesW(record->facts.application) != INVALID_FILE_ATTRIBUTES || GetLastError() != ERROR_FILE_NOT_FOUND ||
        !bw_principals(&principals) ||
        FAILED(StringCchPrintfW(path, PATH_CAPACITY, L"%s.branespace-removed.%hs", record->facts.application, id)) ||
        (receipt = bw_open_path(path, 0)) == INVALID_HANDLE_VALUE ||
        bw_access_profile(receipt, &principals, 2, 0) != 2 ||
        !GetFileInformationByHandle(receipt, &info) || info.nFileSizeHigh ||
        info.nFileSizeLow != record->facts.intent_size ||
        !ReadFile(receipt, bytes, record->facts.intent_size, &received, NULL) ||
        received != record->facts.intent_size || memcmp(bytes, record->facts.intent, received)) goto done;
    ok = bw_consumers_absent(record->facts.application);
done:
    if (receipt != INVALID_HANDLE_VALUE) CloseHandle(receipt);
    bw_free_principals(&principals);
    if (path) HeapFree(GetProcessHeap(), 0, path);
    return ok;
}

int bw_removal_files_finish(void) {
    BwRemovalRecovery *recovery = bw_removal_load();
    BranespaceWindowsUpdateGuard *guard = NULL;
    BwConsumerSnapshot *inventory = NULL;
    struct bw_principals principals = {0};
    struct bw_namespace *space = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*space));
    int result = 75;
    const struct bw_removal_record *record = bw_removal_record(recovery);
    if (!record || !space || !bw_principals(&principals) ||
        !bw_namespace_open(record->facts.application, &principals, space, 1)) goto done;
    if (space->app != INVALID_HANDLE_VALUE) {
        HANDLE app = space->app; space->app = INVALID_HANDLE_VALUE;
        if (!CloseHandle(app)) goto done;
    }
    DWORD attributes = GetFileAttributesW(space->marker);
    int pending = attributes != INVALID_FILE_ATTRIBUTES;
    if (!pending && GetLastError() != ERROR_FILE_NOT_FOUND) goto done;
    if (!pending) {
        if (completed(record)) result = 0;
        goto done;
    }
    attributes = GetFileAttributesW(record->facts.application);
    if (attributes == INVALID_FILE_ATTRIBUTES) {
        if (GetLastError() != ERROR_FILE_NOT_FOUND) goto done;
    } else if (bw_consumers_freeze(record->facts.application, 1, &inventory) != BW_CONSUMERS_OK ||
        !empty_bound(inventory, record)) goto done;
    if (branespace_windows_update_guard(record->facts.application, record->facts.intent, record->facts.intent_size,
        BRANESPACE_GUARD_RESUME, &guard) != BRANESPACE_GUARD_OK) goto done;
    result = remove_files(guard, &inventory, record);
done:
    if (guard) branespace_windows_update_guard_close(guard);
    bw_consumers_release(inventory);
    if (space) { bw_namespace_close(space); HeapFree(GetProcessHeap(), 0, space); }
    bw_free_principals(&principals);
    bw_removal_recovery_close(recovery);
    return result;
}
