/* Local Task Scheduler adapter for fixed ordinary-owner handoffs.
 * Read-only inspection may be stopped; an update participant must settle itself.
 * This cannot launch an arbitrary command or a privileged application action. */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define COBJMACROS
#define _WIN32_WINNT 0x0A00
#include "owner_launch.h"
#include "application_files.h"
#include <taskschd.h>
#include <bcrypt.h>
#include <sddl.h>
#include <strsafe.h>

#ifndef BRANESPACE_WINDOWS_INSTALLER
#error This adapter belongs only to the native installation owner.
#endif

#define TASK_XML_LIMIT 65536U
#define INSTANCES_CHANGED (-2)
enum purpose { INSPECTION, PREFLIGHT, UPDATE, REMOVAL, RECOVERY };
static int mutating(enum purpose purpose) { return purpose == UPDATE || purpose == REMOVAL || purpose == RECOVERY; }
static const wchar_t task_security[] = L"O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)";

struct bw_owner_launch {
    DWORD thread;
    enum purpose purpose;
    int com_ready, attempted, registered, removed;
    struct bw_principals principals;
    struct bw_namespace space;
    HANDLE bin, image;
    ITaskService *service;
    ITaskFolder *folder;
    ITaskDefinition *definition;
    BSTR path, owner, expected_xml;
};

#define RELEASE(value) do { if (value) { (value)->lpVtbl->Release(value); (value) = NULL; } } while (0)
#define REQUIRE(expression) do { if (!(expression)) goto done; } while (0)
#ifdef BRANESPACE_OWNER_LAUNCH_TRACE
#include <stdio.h>
#define CALL_OK(expression) do { HRESULT result = (expression); if (FAILED(result)) { fprintf(stderr, "owner-launch-line=%d hresult=%lx\n", __LINE__, (unsigned long)result); goto done; } } while (0)
#else
#define CALL_OK(expression) REQUIRE(SUCCEEDED(expression))
#endif

static int uuid(const wchar_t *id) {
    if (!id || wcslen(id) != 36) return 0;
    for (size_t i = 0; i < 36; ++i) {
        wchar_t c = id[i];
        if (i == 8 || i == 13 || i == 18 || i == 23) { if (c != L'-') return 0; }
        else if (!((c >= L'0' && c <= L'9') || (c >= L'a' && c <= L'f'))) return 0;
    }
    return 1;
}

static int canonical_owner(const wchar_t *value) {
    PSID sid = NULL;
    LPWSTR text = NULL;
    int valid = value && wcslen(value) < 184 && ConvertStringSidToSidW(value, &sid) &&
        IsValidSid(sid) && ConvertSidToStringSidW(sid, &text) && !wcscmp(value, text);
    if (text) LocalFree(text);
    if (sid) LocalFree(sid);
    return valid;
}

/* One update keeps multiple account participants alive simultaneously. The
 * canonical SID scopes the task name; the unchanged principal/channel checks
 * still establish identity. Names contain no private instance coordinates. */
static int task_path(enum purpose purpose, const wchar_t *owner, const wchar_t *id,
                     wchar_t path[160]) {
    if (!mutating(purpose))
        return SUCCEEDED(StringCchPrintfW(path, 160, L"\\ai.branespace.package-inspect.%s", id));
    char sid[184]; BYTE digest[32]; wchar_t suffix[65];
    BCRYPT_ALG_HANDLE algorithm = NULL; BCRYPT_HASH_HANDLE hash = NULL;
    int ok = 0;
    int size = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, owner, -1,
                                  sid, sizeof(sid), NULL, NULL);
    if (size <= 1 || BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, NULL, 0) < 0 ||
        BCryptCreateHash(algorithm, &hash, NULL, 0, NULL, 0, 0) < 0 ||
        BCryptHashData(hash, (PUCHAR)sid, (ULONG)(size - 1), 0) < 0 ||
        BCryptFinishHash(hash, digest, sizeof(digest), 0) < 0) goto done;
    const wchar_t digits[] = L"0123456789abcdef";
    for (unsigned i = 0; i < 32; ++i) {
        suffix[i*2] = digits[digest[i] >> 4]; suffix[i*2+1] = digits[digest[i] & 15];
    }
    suffix[64] = L'\0';
    ok = SUCCEEDED(StringCchPrintfW(path, 160, L"\\ai.branespace.package-%s.%s.%s", purpose == REMOVAL ? L"remove" : purpose == RECOVERY ? L"repair" : L"update", id, suffix));
