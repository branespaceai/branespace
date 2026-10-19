#ifndef BRANESPACE_UPDATE_WIRE_H
#define BRANESPACE_UPDATE_WIRE_H
/* Closed, canonical native-control fields. Callers consume exact ordered keys
 * and delimiters; there is no recursive/general-purpose JSON interpreter.
 * Paths use raw UTF-8 and quote/backslash escapes, matching the update guard.
 * Control characters, alternative encodings, duplicate/unknown keys, floats,
 * booleans and noncanonical numbers are deliberately not admitted. */
#include "../linux/fingerprint.h"
#include <limits.h>
#include <stdio.h>
#include <string.h>

#define BRANE_WIRE_LIMIT 4096
typedef struct { const char *p; int ok; } brane_wire;

static int wire_take(brane_wire *wire, const char *expected) {
    size_t length = strlen(expected);
    if (!wire->ok || strncmp(wire->p, expected, length)) return wire->ok = 0;
    wire->p += length;
    return 1;
}

static int wire_key(brane_wire *wire, const char *name) {
    char key[80];
    int count = snprintf(key, sizeof(key), "\"%s\":", name);
    return count > 0 && count < (int)sizeof(key) && wire_take(wire, key);
}

static int wire_string(brane_wire *wire, const char *name, char *out, size_t capacity) {
    if (!wire_key(wire, name)) return 0;
    const char *start = wire->p;
    if (!wire_take(wire, "\"")) return 0;
    size_t used = 0;
    while (wire->ok && *wire->p && *wire->p != '"') {
        unsigned char byte = (unsigned char)*wire->p++;
        if (byte < 32 || used + 1 >= capacity) return wire->ok = 0;
        if (byte == '\\') {
            byte = (unsigned char)*wire->p++;
            if (byte != '\\' && byte != '"') return wire->ok = 0;
        }
        out[used++] = (char)byte;
    }
    out[used] = '\0';
    if (!wire_take(wire, "\"")) return 0;
    char quoted[BRANE_WIRE_LIMIT + 1];
    if (!branespace_linux_json_quote(out, quoted, sizeof(quoted), 0) ||
        strlen(quoted) != (size_t)(wire->p - start) ||
        memcmp(start, quoted, (size_t)(wire->p - start))) return wire->ok = 0;
    return 1;
}

static int wire_number(brane_wire *wire, const char *name, int *out) {
    if (!wire_key(wire, name) || *wire->p < '0' || *wire->p > '9') return wire->ok = 0;
    const char *start = wire->p;
    int value = 0;
    while (*wire->p >= '0' && *wire->p <= '9') {
        int digit = *wire->p++ - '0';
        if (value > (INT_MAX - digit) / 10) return wire->ok = 0;
        value = value * 10 + digit;
    }
    if (*start == '0' && wire->p - start != 1) return wire->ok = 0;
    *out = value;
    return 1;
}

static int wire_hex(const char *text, size_t count) {
    if (strlen(text) != count) return 0;
    for (size_t i = 0; i < count; i++)
        if (!((text[i] >= '0' && text[i] <= '9') || (text[i] >= 'a' && text[i] <= 'f'))) return 0;
    return 1;
}

static int wire_uuid(const char *text) {
    if (strlen(text) != 36) return 0;
    for (size_t i = 0; i < 36; i++) {
        if (i == 8 || i == 13 || i == 18 || i == 23) { if (text[i] != '-') return 0; }
        else if (!((text[i] >= '0' && text[i] <= '9') || (text[i] >= 'a' && text[i] <= 'f'))) return 0;
    }
    return 1;
}

static int wire_argument(const char *text) {
    if (!*text || *text == '0') return -1;
    int value = 0;
    for (; *text; text++) {
        if (*text < '0' || *text > '9' || value > (INT_MAX - (*text - '0')) / 10) return -1;
        value = value * 10 + (*text - '0');
    }
    return value;
}

#define WIRE_STRING(w, name, out) wire_string((w), (name), (out), sizeof(out))
#endif
