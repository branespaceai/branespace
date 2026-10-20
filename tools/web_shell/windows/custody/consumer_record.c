/* Closed account/registration codec; no paths, commands or private settings. */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#include "consumer_registry.h"
#include <sddl.h>
#include <stdio.h>
#include <string.h>
#include <strsafe.h>

static const char schema[] = "branespace.windows_package_consumer.v1\n";
static int bounded(const char *text, size_t length, size_t capacity) {
    return length < capacity && memchr(text, 0, capacity) == text + length;
}
static int hex(const char *text, size_t length) {
    if (!bounded(text, length, length + 1)) return 0;
    for (size_t i = 0; i < length; ++i)
        if (!((text[i] >= '0' && text[i] <= '9') || (text[i] >= 'a' && text[i] <= 'f'))) return 0;
    return 1;
}
static int valid(const struct bw_consumer *record) {
    if (!record || !memchr(record->sid, 0, sizeof(record->sid)) ||
        !bounded(record->registration, 46, sizeof(record->registration)) ||
        memcmp(record->registration, "ai.branespace.desktop.", 22) ||
        !hex(record->registration + 22, 24) ||
        !bounded(record->installation, 36, sizeof(record->installation)) ||
        !hex(record->selection_sha256, 64) || !hex(record->definition_sha256, 64) ||
        !memchr(record->state, 0, sizeof(record->state))) return 0;
    for (size_t i = 0; i < 36; ++i) {
        char c = record->installation[i];
        if (i == 8 || i == 13 || i == 18 || i == 23) { if (c != '-') return 0; }
        else if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return 0;
    }
    if (strcmp(record->state, "preparing") && strcmp(record->state, "active") &&
        strcmp(record->state, "retiring")) return 0;
    PSID sid = NULL;
    LPSTR canonical = NULL;
    int result = ConvertStringSidToSidA(record->sid, &sid) && IsValidSid(sid) &&
        ConvertSidToStringSidA(sid, &canonical) && !strcmp(record->sid, canonical);
    if (canonical) LocalFree(canonical);
    if (sid) LocalFree(sid);
    return result;
}
int bw_consumer_encode(const struct bw_consumer *record, char raw[BW_CONSUMER_RECORD_LIMIT]) {
    if (!raw || !valid(record)) return 0;
    int size = snprintf(raw, BW_CONSUMER_RECORD_LIMIT, "%s%s\n%s\n%s\n%s\n%s\n%s\n", schema,
        record->sid, record->registration, record->installation,
        record->selection_sha256, record->definition_sha256, record->state);
    return size > 0 && size < BW_CONSUMER_RECORD_LIMIT ? size : 0;
}
static int line(char **cursor, char *out, size_t capacity) {
    char *end = strchr(*cursor, '\n');
    if (!end || end == *cursor || (size_t)(end - *cursor) >= capacity) return 0;
    memcpy(out, *cursor, (size_t)(end - *cursor));
    out[end - *cursor] = '\0'; *cursor = end + 1;
    return 1;
}
int bw_consumer_decode(const char *raw, size_t length, struct bw_consumer *record) {
    char copy[BW_CONSUMER_RECORD_LIMIT], canonical[BW_CONSUMER_RECORD_LIMIT];
    if (!raw || !record || length < sizeof(schema) || length >= sizeof(copy) ||
        memchr(raw, 0, length) || memcmp(raw, schema, sizeof(schema) - 1)) return 0;
    memcpy(copy, raw, length); copy[length] = '\0';
    char *cursor = copy + sizeof(schema) - 1;
    if (!line(&cursor, record->sid, sizeof(record->sid)) ||
        !line(&cursor, record->registration, sizeof(record->registration)) ||
        !line(&cursor, record->installation, sizeof(record->installation)) ||
        !line(&cursor, record->selection_sha256, sizeof(record->selection_sha256)) ||
        !line(&cursor, record->definition_sha256, sizeof(record->definition_sha256)) ||
        !line(&cursor, record->state, sizeof(record->state)) || *cursor) return 0;
    int size = bw_consumer_encode(record, canonical);
    return size > 0 && (size_t)size == length && !memcmp(raw, canonical, length);
}
int bw_consumer_name(const struct bw_consumer *record, wchar_t name[256]) {
    return valid(record) && SUCCEEDED(StringCchPrintfW(name, 256, L"%hs-%hs", record->sid, record->registration));
}