done:
    if (hash) BCryptDestroyHash(hash);
    if (algorithm) BCryptCloseAlgorithmProvider(algorithm, 0);
    return ok;
}

static int authorized(BwOwnerLaunch *l) {
    HANDLE token = NULL;
    BOOL member = FALSE;
    if (!l || l->thread != GetCurrentThreadId()) return 0;
    if (OpenThreadToken(GetCurrentThread(), TOKEN_QUERY, TRUE, &token)) {
        CloseHandle(token); return 0;
    }
    return GetLastError() == ERROR_NO_TOKEN &&
        CheckTokenMembership(NULL, l->principals.administrators, &member) &&
        (member || EqualSid(l->principals.user, l->principals.system));
}

static int security_ok(IRegisteredTask *task, const struct bw_principals *p) {
    BSTR text = NULL;
    PSECURITY_DESCRIPTOR descriptor = NULL;
    PSID owner = NULL;
    PACL acl = NULL;
    BOOL present = FALSE, defaulted = FALSE;
    SECURITY_DESCRIPTOR_CONTROL control = 0;
    DWORD revision = 0;
    unsigned seen = 0;
    int ok = 0;
    CALL_OK(IRegisteredTask_GetSecurityDescriptor(task, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION, &text));
    REQUIRE(text && SysStringLen(text) < TASK_XML_LIMIT &&
        ConvertStringSecurityDescriptorToSecurityDescriptorW(text, 1, &descriptor, NULL) &&
        IsValidSecurityDescriptor(descriptor) &&
        GetSecurityDescriptorOwner(descriptor, &owner, &defaulted) && owner &&
        IsValidSid(owner) && EqualSid(owner, p->administrators) &&
        GetSecurityDescriptorDacl(descriptor, &present, &acl, &defaulted) && present &&
        acl && IsValidAcl(acl) && acl->AclRevision == ACL_REVISION && acl->AceCount == 2 &&
        GetSecurityDescriptorControl(descriptor, &control, &revision) &&
        (control & (SE_DACL_PRESENT | SE_DACL_PROTECTED)) == (SE_DACL_PRESENT | SE_DACL_PROTECTED));
    for (DWORD i = 0; i < acl->AceCount; ++i) {
        ACCESS_ALLOWED_ACE *ace = NULL;
        REQUIRE(GetAce(acl, i, (void **)&ace) && ace &&
            ace->Header.AceType == ACCESS_ALLOWED_ACE_TYPE && !ace->Header.AceFlags &&
            ace->Header.AceSize >= offsetof(ACCESS_ALLOWED_ACE, SidStart) + 8);
        PSID sid = &ace->SidStart;
        REQUIRE(IsValidSid(sid) && GetLengthSid(sid) + offsetof(ACCESS_ALLOWED_ACE, SidStart) == ace->Header.AceSize);
        unsigned bit = EqualSid(sid, p->administrators) ? 1U : EqualSid(sid, p->system) ? 2U : 0U;
        REQUIRE(bit && !(seen & bit) && ace->Mask == FILE_ALL_ACCESS);
        seen |= bit;
    }
    ok = seen == 3;
done:
    if (descriptor) LocalFree(descriptor);
    SysFreeString(text);
    return ok;
}

/* Use the service's task-definition serializer on both sides. Explicitly set
 * the identifiers, URI and security field registration would otherwise insert.
 * No XML fields, run level, triggers or executable arguments are ignored. */
static IRegisteredTask *current(BwOwnerLaunch *l) {
    IRegisteredTask *task = NULL;
    ITaskDefinition *definition = NULL;
    BSTR path = NULL, xml = NULL;
    int ok = 0;
    REQUIRE(authorized(l) && l->registered && !l->removed && l->expected_xml);
    CALL_OK(ITaskFolder_GetTask(l->folder, l->path, &task));
    REQUIRE(security_ok(task, &l->principals));
    CALL_OK(IRegisteredTask_get_Path(task, &path));
    REQUIRE(path && !wcscmp(path, l->path));
    CALL_OK(IRegisteredTask_get_Definition(task, &definition));
    CALL_OK(ITaskDefinition_get_XmlText(definition, &xml));
    REQUIRE(xml && SysStringLen(xml) <= TASK_XML_LIMIT &&
        SysStringLen(xml) == SysStringLen(l->expected_xml) && !wcscmp(xml, l->expected_xml));
    ok = 1;
done:
    SysFreeString(path); SysFreeString(xml); RELEASE(definition);
    if (!ok) RELEASE(task);
    return task;
}

