/* Actual graphical-entry layout, argument and capacity rules, without Win32. */
#include <assert.h>
#include <stdlib.h>
#include <wchar.h>
#include "desktop_arguments.h"

static wchar_t application[COMMAND_LIMIT], python[COMMAND_LIMIT], script[COMMAND_LIMIT];
static struct { wchar_t command[COMMAND_LIMIT]; wchar_t sentinel; } out;

static int build(const wchar_t *module, int argc, const wchar_t *const *argv) {
    out.sentinel = L'X';
    int result = desktop_command(module, argc, argv, application, python, script, out.command);
    assert(out.sentinel == L'X');
    return result;
}

int main(void) {
    const wchar_t *plain[] = {L"caller-name-ignored"};
    const wchar_t *explicit_home[] = {L"caller", L"--home", L"D:\\Čeněk & friends\\尾\\"};
    const wchar_t *module = L"C:\\Application Čeněk & 尾\\bin\\Branespace.exe";
    assert(build(module, 1, plain));
    assert(wcscmp(application, L"C:\\Application Čeněk & 尾") == 0);
    assert(wcscmp(python, L"\\\\?\\C:\\Application Čeněk & 尾\\runtime\\pythonw.exe") == 0);
    assert(wcscmp(script, L"C:\\Application Čeněk & 尾\\desktop\\desktop_ui.py") == 0);
    assert(wcscmp(out.command,
        L"\"\\\\?\\C:\\Application Čeněk & 尾\\runtime\\pythonw.exe\" \"-I\" \"-B\" "
        L"\"C:\\Application Čeněk & 尾\\desktop\\desktop_ui.py\" \"--resources\" "
        L"\"C:\\Application Čeněk & 尾\"") == 0);
    assert(build(module, 3, explicit_home));
    assert(wcsstr(out.command, L"\"--home\" \"D:\\Čeněk & friends\\尾\\\\\"") != NULL);
    assert(build(L"c:\\app\\BIN\\BRANESPACE.EXE", 1, plain));
    const wchar_t *bad_modules[] = {L"", L"C:\\app\\Branespace.exe",
        L"C:\\app\\other\\Branespace.exe", L"C:\\app\\bin\\Other.exe",
        L"relative\\bin\\Branespace.exe", L"C:\\bin\\Branespace.exe",
        L"\\\\server\\share\\bin\\Branespace.exe"};
    for (size_t i = 0; i < sizeof(bad_modules) / sizeof(bad_modules[0]); ++i)
        assert(!build(bad_modules[i], 1, plain));
    assert(!build(module, 0, plain));
    assert(!build(module, 2, explicit_home));
    assert(!build(module, 4, explicit_home));
    const wchar_t *bad_home[] = {L"", L"bad\npath", L"bad\tpath", L"bad\177path"};
    for (size_t i = 0; i < sizeof(bad_home) / sizeof(bad_home[0]); ++i) {
        explicit_home[2] = bad_home[i];
        assert(!build(module, 3, explicit_home));
    }
    explicit_home[2] = L"D:\\instance";
    explicit_home[1] = L"--resources";
    assert(!build(module, 3, explicit_home));
    explicit_home[1] = L"--home";
    wchar_t long_home[4098];
    wmemset(long_home, L'x', 4097); long_home[4097] = L'\0';
    explicit_home[2] = long_home;
    assert(!build(module, 3, explicit_home));
    long_home[4096] = L'\0';
    assert(build(module, 3, explicit_home));
    wchar_t *large = calloc(COMMAND_LIMIT, sizeof(wchar_t));
    assert(large);
    wmemset(large, L'x', COMMAND_LIMIT - 1);
    large[0] = L'C'; large[1] = L':'; large[2] = L'\\';
    const wchar_t suffix[] = L"\\bin\\Branespace.exe";
    wcscpy(large + COMMAND_LIMIT - 1 - wcslen(suffix), suffix);
    assert(!build(large, 1, plain)); /* Never truncate a path or the full command. */
    large[12000] = L'\0'; wcscat(large, suffix);
    assert(!build(large, 1, plain)); /* Each file fits, but repeated paths do not. */
    free(large);
    return 0;
}
