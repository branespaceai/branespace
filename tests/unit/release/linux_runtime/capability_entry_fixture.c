/* Compile only into the native launcher unit fixture. The real release entry
 * and its linkage stay intact, with the three capability inputs under test. */
#define getresuid fixture_getresuid
#define getresgid fixture_getresgid
#define syscall fixture_syscall
#include BRANESPACE_TEST_ENTRY
#undef getresuid
#undef getresgid
#undef syscall
#include <stdarg.h>

int fixture_getresuid(uid_t *real, uid_t *effective, uid_t *saved) {
    *real = *effective = *saved = 1000;
    const char *identity = getenv("TEST_IDENTITY");
    if (!strcmp(identity, "root")) *real = *effective = *saved = 0;
    if (!strcmp(identity, "saved-root")) *saved = 0;
    return 0;
}

int fixture_getresgid(gid_t *real, gid_t *effective, gid_t *saved) {
    *real = *effective = *saved = 1000;
    if (!strcmp(getenv("TEST_IDENTITY"), "saved-root-group")) *saved = 0;
    return 0;
}

long fixture_syscall(long number, ...) {
    va_list args;
    va_start(args, number);
    struct __user_cap_header_struct *header = va_arg(args, struct __user_cap_header_struct *);
    struct __user_cap_data_struct *caps = va_arg(args, struct __user_cap_data_struct *);
    va_end(args);
    if (header->version != _LINUX_CAPABILITY_VERSION_3 || header->pid != 0) return -1;
    if (number == SYS_capget) {
        if (getenv("TEST_CAPGET_FAILURE")) return -1;
        uint64_t inherited = strtoull(getenv("TEST_INHERITED"), NULL, 0);
        uint64_t permitted = strtoull(getenv("TEST_PERMITTED"), NULL, 0);
        uint64_t effective = strtoull(getenv("TEST_EFFECTIVE"), NULL, 0);
        for (size_t i = 0; i < _LINUX_CAPABILITY_U32S_3; ++i) {
            caps[i].inheritable = (uint32_t)(inherited >> (i * 32));
            caps[i].permitted = (uint32_t)(permitted >> (i * 32));
            caps[i].effective = (uint32_t)(effective >> (i * 32));
        }
        return 0;
    }
    if (number != SYS_capset || getenv("TEST_CAPSET_FAILURE")) return -1;
    for (size_t i = 0; i < _LINUX_CAPABILITY_U32S_3; ++i)
        if (caps[i].permitted || caps[i].inheritable || caps[i].effective) return -1;
    return setenv("TEST_CAPSET_OBSERVED", "1", 1);
}