static int definition_for(BwOwnerLaunch *l, const wchar_t *executable, const wchar_t *id) {
    IRegistrationInfo *info = NULL;
    IPrincipal *principal = NULL;
    ITaskSettings *settings = NULL;
    IIdleSettings *idle = NULL;
    IActionCollection *actions = NULL;
    IAction *action = NULL;
    IExecAction *exec = NULL;
    BSTR author = SysAllocString(L"Branespace installation owner");
    BSTR description = SysAllocString(l->purpose == REMOVAL ? L"Temporary Branespace removal participant" :
        l->purpose == RECOVERY ? L"Temporary Branespace recovery participant" :
        l->purpose == UPDATE ? L"Temporary Branespace update participant" :
        l->purpose == PREFLIGHT ? L"Temporary read-only Branespace candidate preflight" :
        L"Temporary read-only Branespace registration inspection");
    BSTR context = SysAllocString(l->purpose == REMOVAL ? L"RemovalOwner" : l->purpose == RECOVERY ? L"RecoveryOwner" : l->purpose == UPDATE ? L"UpdateOwner" : L"InspectionOwner");
    BSTR duration = SysAllocString(mutating(l->purpose) ? L"PT0S" : L"PT2M");
    BSTR image = SysAllocString(executable);
    BSTR directory = SysAllocString(l->space.application);
    BSTR security = SysAllocString(task_security), arguments = NULL;
    wchar_t command[128];
    int ok = 0;
    VARIANT sddl; VariantInit(&sddl); V_VT(&sddl) = VT_BSTR; V_BSTR(&sddl) = security;
    REQUIRE(author && description && context && duration && image && directory && security &&
        SUCCEEDED(StringCchPrintfW(command, 128, L"%s %s", l->purpose == REMOVAL ? L"--branespace-package-retire" :
            l->purpose == RECOVERY ? L"--branespace-package-repair" :
            l->purpose == UPDATE ? L"--branespace-package-update" :
            l->purpose == PREFLIGHT ? L"--branespace-package-preflight" : L"--branespace-package-inspect", id)) &&
        (arguments = SysAllocString(command)));
    CALL_OK(ITaskService_NewTask(l->service, 0, &l->definition));
    CALL_OK(ITaskDefinition_get_RegistrationInfo(l->definition, &info));
    CALL_OK(IRegistrationInfo_put_Author(info, author));
    CALL_OK(IRegistrationInfo_put_Description(info, description));
    CALL_OK(IRegistrationInfo_put_URI(info, l->path));
    CALL_OK(IRegistrationInfo_put_SecurityDescriptor(info, sddl));
    CALL_OK(ITaskDefinition_get_Principal(l->definition, &principal));
    CALL_OK(IPrincipal_put_Id(principal, context));
    CALL_OK(IPrincipal_put_UserId(principal, l->owner));
    CALL_OK(IPrincipal_put_LogonType(principal, TASK_LOGON_INTERACTIVE_TOKEN));
    CALL_OK(IPrincipal_put_RunLevel(principal, TASK_RUNLEVEL_LUA));
    CALL_OK(ITaskDefinition_get_Settings(l->definition, &settings));
    CALL_OK(ITaskSettings_put_Enabled(settings, VARIANT_TRUE));
    CALL_OK(ITaskSettings_put_Hidden(settings, VARIANT_TRUE));
    CALL_OK(ITaskSettings_put_AllowDemandStart(settings, VARIANT_TRUE));
    CALL_OK(ITaskSettings_put_AllowHardTerminate(settings, mutating(l->purpose) ? VARIANT_FALSE : VARIANT_TRUE));
    CALL_OK(ITaskSettings_put_DisallowStartIfOnBatteries(settings, VARIANT_FALSE));
    CALL_OK(ITaskSettings_put_StopIfGoingOnBatteries(settings, VARIANT_FALSE));
    CALL_OK(ITaskSettings_put_StartWhenAvailable(settings, VARIANT_FALSE));
    CALL_OK(ITaskSettings_put_RunOnlyIfIdle(settings, VARIANT_FALSE));
    CALL_OK(ITaskSettings_put_RunOnlyIfNetworkAvailable(settings, VARIANT_FALSE));
    CALL_OK(ITaskSettings_put_WakeToRun(settings, VARIANT_FALSE));
    CALL_OK(ITaskSettings_put_MultipleInstances(settings, TASK_INSTANCES_IGNORE_NEW));
    CALL_OK(ITaskSettings_put_RestartCount(settings, 0));
    CALL_OK(ITaskSettings_put_ExecutionTimeLimit(settings, duration));
    CALL_OK(ITaskSettings_get_IdleSettings(settings, &idle));
    CALL_OK(IIdleSettings_put_StopOnIdleEnd(idle, VARIANT_FALSE));
    /* No trigger is created, including registration or login triggers. */
    CALL_OK(ITaskDefinition_get_Actions(l->definition, &actions));
    CALL_OK(IActionCollection_put_Context(actions, context));
    CALL_OK(IActionCollection_Create(actions, TASK_ACTION_EXEC, &action));
    CALL_OK(IAction_QueryInterface(action, &IID_IExecAction, (void **)&exec));
    CALL_OK(IExecAction_put_Path(exec, image));
    CALL_OK(IExecAction_put_Arguments(exec, arguments));
    CALL_OK(IExecAction_put_WorkingDirectory(exec, directory));
    CALL_OK(ITaskDefinition_get_XmlText(l->definition, &l->expected_xml));
    REQUIRE(l->expected_xml && SysStringLen(l->expected_xml) <= TASK_XML_LIMIT);
    ok = 1;
done:
    RELEASE(exec); RELEASE(action); RELEASE(actions); RELEASE(idle);
    RELEASE(settings); RELEASE(principal); RELEASE(info);
    SysFreeString(author); SysFreeString(description); SysFreeString(context); SysFreeString(duration);
    SysFreeString(image); SysFreeString(directory); SysFreeString(security); SysFreeString(arguments);
    return ok;
}

