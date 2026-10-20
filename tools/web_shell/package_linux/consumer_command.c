/* Closed native consumer operations. Root never loads Python or private homes;
 * inspection first drops to the owner. The launcher supplies its mapped path. */
#define _GNU_SOURCE
#include "consumer_registry.h"
#include "../native/application_lease.h"
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static _Noreturn void reply(int result, const struct brane_package_consumer *record) {
    char raw[BRANE_CONSUMER_RECORD_LIMIT];
    int size = record && result == BRANE_CONSUMERS_OK ? branespace_consumer_record_encode(record, raw) : 0;
    if (record && !size) result = BRANE_CONSUMERS_UNAVAILABLE;
    if (printf("%d\n", result) < 0 || (size && fwrite(raw, 1, (size_t)size, stdout) != (size_t)size) || fflush(stdout))
        exit(75);
    exit(0);
}

static size_t length(const char *text) {
    if (!text || !*text || (text[0] == '0' && text[1])) reply(BRANE_CONSUMERS_UNAVAILABLE, NULL);
    size_t value = 0;
    for (; *text; text++) {
        if (*text < '0' || *text > '9' ||
            value > (BRANE_CONSUMER_RECORD_LIMIT - 1 - (unsigned)(*text - '0')) / 10)
            reply(BRANE_CONSUMERS_UNAVAILABLE, NULL);
        value = value * 10 + (unsigned)(*text - '0');
    }
    if (value >= BRANE_CONSUMER_RECORD_LIMIT) reply(BRANE_CONSUMERS_UNAVAILABLE, NULL);
    return value;
}

static long long milliseconds(void) {
    struct timespec value;
    if (clock_gettime(CLOCK_MONOTONIC, &value)) reply(BRANE_CONSUMERS_UNAVAILABLE, NULL);
    return (long long)value.tv_sec * 1000 + value.tv_nsec / 1000000;
}

static void payload(char *raw, size_t size) {
    long long deadline = milliseconds() + 10000;
    size_t offset = 0;
    int flags = fcntl(STDIN_FILENO, F_GETFL);
    if (flags < 0 || fcntl(STDIN_FILENO, F_SETFL, flags | O_NONBLOCK)) reply(BRANE_CONSUMERS_UNAVAILABLE, NULL);
    while (1) {
        long long remaining = deadline - milliseconds();
        if (remaining <= 0) reply(BRANE_CONSUMERS_UNAVAILABLE, NULL);
        struct pollfd poller = {.fd = STDIN_FILENO, .events = POLLIN};
        int available = poll(&poller, 1, (int)remaining);
        if (available < 0 && errno == EINTR) continue;
        if (available <= 0) reply(BRANE_CONSUMERS_UNAVAILABLE, NULL);
        /* One extra byte distinguishes an exact closed frame from trailing data. */
        ssize_t count = read(STDIN_FILENO, raw + offset, size + 1 - offset);
        if (count < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        if (count < 0) reply(BRANE_CONSUMERS_UNAVAILABLE, NULL);
        if (!count) {
            if (offset != size) reply(BRANE_CONSUMERS_UNAVAILABLE, NULL);
            raw[offset] = '\0'; return;
        }
        offset += (size_t)count;
        if (offset > size) reply(BRANE_CONSUMERS_UNAVAILABLE, NULL);
    }
}

_Noreturn void branespace_consumer_command(int argc, char **argv,
    const char *application, const char *executable) {
    signal(SIGPIPE, SIG_IGN);
    if (argc < 3 || getuid() != geteuid() || getgid() != getegid()) reply(BRANE_CONSUMERS_UNAVAILABLE, NULL);
    const char *operation = argv[2];
    int initialize = !strcmp(operation, "initialize"), observe = !strcmp(operation, "observe");
    int discard = !strcmp(operation, "discard-pending");
    int owner = !strcmp(operation, "inspect-owner");
    int preflight = !strcmp(operation, "preflight-owner");
    if ((initialize && (argc != 3 || getuid() != 0)) || (observe && (argc != 4 || getuid() == 0)) ||
        (discard && (argc != 4 || getuid() == 0)) ||
        (owner && (argc != 4 || getuid() != 0)) ||
        (preflight && (argc != 5 || getuid() != 0)) ||
        (!initialize && !observe && !discard && !owner && !preflight &&
            (strcmp(operation, "change") || argc != 5 || getuid() == 0)))
        reply(BRANE_CONSUMERS_UNAVAILABLE, NULL);
#if !defined(__linux__)
    /* macOS currently supplies inventory only. Cross-user coordination must
     * use its own verified native handoff before these operations can exist. */
    if (owner || preflight) reply(BRANE_CONSUMERS_UNAVAILABLE, NULL);
#endif
    int lease = branespace_application_lease(executable, application, 0);
    if (lease < 0) reply(lease == -2 ? BRANE_CONSUMERS_UPDATE_PENDING :
        lease == -3 ? BRANE_CONSUMERS_BUSY : BRANE_CONSUMERS_UNAVAILABLE, NULL);
    if (initialize) reply(branespace_consumer_registry_initialize(application), NULL);
#if defined(__linux__)
    if (owner) reply(branespace_consumer_owner_inspect(application, executable, argv[3]), NULL);
    if (preflight) reply(branespace_consumer_owner_preflight(application, executable, argv[3], argv[4]), NULL);
#endif
    struct brane_package_consumer before = {0}, after = {0};
    if (observe) {
        int result = branespace_consumer_registry_observe(application, argv[3], &before);
        reply(result, result == BRANE_CONSUMERS_OK ? &before : NULL);
    }
    size_t before_size = discard ? 0 : length(argv[3]), after_size = length(argv[discard ? 3 : 4]);
    if (!before_size && !after_size) reply(BRANE_CONSUMERS_UNAVAILABLE, NULL);
    char raw[BRANE_CONSUMER_RECORD_LIMIT * 2 + 1], first[BRANE_CONSUMER_RECORD_LIMIT];
    payload(raw, before_size + after_size);
    memcpy(first, raw, before_size); first[before_size] = '\0';
    if ((before_size && !branespace_consumer_record_decode(first, before_size, &before)) ||
        (after_size && !branespace_consumer_record_decode(raw + before_size, after_size, &after)))
        reply(BRANE_CONSUMERS_UNAVAILABLE, NULL);
    if (discard) reply(branespace_consumer_registry_discard_pending(application, &after), NULL);
    reply(branespace_consumer_registry_change(application, before_size ? &before : NULL,
        after_size ? &after : NULL), NULL);
}
