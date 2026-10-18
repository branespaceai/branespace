/* Golden argument vectors, plus the actual native parser when run on Windows. */
#include <assert.h>
#include <stdlib.h>
#include <wchar.h>
#ifdef _WIN32
#include <windows.h>
#include <shellapi.h>
#endif
#include "arguments.h"

int main(void) {
    const wchar_t *inputs[] = {L"", L"plain", L"two words", L"a\"b", L"a\\", L"a\\\"b",
                               L"C:\\Users\\Čeněk & friends", L"C:\\尾\\☃"};
    const wchar_t *expected[] = {L"\"\"", L"\"plain\"", L"\"two words\"", L"\"a\\\"b\"",
                                 L"\"a\\\\\"", L"\"a\\\\\\\"b\"",
                                 L"\"C:\\Users\\Čeněk & friends\"", L"\"C:\\尾\\☃\""};
    wchar_t output[COMMAND_LIMIT] = {0};
    for (size_t i = 0; i < sizeof(inputs) / sizeof(inputs[0]); ++i) {
        size_t used = 0;
        assert(append_argument(output, &used, inputs[i]));
        assert(wcscmp(output, expected[i]) == 0);
        assert(used == wcslen(output));
#ifdef _WIN32
        used = 0;
        assert(append_argument(output, &used, L"probe.exe"));
        assert(append_argument(output, &used, inputs[i]));
        int argc = 0;
        wchar_t **argv = CommandLineToArgvW(output, &argc);
        assert(argv && argc == 2 && wcscmp(argv[1], inputs[i]) == 0);
        LocalFree(argv);
#endif
    }
    size_t used = 0;
    assert(append_argument(output, &used, L"one"));
    assert(append_argument(output, &used, L""));
    assert(append_argument(output, &used, L"two three"));
    assert(wcscmp(output, L"\"one\" \"\" \"two three\"") == 0);
    struct { wchar_t data[COMMAND_LIMIT]; wchar_t sentinel; } bounded = {{0}, L'X'};
    used = COMMAND_LIMIT - 2;
    assert(!append_argument(bounded.data, &used, L"x"));
    assert(bounded.sentinel == L'X' && bounded.data[COMMAND_LIMIT - 1] == L'\0');
    wchar_t *long_value = calloc(COMMAND_LIMIT, sizeof(wchar_t));
    assert(long_value);
    wmemset(long_value, L'\\', COMMAND_LIMIT - 1);
    used = 0;
    assert(!append_argument(bounded.data, &used, long_value));
    assert(bounded.sentinel == L'X');
    free(long_value);
    return 0;
}