static BwOwnerLaunch *prepare(const wchar_t *application, const wchar_t *owner_sid, const wchar_t *id, enum purpose purpose) {
    if (!uuid(id) || !canonical_owner(owner_sid)) return NULL;
    BwOwnerLaunch *l = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*l));
    if (!l) return NULL;
    l->thread = GetCurrentThreadId(); l->purpose = purpose; l->bin = l->image = INVALID_HANDLE_VALUE;
    wchar_t bin[PATH_CAPACITY], image[PATH_CAPACITY], path[160];
    BSTR root = NULL;
    VARIANT empty; VariantInit(&empty);
    int ok = 0;
    REQUIRE(bw_principals(&l->principals) && authorized(l) &&
        bw_namespace_open(application, &l->principals, &l->space, 0) &&
        SUCCEEDED(StringCchPrintfW(bin, PATH_CAPACITY, L"%s\\bin", l->space.application)) &&
        SUCCEEDED(StringCchPrintfW(image, PATH_CAPACITY, L"%s\\Branespace.exe", bin)) &&
        task_path(purpose, owner_sid, id, path));
    l->bin = bw_open_path(bin, 1); l->image = bw_open_path(image, 0);
    REQUIRE(l->bin != INVALID_HANDLE_VALUE && l->image != INVALID_HANDLE_VALUE &&
        bw_access_profile(l->bin, &l->principals, 2, 1) == 2 &&
        bw_access_profile(l->image, &l->principals, 2, 0) == 2);
    CALL_OK(CoInitializeEx(NULL, COINIT_MULTITHREADED)); l->com_ready = 1;
    CALL_OK(CoCreateInstance(&CLSID_TaskScheduler, NULL, CLSCTX_INPROC_SERVER, &IID_ITaskService, (void **)&l->service));
    CALL_OK(ITaskService_Connect(l->service, empty, empty, empty, empty));
    REQUIRE((root = SysAllocString(L"\\")) && (l->path = SysAllocString(path)) &&
        (l->owner = SysAllocString(owner_sid)));
    CALL_OK(ITaskService_GetFolder(l->service, root, &l->folder));
    REQUIRE(definition_for(l, image, id));
    ok = 1;
done:
    SysFreeString(root);
    if (!ok) { bw_owner_launch_release(l); return NULL; }
    return l;
}

