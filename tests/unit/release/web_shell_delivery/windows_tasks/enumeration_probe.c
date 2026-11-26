/* Deterministic regression for Task Scheduler's disappearing running instance.
 * Only COM observations are substituted; no task or account is created. */
#include "owner_launch.c"
#include <stdio.h>
#include <stdlib.h>

static HRESULT service_result, item_result, path_result;
static LONG fixture_count;
static const wchar_t *fixture_path;
static unsigned collection_releases, task_releases;
static int first_path_exited;
static IRunningTask fixture_task;
static IRunningTaskCollection fixture_collection;

static ULONG STDMETHODCALLTYPE release_collection(IRunningTaskCollection *self) {
    (void)self; ++collection_releases; return 1;
}
static ULONG STDMETHODCALLTYPE release_task(IRunningTask *self) {
    (void)self; ++task_releases; return 1;
}
static HRESULT STDMETHODCALLTYPE get_count(IRunningTaskCollection *self, LONG *count) {
    (void)self; *count = fixture_count; return S_OK;
}
static HRESULT STDMETHODCALLTYPE get_item(IRunningTaskCollection *self, VARIANT index, IRunningTask **task) {
    (void)self;
    if (V_VT(&index) != VT_I4 || V_I4(&index) < 1 || V_I4(&index) > fixture_count) return E_INVALIDARG;
    *task = SUCCEEDED(item_result) ? &fixture_task : NULL;
    return item_result;
}
static HRESULT STDMETHODCALLTYPE get_path(IRunningTask *self, BSTR *path) {
    (void)self;
    if (first_path_exited && !collection_releases) {
        *path = NULL; return SCHED_E_TASK_NOT_RUNNING;
    }
    *path = SUCCEEDED(path_result) && fixture_path ? SysAllocString(fixture_path) : NULL;
    return path_result;
}
static HRESULT STDMETHODCALLTYPE get_tasks(ITaskService *self, LONG flags, IRunningTaskCollection **tasks) {
    (void)self;
    if (flags != TASK_ENUM_HIDDEN) return E_INVALIDARG;
    *tasks = SUCCEEDED(service_result) ? &fixture_collection : NULL;
    return service_result;
}
static IRunningTaskCollectionVtbl collection_methods = {
    .Release = release_collection, .get_Count = get_count, .get_Item = get_item
};
static IRunningTaskVtbl task_methods = {.Release = release_task, .get_Path = get_path};
static ITaskServiceVtbl service_methods = {.GetRunningTasks = get_tasks};

static void check_snapshot(const char *name, int want, unsigned collections, unsigned tasks,
                           int wait_for_snapshot, ULONGLONG until) {
    ITaskService service = {&service_methods};
    BwOwnerLaunch launch = {0};
    launch.service = &service;
    launch.path = SysAllocString(L"\\exact-fixture");
    collection_releases = task_releases = 0;
    int actual = wait_for_snapshot ? observed_instances(&launch, until) : instances(&launch);
    SysFreeString(launch.path);
    if (actual != want || collection_releases != collections || task_releases != tasks) {
        fprintf(stderr, "%s: observation=%d, collection releases=%u, task releases=%u\n",
            name, actual, collection_releases, task_releases);
        exit(1);
    }
    printf("PASS %s\n", name);
}
static void check(const char *name, int want, unsigned collections, unsigned tasks) {
    check_snapshot(name, want, collections, tasks, 0, 0);
}
int main(void) {
    wchar_t first[160], second[160], same[160];
    const wchar_t *id = L"b9e6149a-8324-4fab-aa59-037e3fe1a955";
    if (!task_path(UPDATE, L"S-1-5-21-101-202-303-1001", id, first) ||
        !task_path(UPDATE, L"S-1-5-21-101-202-303-1002", id, second) ||
        !task_path(UPDATE, L"S-1-5-21-101-202-303-1001", id, same) ||
        !wcscmp(first, second) || wcscmp(first, same) ||
        wcscmp(first, L"\\ai.branespace.package-update.b9e6149a-8324-4fab-aa59-037e3fe1a955.c2c60aa10a5524a4f7e3a866af343b11d9f53951336871fe6c4c48b506ea6100") ||
        !task_path(INSPECTION, L"S-1-5-21-101-202-303-1001", id, same) ||
        wcscmp(same, L"\\ai.branespace.package-inspect.b9e6149a-8324-4fab-aa59-037e3fe1a955")) {
        fputs("account-scoped-update-task-name-failed\n", stderr); return 1;
    }
    puts("account-scoped-update-task-names");

    fixture_collection.lpVtbl = &collection_methods;
    fixture_task.lpVtbl = &task_methods;
    service_result = item_result = path_result = S_OK;
    fixture_path = L"\\exact-fixture";
    fixture_count = 0;
    check("empty-snapshot", 0, 1, 0);
    fixture_count = 1;
    check("exact-hidden-instance", 1, 1, 1);
    fixture_path = L"\\other-fixture";
    check("unrelated-instance", 0, 1, 1);
    path_result = SCHED_E_TASK_NOT_RUNNING;
    check("exited-during-enumeration-is-unsettled", INSTANCES_CHANGED, 1, 1);
    /* A subsequent independent snapshot can establish absence. The stale one
     * must never itself authorize cleanup or launch. */
    fixture_count = 0;
    check("fresh-snapshot-after-exit", 0, 1, 0);
    fixture_count = 1; path_result = E_ACCESSDENIED;
    check("unreadable-path-is-failure", -1, 1, 1);
    path_result = S_OK; fixture_path = NULL;
    check("absent-path-is-failure", -1, 1, 1);
    item_result = E_INVALIDARG;
    check("unreadable-item-is-failure", -1, 1, 0);
    item_result = S_OK; service_result = E_ACCESSDENIED;
    check("unavailable-service-is-failure", -1, 0, 0);
    /* The launch boundary can re-observe a vanished instance but must never
     * turn that first snapshot into permission to dispatch. */
    service_result = path_result = S_OK;
    first_path_exited = 1;
    fixture_path = L"\\other-fixture";
    check_snapshot("launch-after-fresh-empty-match", 0, 2, 2, 1, GetTickCount64() + 10000);
    fixture_path = L"\\exact-fixture";
    check_snapshot("launch-detects-fresh-occupied-match", 1, 2, 2, 1, GetTickCount64() + 10000);
    path_result = E_ACCESSDENIED;
    check_snapshot("launch-refuses-unavailable-readback", -1, 2, 2, 1, GetTickCount64() + 10000);
    check_snapshot("expired-launch-makes-no-observation", INSTANCES_CHANGED, 0, 0, 1, GetTickCount64());
    return 0;
}
