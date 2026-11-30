#ifndef BRANESPACE_DNF4_SELECTION_H
#define BRANESPACE_DNF4_SELECTION_H
/* Inspect the already authenticated, bounded, flat native distribution
 * record. Never choose a package manager from PATH or executable presence. */
#include <stddef.h>
#include <string.h>

static inline const char *brane_distribution_space(const char *p) {
    return p + strspn(p, " \n\t\r");
}

static inline int brane_distribution_string(const char **p, const char **value, size_t *length) {
    if (**p != '"') return 0;
    *value = ++*p;
    while (**p && **p != '"') {
        /* Distribution keys, ids, versions, hashes and canonical URL origins
         * are emitted as plain ASCII. Refuse alternate encodings. */
        if ((unsigned char)**p < 32 || (unsigned char)**p > 126 || **p == '\\') return 0;
        ++*p;
    }
    if (!**p) return 0;
    *length = *p - *value;
    ++*p;
    return 1;
}

static inline int brane_distribution_equal(const char *p, size_t length, const char *value) {
    return strlen(value) == length && !memcmp(p, value, length);
}

/* -1 invalid/unrecognized, 0 legacy generic, 1 supported native DNF4 selection. */
static inline int brane_distribution_dnf4(const char *p, const char *scope, const char *architecture) {
    const char *const keys[] = {"linux_distribution", "channel", "installation_owner", "platform", "architecture"};
    const char *const expected[] = {scope, "production", "dnf", "linux", architecture};
    unsigned present = 0, matching = 0;
    int rhel = 0, x86 = 0;
    p = brane_distribution_space(p);
    if (*p++ != '{') return -1;
    p = brane_distribution_space(p);
    if (*p == '}') return brane_distribution_space(p + 1)[0] ? -1 : 0;
    for (;;) {
        const char *key, *value = NULL;
        size_t key_len, value_len = 0;
        if (!brane_distribution_string(&p, &key, &key_len)) return -1;
        p = brane_distribution_space(p);
        if (*p++ != ':') return -1;
        p = brane_distribution_space(p);
        if (*p == '"') {
            if (!brane_distribution_string(&p, &value, &value_len)) return -1;
        } else {
            size_t digits = strspn(p, "0123456789");
            if (!digits || (digits > 1 && *p == '0')) return -1;
            p += digits;
        }
        for (unsigned i = 0; i < sizeof(keys)/sizeof(keys[0]); ++i) {
            if (!brane_distribution_equal(key, key_len, keys[i])) continue;
            unsigned bit = 1U << i;
            if (present & bit || !value) return -1;
            present |= bit;
            if (i == 0) {
                rhel = brane_distribution_equal(value, value_len, "rhel/10.3");
                if (!rhel && !brane_distribution_equal(value, value_len, "centos/10")) continue;
            } else if (i == 4) {
                x86 = brane_distribution_equal(value, value_len, "x86_64");
                if (!x86 && !brane_distribution_equal(value, value_len, "arm64")) continue;
            }
            if (!expected[i] || brane_distribution_equal(value, value_len, expected[i])) matching |= bit;
        }
        p = brane_distribution_space(p);
        if (*p == '}') break;
        if (*p++ != ',') return -1;
        p = brane_distribution_space(p);
    }
    if (*brane_distribution_space(p + 1)) return -1;
    if (!(present & 1)) return 0;
    return matching == 31 && (!rhel || x86) ? 1 : -1;
}
#endif