BwOwnerLaunch *bw_owner_launch_prepare(const wchar_t *application, const wchar_t *owner_sid, const wchar_t *id) {
    return prepare(application, owner_sid, id, INSPECTION);
}
BwOwnerLaunch *bw_owner_launch_preflight(const wchar_t *application, const wchar_t *owner_sid, const wchar_t *id) {
    return prepare(application, owner_sid, id, PREFLIGHT);
}
BwOwnerLaunch *bw_owner_launch_update(const wchar_t *application, const wchar_t *owner_sid, const wchar_t *id) {
    return prepare(application, owner_sid, id, UPDATE);
}

BwOwnerLaunch *bw_owner_launch_recovery(const wchar_t *application, const wchar_t *owner_sid, const wchar_t *id) {
    return prepare(application, owner_sid, id, RECOVERY);
}

BwOwnerLaunch *bw_owner_launch_removal(const wchar_t *application, const wchar_t *owner_sid, const wchar_t *id) {
    return prepare(application, owner_sid, id, REMOVAL);
}

/* Hidden tasks are missing from GetInstances(0) on supported Windows hosts.
 * Enumerate including hidden tasks and count only the exact registered path. */
static int instances(BwOwnerLaunch *l) {
    IRunningTaskCollection *tasks = NULL;
    LONG count = 0;
    int found = 0, failure = -1;
    if (FAILED(ITaskService_GetRunningTasks(l->service, TASK_ENUM_HIDDEN, &tasks)) ||
        FAILED(IRunningTaskCollection_get_Count(tasks, &count)) || count < 0 || count > 65536) goto failed;
    for (LONG i = 1; i <= count; ++i) {
        IRunningTask *task = NULL; BSTR path = NULL;
        VARIANT index; VariantInit(&index); V_VT(&index) = VT_I4; V_I4(&index) = i;
        HRESULT item_result = IRunningTaskCollection_get_Item(tasks, index, &task);
        HRESULT path_result = SUCCEEDED(item_result) ? IRunningTask_get_Path(task, &path) : item_result;
        int ok = SUCCEEDED(item_result) && SUCCEEDED(path_result) && path;
        /* get_Path refreshes the running instance. It may have exited since
         * enumeration; this snapshot proves neither absence nor failure. */
        if (SUCCEEDED(item_result) && path_result == SCHED_E_TASK_NOT_RUNNING)
            failure = INSTANCES_CHANGED;
        if (ok && !wcscmp(path, l->path)) ++found;
        SysFreeString(path); RELEASE(task);
        if (!ok) goto failed;
    }
    RELEASE(tasks); return found;
failed:
    RELEASE(tasks); return failure;
}

static void wait_for_next_observation(ULONGLONG until) {
    ULONGLONG now = GetTickCount64();
    if (now < until) {
        ULONGLONG remaining = until - now;
        Sleep((DWORD)(remaining < 25 ? remaining : 25));
    }
}

/* Other tasks can finish during enumeration. Only a fresh complete snapshot
 * can establish an idle task, within the caller's original exchange deadline. */
static int observed_instances(BwOwnerLaunch *l, ULONGLONG until) {
    while (GetTickCount64() < until) {
        int count = instances(l);
        if (count != INSTANCES_CHANGED) return count;
        wait_for_next_observation(until);
    }
    return INSTANCES_CHANGED;
}

int bw_owner_launch_start(BwOwnerLaunch *l, ULONGLONG until) {
    IRegisteredTask *task = NULL, *checked = NULL;
    IRunningTask *running = NULL;
    TASK_STATE state = TASK_STATE_UNKNOWN;
    VARIANT owner = {0}, empty = {0}, security = {0};
    VariantInit(&owner); VariantInit(&empty); VariantInit(&security);
    int ok = 0;
    REQUIRE(authorized(l) && !l->attempted && GetTickCount64() < until);
    l->attempted = 1; /* Never retry registration or Run after an uncertain result. */
    V_VT(&owner) = VT_BSTR; V_BSTR(&owner) = l->owner;
    V_VT(&security) = VT_BSTR; V_BSTR(&security) = SysAllocString(task_security);
    REQUIRE(V_BSTR(&security));
    CALL_OK(ITaskFolder_RegisterTaskDefinition(l->folder, l->path, l->definition,
        TASK_CREATE | TASK_DONT_ADD_PRINCIPAL_ACE, owner, empty, TASK_LOGON_INTERACTIVE_TOKEN, security, &task));
    l->registered = 1;
    REQUIRE(observed_instances(l, until) == 0);
    REQUIRE((checked = current(l)));
    CALL_OK(IRegisteredTask_get_State(checked, &state));
    REQUIRE(state == TASK_STATE_READY && GetTickCount64() < until);
    CALL_OK(IRegisteredTask_Run(checked, empty, &running));
    ok = 1; /* No claim that a process has actually run or inspected anything. */
done:
    SysFreeString(V_BSTR(&security)); RELEASE(running); RELEASE(checked); RELEASE(task);
    return ok;
}

