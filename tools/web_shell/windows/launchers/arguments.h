/* Bounded Microsoft CRT argument encoding used by the native service entry. */
#ifndef BRANESPACE_WINDOWS_ARGUMENTS_H
#define BRANESPACE_WINDOWS_ARGUMENTS_H
#include <stddef.h>
#include <wchar.h>

#define COMMAND_LIMIT 32767

static int append_character(wchar_t *out, size_t *used, wchar_t value) {
    if (*used >= COMMAND_LIMIT - 1) return 0;
    out[(*used)++] = value;
    out[*used] = L'\0';
    return 1;
}

/* Microsoft CRT argv quoting. The application path is also explicit in
 * CreateProcessW: no executable search, shell, environment expansion or command
 * text supplied by the caller. The only caller value is the instance path.
 */
static int append_argument(wchar_t *out, size_t *used, const wchar_t *value) {
    if (*used && !append_character(out, used, L' ')) return 0;
    if (!append_character(out, used, L'"')) return 0;
    for (;;) {
        size_t slashes = 0;
        while (*value == L'\\') { ++slashes; ++value; }
        size_t count = (*value == L'"' || *value == L'\0') ? slashes * 2 : slashes;
        while (count--) if (!append_character(out, used, L'\\')) return 0;
        if (*value == L'\0') break;
        if (*value == L'"' && !append_character(out, used, L'\\')) return 0;
        if (!append_character(out, used, *value++)) return 0;
    }
    return append_character(out, used, L'"');
}


/* Use the same local executable through Windows' verbatim spelling so Python
 * can import deep package files even when LongPathsEnabled is disabled. This
 * changes only the launch spelling; custody and saved identities stay normal. */
static inline int extended_interpreter_path(wchar_t *path) {
    size_t length = wcslen(path);
    if (length < 4 || length + 4 >= COMMAND_LIMIT || path[1] != L':' || path[2] != L'\\' ||
        !((path[0] >= L'A' && path[0] <= L'Z') || (path[0] >= L'a' && path[0] <= L'z'))) return 0;
    wmemmove(path + 4, path, length + 1);
    wmemcpy(path, L"\\\\?\\", 4);
    return 1;
}

#endif
