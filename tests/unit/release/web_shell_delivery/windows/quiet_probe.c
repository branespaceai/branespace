/* Synthetic python.exe for launcher tests. Never imports Core or opens a home. */
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <stdio.h>
#include <wchar.h>
#include "arguments.h"

static int inherited_lease(void) {
    wchar_t text[128], trailing;
    unsigned long long handle, index;
    unsigned long volume;
    DWORD size = GetEnvironmentVariableW(L"BRANESPACE_WINDOWS_APPLICATION_LEASE", text, 128);
    if (!size || size >= 128 || swscanf(text, L"%llu:%lu:%llu%c", &handle, &volume, &index, &trailing) != 3) return 0;
    BY_HANDLE_FILE_INFORMATION info;
    if (!GetFileInformationByHandle((HANDLE)(ULONG_PTR)handle, &info)) return 0;
    return info.dwVolumeSerialNumber == volume &&
        (((unsigned long long)info.nFileIndexHigh << 32) | info.nFileIndexLow) == index;
}

static int record(const wchar_t *path, int exact) {
    BOOL in_job = FALSE;
    DWORD mode = 0;
    if (!IsProcessInJob(GetCurrentProcess(), NULL, &in_job)) return 0;
    char value[512];
    int count = snprintf(value, sizeof(value),
        "{\"pid\":%lu,\"arguments_exact\":%s,\"console_attached\":%s,\"stdout_console\":%s,\"in_job\":%s,\"application_lease\":%s}\n",
        GetCurrentProcessId(), exact ? "true" : "false",
        GetConsoleWindow() ? "true" : "false",
        GetConsoleMode(GetStdHandle(STD_OUTPUT_HANDLE), &mode) ? "true" : "false",
        in_job ? "true" : "false", inherited_lease() ? "true" : "false");
    if (count <= 0 || (size_t)count >= sizeof(value)) return 0;
    HANDLE file = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_NEW, 0, NULL);
    if (file == INVALID_HANDLE_VALUE) return 0;
    DWORD written = 0;
    BOOL ok = WriteFile(file, value, (DWORD)count, &written, NULL) && written == (DWORD)count;
    CloseHandle(file);
    return ok;
}

int wmain(int argc, wchar_t **argv) {
    if (argc == 3 && wcscmp(argv[1], L"--grandchild") == 0) {
        if (!record(argv[2], 1)) return 94;
        Sleep(120000);
        return 42;
    }
    const wchar_t *expected[] = {L"-I", L"-B", L"-m", L"branespace", L"shell", L"service", L"run", L"--home"};
    if (argc != 10) return 93;
    for (int i = 1; i < 9; ++i) if (wcscmp(argv[i], expected[i - 1])) return 93;
    wchar_t hold[4] = {0};
    if (GetEnvironmentVariableW(L"BRANESPACE_TEST_HOLD", hold, 4) == 1 && hold[0] == L'1') {
        wchar_t exe[COMMAND_LIMIT] = {0}, report[COMMAND_LIMIT] = {0}, command[COMMAND_LIMIT] = {0};
        DWORD size = GetModuleFileNameW(NULL, exe, COMMAND_LIMIT);
        if (!size || size >= COMMAND_LIMIT || wcslen(argv[9]) + 7 >= COMMAND_LIMIT) return 95;
        wcscpy(report, argv[9]); wcscat(report, L".child");
        size_t used = 0;
        if (!append_argument(command, &used, exe) || !append_argument(command, &used, L"--grandchild") ||
            !append_argument(command, &used, report)) return 95;
        STARTUPINFOW start = {0}; start.cb = sizeof(start);
        PROCESS_INFORMATION child = {0};
        if (!CreateProcessW(exe, command, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, NULL, &start, &child)) return 95;
        CloseHandle(child.hThread); CloseHandle(child.hProcess);
        if (!record(argv[9], 1)) return 94;
        Sleep(120000);
    } else {
        if (!record(argv[9], 1)) return 94;
        wchar_t event_name[256] = {0};
        DWORD length = GetEnvironmentVariableW(L"BRANESPACE_TEST_RELEASE", event_name, 256);
        if (length) {
            if (length >= 256) return 96;
            HANDLE event = OpenEventW(SYNCHRONIZE, FALSE, event_name);
            if (!event) return 96;
            DWORD waited = WaitForSingleObject(event, 30000);
            CloseHandle(event);
            if (waited != WAIT_OBJECT_0) return 96;
        }
    }
    return 42;
}