static int settle(BwOwnerLaunch *l, DWORD timeout_ms, int stop_read_only) {
    IRegisteredTask *task = NULL;
    TASK_STATE state = TASK_STATE_UNKNOWN;
    int ok = 0;
    REQUIRE(authorized(l) && timeout_ms && timeout_ms <= 30000);
    if (l->removed || !l->attempted) return 1;
    REQUIRE(l->registered && (task = current(l)));
    /* An update participant is never stopped here, including on timeout or a
     * lost response. Only its protocol can release private update custody. */
    if (stop_read_only) {
        REQUIRE(!mutating(l->purpose));
        CALL_OK(IRegisteredTask_Stop(task, 0));
    }
    RELEASE(task);
    ULONGLONG until = GetTickCount64() + timeout_ms;
    while (GetTickCount64() < until) {
        REQUIRE((task = current(l)));
        CALL_OK(IRegisteredTask_get_State(task, &state));
        int count = instances(l);
        REQUIRE(count >= 0 || count == INSTANCES_CHANGED);
        RELEASE(task);
        /* Re-observe a stale read within this same deadline. No registration,
         * launch, cancellation, Stop or deletion is retried here. */
        if (state == TASK_STATE_READY && count == 0) {
            CALL_OK(ITaskFolder_DeleteTask(l->folder, l->path, 0));
            HRESULT missing = ITaskFolder_GetTask(l->folder, l->path, &task);
            REQUIRE(missing == HRESULT_FROM_WIN32(ERROR_FILE_NOT_FOUND));
            l->removed = 1; ok = 1; break;
        }
        wait_for_next_observation(until);
    }
done:
    RELEASE(task);
    return ok;
}

int bw_owner_launch_finish(BwOwnerLaunch *l, DWORD timeout_ms) {
    if (!l || mutating(l->purpose)) return 0;
    return settle(l, timeout_ms, 1);
}

int bw_owner_launch_complete_update(BwOwnerLaunch *l, enum bw_owner_update_terminal terminal, DWORD timeout_ms) {
    /* The trusted coordinator supplies this only after the exact authenticated
     * owner-channel terminal reply. Scheduler state alone is not completion. */
    if (!l || (l->purpose != UPDATE && l->purpose != RECOVERY) || !l->attempted ||
        (l->purpose == RECOVERY && terminal != BW_OWNER_UPDATE_COMPLETED) ||
        (terminal != BW_OWNER_UPDATE_CANCELLED && terminal != BW_OWNER_UPDATE_COMPLETED)) return 0;
    return settle(l, timeout_ms, 0);
}

int bw_owner_launch_complete_removal(BwOwnerLaunch *l, enum bw_owner_update_terminal terminal, DWORD timeout_ms) {
    if (!l || l->purpose != REMOVAL || !l->attempted ||
        (terminal != BW_OWNER_UPDATE_CANCELLED && terminal != BW_OWNER_UPDATE_COMPLETED)) return 0;
    return settle(l, timeout_ms, 0);
}

void bw_owner_launch_release(BwOwnerLaunch *l) {
    if (!l || l->thread != GetCurrentThreadId()) return;
    /* Releasing COM/path handles never deletes or retries a task implicitly. */
    RELEASE(l->definition); RELEASE(l->folder); RELEASE(l->service);
    SysFreeString(l->path); SysFreeString(l->owner); SysFreeString(l->expected_xml);
    if (l->com_ready) CoUninitialize();
    if (l->image != INVALID_HANDLE_VALUE) CloseHandle(l->image);
    if (l->bin != INVALID_HANDLE_VALUE) CloseHandle(l->bin);
    bw_namespace_close(&l->space); bw_free_principals(&l->principals);
    HeapFree(GetProcessHeap(), 0, l);
}
