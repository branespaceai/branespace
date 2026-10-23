/* Closed graphical entry arguments; no caller command or executable selection. */
#ifndef BRANESPACE_DESKTOP_ARGUMENTS_H
#define BRANESPACE_DESKTOP_ARGUMENTS_H
#include "arguments.h"

static int component_equal(const wchar_t *left, const wchar_t *right) {
    for (; *left && *right; ++left, ++right) {
        wchar_t a = (*left >= L'A' && *left <= L'Z') ? *left + 32 : *left;
        wchar_t b = (*right >= L'A' && *right <= L'Z') ? *right + 32 : *right;
        if (a != b) return 0;
    }
    return *left == *right;
}

static int application_file(wchar_t *out, const wchar_t *root, const wchar_t *suffix) {
    if (wcslen(root) + wcslen(suffix) >= COMMAND_LIMIT) return 0;
    wcscpy(out, root);
    wcscat(out, suffix);
    return 1;
}

static int desktop_application(const wchar_t *module, wchar_t *application) {
    if (!module || !wcslen(module) || wcslen(module) >= COMMAND_LIMIT) return 0;
    wcscpy(application, module);
    wchar_t *name = wcsrchr(application, L'\\');
    if (!name || !component_equal(name + 1, L"Branespace.exe")) return 0;
    *name = L'\0';
    name = wcsrchr(application, L'\\');
    if (!name || !component_equal(name + 1, L"bin")) return 0;
    *name = L'\0';
    /* This personal R&D profile uses a local drive, not network applications. */
    if (wcslen(application) <= 3 || application[1] != L':' || application[2] != L'\\' ||
        !((application[0] >= L'A' && application[0] <= L'Z') ||
          (application[0] >= L'a' && application[0] <= L'z'))) return 0;
    return 1;
}

static int desktop_command(const wchar_t *module, int argc, const wchar_t *const *argv,
                           wchar_t *application, wchar_t *python, wchar_t *script,
                           wchar_t *command) {
    if (!module || !argv || (argc != 1 && argc != 3) || !wcslen(module) ||
        wcslen(module) >= COMMAND_LIMIT) return 0;
    if (argc == 3) {
        if (!argv[1] || !argv[2] || wcscmp(argv[1], L"--home") ||
            !wcslen(argv[2]) || wcslen(argv[2]) > 4096) return 0;
        for (const wchar_t *p = argv[2]; *p; ++p) if (*p < 32 || *p == 127) return 0;
    }
    if (!desktop_application(module, application)) return 0;
    if (!application_file(python, application, L"\\runtime\\pythonw.exe") ||
        !application_file(script, application, L"\\desktop\\desktop_ui.py") ||
        !extended_interpreter_path(python)) return 0;
    const wchar_t *arguments[] = {python, L"-I", L"-B", script, L"--resources", application};
    size_t used = 0;
    for (size_t i = 0; i < sizeof(arguments) / sizeof(arguments[0]); ++i)
        if (!append_argument(command, &used, arguments[i])) return 0;
    if (argc == 3 && (!append_argument(command, &used, L"--home") ||
                      !append_argument(command, &used, argv[2]))) return 0;
    return 1;
}
#endif
