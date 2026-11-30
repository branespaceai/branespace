/* Linux continuation of an already settled OS-user service. The six inherited
 * handles remain held outside the replaceable application tree. An exact
 * receiver gets one grant; repair requires native proof of its departure.
 * Completion can exec the verified replacement in this same service PID.
 * Neither this protocol nor its tree digest authenticates a release. */
#define _GNU_SOURCE
#include "update_holder.h"
#include "update_wire.h"
#include "application_lease.h"
#include "../linux/sha256.h"
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/random.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

typedef struct {
    char raw[BRANE_WIRE_LIMIT + 1], application[PATH_MAX], candidate[65], update[37];
} update_intent;

typedef struct {
    int descriptors[6], completion;
    char generation[37], update[37], digest[65], home[PATH_MAX];
    update_intent intent;
} update_hold;

typedef struct {
    char generation[37], update[37], digest[65], request[37], operation[32], token[37], schema[64];
    int has_token, has_intent;
    update_intent intent;
} update_request;

static _Noreturn void fail(void) {
    fputs("The exact application update could not retain or resume its service. Inspect the unfinished update.\n", stderr);
    exit(75);
}

static int64_t milliseconds(void) {
    struct timespec value;
    if (clock_gettime(CLOCK_MONOTONIC, &value)) return -1;
    return (int64_t)value.tv_sec * 1000 + value.tv_nsec / 1000000;
}

static int transfer(int descriptor, void *bytes, size_t length, int writing) {
    unsigned char *cursor = bytes;
    int64_t start = milliseconds();
    if (start < 0) return 0;
    while (length) {
        int64_t now = milliseconds(), remaining = start + 2000 - now;
        if (now < 0 || remaining <= 0) return 0;
        struct pollfd observation = {.fd = descriptor, .events = writing ? POLLOUT : POLLIN};
        int ready = poll(&observation, 1, (int)remaining);
        if (ready < 0 && errno == EINTR) continue;
        if (ready <= 0) return 0;
        ssize_t count = writing ? write(descriptor, cursor, length) : read(descriptor, cursor, length);
        if (count < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        if (count <= 0) return 0;
        cursor += count; length -= (size_t)count;
    }
    return 1;
}

static int parse_intent(brane_wire *wire, update_intent *intent) {
    char previous[65], registrations[65], owner[16], schema[64];
    const char *start = wire->p;
    if (!wire_take(wire, "{") ||
        !WIRE_STRING(wire, "application", intent->application) || !wire_take(wire, ",") ||
        !WIRE_STRING(wire, "candidate_sha256", intent->candidate) || !wire_take(wire, ",") ||
        !WIRE_STRING(wire, "owner", owner) || !wire_take(wire, ",") ||
        !WIRE_STRING(wire, "previous_sha256", previous) || !wire_take(wire, ",") ||
        !WIRE_STRING(wire, "registrations_sha256", registrations) || !wire_take(wire, ",") ||
        !WIRE_STRING(wire, "schema", schema) || !wire_take(wire, ",") ||
        !WIRE_STRING(wire, "update_id", intent->update) || !wire_take(wire, "}") ||
        intent->application[0] != '/' ||
        (strcmp(owner, "direct") && strcmp(owner, "apt") && strcmp(owner, "dnf")) ||
        strcmp(schema, "branespace.application_update_intent.v1") || !wire_uuid(intent->update) ||
        !wire_hex(previous, 64) || !wire_hex(intent->candidate, 64) || !wire_hex(registrations, 64) ||
        !strcmp(previous, intent->candidate)) return wire->ok = 0;
    size_t length = (size_t)(wire->p - start);
    if (length >= sizeof(intent->raw)) return wire->ok = 0;
    memcpy(intent->raw, start, length); intent->raw[length] = '\0';
    return 1;
}

static int parse_hold(const char *raw, update_hold *held, int resume) {
    brane_wire wire = {.p = raw, .ok = 1};
    char schema[64];
    if (!wire_take(&wire, "{")) return 0;
    if (resume && (!wire_key(&wire, "application_intent") || !parse_intent(&wire, &held->intent) ||
        !wire_take(&wire, ",") || !wire_number(&wire, "completion_fd", &held->completion) ||
        !wire_take(&wire, ","))) return 0;
    if (!wire_number(&wire, "control_fd", &held->descriptors[3]) || !wire_take(&wire, ",") ||
        !wire_number(&wire, "core_fd", &held->descriptors[4]) || !wire_take(&wire, ",") ||
        !wire_number(&wire, "directory_fd", &held->descriptors[0]) || !wire_take(&wire, ",") ||
        !WIRE_STRING(&wire, "generation_id", held->generation) || !wire_take(&wire, ",")) return 0;
    if (resume && (!WIRE_STRING(&wire, "home", held->home) || !wire_take(&wire, ","))) return 0;
    return wire_number(&wire, "runtime_fd", &held->descriptors[1]) && wire_take(&wire, ",") &&
        WIRE_STRING(&wire, "schema", schema) && wire_take(&wire, ",") &&
        WIRE_STRING(&wire, "selection_digest", held->digest) && wire_take(&wire, ",") &&
        wire_number(&wire, "shell_fd", &held->descriptors[5]) && wire_take(&wire, ",") &&
        wire_number(&wire, "storage_fd", &held->descriptors[2]) && wire_take(&wire, ",") &&
        WIRE_STRING(&wire, "update_id", held->update) && wire_take(&wire, "}") && !*wire.p &&
        !strcmp(schema, resume ? "branespace.native_service_resume.v1" : "branespace.native_update_hold.v1") &&
        wire_uuid(held->generation) && wire_uuid(held->update) && wire_hex(held->digest, 64);
}

static int parse_request(const char *raw, update_request *request) {
    brane_wire wire = {.p = raw, .ok = 1};
    int version = 0;
    if (!wire_take(&wire, "{")) return 0;
    request->has_intent = !strncmp(wire.p, "\"application_intent\":", 21);
    if (request->has_intent && (!wire_key(&wire, "application_intent") ||
        !parse_intent(&wire, &request->intent) || !wire_take(&wire, ","))) return 0;
    if (!WIRE_STRING(&wire, "generation_id", request->generation) || !wire_take(&wire, ",") ||
        !WIRE_STRING(&wire, "operation", request->operation) || !wire_take(&wire, ",")) return 0;
    request->has_token = !strncmp(wire.p, "\"receiver_token\":", 17);
    if (request->has_token && (!WIRE_STRING(&wire, "receiver_token", request->token) ||
        !wire_take(&wire, ",") || !wire_uuid(request->token))) return 0;
    return WIRE_STRING(&wire, "request_id", request->request) && wire_take(&wire, ",") &&
        WIRE_STRING(&wire, "schema", request->schema) && wire_take(&wire, ",") &&
        WIRE_STRING(&wire, "selection_digest", request->digest) && wire_take(&wire, ",") &&
        WIRE_STRING(&wire, "update_id", request->update) && wire_take(&wire, ",") &&
        wire_number(&wire, "version", &version) && wire_take(&wire, "}") && !*wire.p &&
        version == 1 && wire_uuid(request->request);
}

static int valid_handles(const update_hold *held) {
    const int *fds = held->descriptors;
    return branespace_validate_update_custody(fds[0], fds[1], fds[2], fds[3], fds[4], fds[5]) == 1;
}

static int exact(const update_request *request, const update_hold *held) {
    return !strcmp(request->generation, held->generation) && !strcmp(request->update, held->update) &&
        !strcmp(request->digest, held->digest);
}

static int valid_intent(const update_intent *intent, const update_hold *held) {
    brane_sha256 hash;
    char digest[65];
    brane_sha256_init(&hash);
    brane_sha256_update(&hash, intent->raw, strlen(intent->raw));
    brane_sha256_hex(&hash, digest);
    return !strcmp(intent->update, held->update) && !strcmp(digest, held->digest);
}

static int completed(const update_intent *intent) {
    return branespace_application_update_completed(intent->application, intent->update,
        intent->raw, strlen(intent->raw)) == 1;
}

static int fingerprint_matches(const update_intent *intent) {
    char digest[65];
    return branespace_linux_fingerprint(intent->application, digest) && !strcmp(digest, intent->candidate);
}

static int read_bootstrap(int argc, char **argv, char raw[BRANE_WIRE_LIMIT + 1]) {
    if (argc != 4 || getuid() == 0 || getuid() != geteuid() || getgid() != getegid()) fail();
    int input = wire_argument(argv[2]), length = wire_argument(argv[3]);
    struct stat value;
    if (input < 3 || length <= 0 || length > BRANE_WIRE_LIMIT || fstat(input, &value) ||
        !S_ISFIFO(value.st_mode) || (fcntl(input, F_GETFL) & O_ACCMODE) != O_RDONLY ||
        !transfer(input, raw, (size_t)length, 0)) fail();
    raw[length] = '\0';
    if (strlen(raw) != (size_t)length) fail();
    return input;
}

static size_t frame(char output[BRANE_WIRE_LIMIT], const char *body, int length) {
    if (length <= 0 || length > BRANE_WIRE_LIMIT - 4) return 0;
    unsigned size = (unsigned)length;
    output[0] = (char)(size >> 24); output[1] = (char)(size >> 16);
    output[2] = (char)(size >> 8); output[3] = (char)size;
    memcpy(output + 4, body, size);
    return size + 4;
}

static int new_token(char token[37]) {
    unsigned char bytes[16];
    if (getrandom(bytes, sizeof(bytes), GRND_NONBLOCK) != sizeof(bytes)) return 0;
    bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
    int cursor = 0;
    for (int i = 0; i < 16; i++) {
        if (i == 4 || i == 6 || i == 8 || i == 10) token[cursor++] = '-';
        snprintf(token + cursor, 3, "%02x", bytes[i]); cursor += 2;
    }
    return wire_uuid(token);
}

/* Return only on failure. The bootstrap fits in one atomic pipe write. Exec
 * keeps exactly the service resources, the candidate image lease and this pipe.
 * Neither the controller nor a replaced Python module selects the executable. */
static void resume_exec(const char *executable, int python, const char *raw, const int retained[8]) {
    int channel[2];
    size_t count = strlen(raw);
    if (!count || count > BRANE_WIRE_LIMIT || pipe2(channel, O_CLOEXEC)) return;
    if (channel[0] < 3 || channel[1] < 3 || write(channel[1], raw, count) != (ssize_t)count) {
        close(channel[0]); close(channel[1]); return;
    }
    close(channel[1]);
    int keep[9];
    memcpy(keep, retained, 8 * sizeof(int)); keep[8] = channel[0];
    if (branespace_close_other_descriptors(keep, 9) != 1) { close(channel[0]); return; }
    for (int i = 0; i < 9; i++)
        if (fcntl(keep[i], F_SETFD, 0)) { close(channel[0]); return; }
    char input[24], length[24];
    snprintf(input, sizeof(input), "%d", channel[0]);
    snprintf(length, sizeof(length), "%zu", count);
    char *arguments[9] = {(char *)executable};
    int index = 1;
    if (python) {
        arguments[index++] = "-I"; arguments[index++] = "-B"; arguments[index++] = "-m";
        arguments[index++] = "branespace.app.runtime.custody.native_resume";
    } else arguments[index++] = "--branespace-service-resume";
    arguments[index++] = input; arguments[index++] = length; arguments[index] = NULL;
    execv(executable, arguments);
    close(channel[0]);
}

static void resume_service(const update_intent *intent, const update_hold *held, int completion) {
    if (!valid_intent(intent, held) || !completed(intent) || !valid_handles(held) ||
        branespace_update_completion_writer(completion) != 1) return;
    char target[PATH_MAX], home[PATH_MAX], quoted[BRANE_WIRE_LIMIT + 1];
    int length = snprintf(target, sizeof(target), "%s/bin/branespace", intent->application);
    if (length <= 0 || length >= (int)sizeof(target)) return;
    int lease = branespace_candidate_application_lease(target, intent->application);
    if (lease < 3) return;
    if (fingerprint_matches(intent) && completed(intent) &&
        branespace_update_home(held->descriptors[0], home, sizeof(home)) == 1 &&
        branespace_linux_json_quote(home, quoted, sizeof(quoted), 0)) {
        const int *fds = held->descriptors;
        char raw[BRANE_WIRE_LIMIT + 1];
        length = snprintf(raw, sizeof(raw),
            "{\"application_intent\":%s,\"completion_fd\":%d,\"control_fd\":%d,\"core_fd\":%d,"
            "\"directory_fd\":%d,\"generation_id\":\"%s\",\"home\":%s,\"runtime_fd\":%d,"
            "\"schema\":\"branespace.native_service_resume.v1\",\"selection_digest\":\"%s\","
            "\"shell_fd\":%d,\"storage_fd\":%d,\"update_id\":\"%s\"}",
            intent->raw, completion, fds[3], fds[4], fds[0], held->generation, quoted,
            fds[1], held->digest, fds[5], fds[2], held->update);
        if (length > 0 && length < (int)sizeof(raw)) {
            int retained[8];
            memcpy(retained, fds, 6 * sizeof(int)); retained[6] = completion; retained[7] = lease;
            resume_exec(target, 0, raw, retained);
        }
    }
    close(lease);
}

_Noreturn void branespace_linux_service_resume(int argc, char **argv,
    const char *application, const char *python, int lease) {
    signal(SIGPIPE, SIG_IGN);
    char raw[BRANE_WIRE_LIMIT + 1], home[PATH_MAX];
    int input = read_bootstrap(argc, argv, raw);
    update_hold held = {0};
    if (!parse_hold(raw, &held, 1) || strcmp(application, held.intent.application) ||
        !valid_intent(&held.intent, &held) || !completed(&held.intent) ||
        !fingerprint_matches(&held.intent) || !valid_handles(&held) ||
        branespace_update_completion_writer(held.completion) != 1 ||
        branespace_update_home(held.descriptors[0], home, sizeof(home)) != 1 ||
        strcmp(home, held.home) || !completed(&held.intent)) fail();
    int retained[8];
    memcpy(retained, held.descriptors, 6 * sizeof(int)); retained[6] = held.completion; retained[7] = lease;
    for (int i = 0; i < 8; i++) {
        if (retained[i] < 3 || retained[i] == input) fail();
        for (int j = 0; j < i; j++) if (retained[i] == retained[j]) fail();
    }
    resume_exec(python, 1, raw, retained);
    fail();
}

static void update_response(int client, const update_request *request, const update_hold *held) {
    if (strcmp(request->schema, "branespace.web_shell_update_request.v1") ||
        request->has_intent || request->has_token ||
        (strcmp(request->operation, "inspect_update") && strcmp(request->operation, "prepare_update") &&
         strcmp(request->operation, "stop_update") && strcmp(request->operation, "cancel_update"))) return;
    int unbound = !strcmp(request->operation, "inspect_update") && !*request->generation &&
        !*request->update && !*request->digest;
    if (!unbound && (!wire_uuid(request->generation) || !wire_uuid(request->update) ||
        !wire_hex(request->digest, 64))) return;
    const char *state = (unbound || exact(request, held)) && strcmp(request->operation, "cancel_update") ?
        "stopped" : "unavailable";
    char body[1024], output[BRANE_WIRE_LIMIT];
    int count = snprintf(body, sizeof(body),
        "{\"generation_id\":\"%s\",\"operation\":\"%s\",\"request_id\":\"%s\","
        "\"schema\":\"branespace.web_shell_update_result.v1\",\"selection_digest\":\"%s\","
        "\"state\":\"%s\",\"update_id\":\"%s\",\"version\":1}",
        held->generation, request->operation, request->request, unbound ? held->digest : request->digest,
        state, unbound ? held->update : request->update);
    if (count <= 0 || count >= (int)sizeof(body)) return;
    size_t length = frame(output, body, count);
    if (length) (void)transfer(client, output, length, 1);
}

static int custody_request(const update_request *request, const update_hold *held) {
    if (strcmp(request->schema, "branespace.native_custody_request.v1") || !exact(request, held)) return 0;
    if (!strcmp(request->operation, "resume_service")) return request->has_intent && request->has_token;
    if (request->has_intent) return 0;
    if (!strcmp(request->operation, "take_over_custody")) return request->has_token;
    return !request->has_token && (!strcmp(request->operation, "receive_custody") ||
        !strcmp(request->operation, "inspect_custody") || !strcmp(request->operation, "recover_custody"));
}

typedef struct {
    const char *state;
    char token[37];
    uint64_t peer[3];
    int completion[2];
} receiver_state;

static void custody_response(int client, const update_request *request, const update_hold *held,
    receiver_state *receiver) {
    int dispatched = !strcmp(receiver->state, "dispatched");
    int recoverable = dispatched && branespace_update_receiver_departed(receiver->peer, receiver->completion[1]) == 1;
    int send_rights = (!strcmp(request->operation, "receive_custody") && !strcmp(receiver->state, "retained")) ||
        (!strcmp(request->operation, "recover_custody") && recoverable);
    if (send_rights) {
        uint64_t peer[3];
        if (branespace_update_receiver_identity(client, peer) != 1) return;
        if (receiver->completion[1] >= 0) close(receiver->completion[1]);
        receiver->completion[0] = receiver->completion[1] = -1;
        receiver->token[0] = '\0';
        memcpy(receiver->peer, peer, sizeof(peer));
        receiver->state = "unavailable";
        if (valid_handles(held) && !pipe2(receiver->completion, O_CLOEXEC) &&
            receiver->completion[0] >= 3 && receiver->completion[1] >= 3 && new_token(receiver->token)) {
            receiver->state = "dispatched";
        } else {
            for (int i = 0; i < 2; i++) {
                if (receiver->completion[i] >= 0) close(receiver->completion[i]);
                receiver->completion[i] = -1;
            }
            send_rights = 0;
        }
    }
    if (!strcmp(request->operation, "resume_service")) {
        if (!dispatched || !*receiver->token || strcmp(request->token, receiver->token)) return;
        receiver->state = "resume_failed"; /* One attempt, including uncertain exec. */
        resume_service(&request->intent, held, receiver->completion[1]);
        /* A lost failure notice still leaves resume_failed available to inspection. */
        (void)transfer(receiver->completion[1], "\x03", 1, 1);
    }
    const char *state = !strcmp(request->operation, "inspect_custody") && recoverable ? "recoverable" : receiver->state;
    int takeover = !strcmp(request->operation, "take_over_custody");
    if (takeover) {
        if (!dispatched || !*receiver->token || strcmp(request->token, receiver->token) || !valid_handles(held)) return;
        for (int i = 0; i < 6; i++) close(held->descriptors[i]);
        if (write(receiver->completion[1], "\x01", 1) != 1) exit(75);
        close(receiver->completion[1]);
        state = "taken_over";
    }
    char body[1024], output[BRANE_WIRE_LIMIT];
    int count = snprintf(body, sizeof(body),
        "{\"descriptor_count\":%d,\"generation_id\":\"%s\",\"operation\":\"%s\",\"receiver_token\":\"%s\","
        "\"request_id\":\"%s\",\"schema\":\"branespace.native_custody_result.v1\","
        "\"selection_digest\":\"%s\",\"state\":\"%s\",\"update_id\":\"%s\",\"version\":1}",
        send_rights ? 7 : 0, held->generation, request->operation, send_rights ? receiver->token : "",
        request->request, held->digest, state, held->update);
    size_t length = count > 0 && count < (int)sizeof(body) ? frame(output, body, count) : 0;
    if (length && send_rights) {
        int passed[7];
        memcpy(passed, held->descriptors, 6 * sizeof(int)); passed[6] = receiver->completion[0];
        /* A partial/lost send is still a dispatched grant. No automatic retry. */
        (void)branespace_send_update_custody(client, output, length, passed, 7);
        close(receiver->completion[0]); receiver->completion[0] = -1;
    } else if (length) (void)transfer(client, output, length, 1);
    if (takeover) exit(0);
}

_Noreturn void branespace_linux_update_hold(int argc, char **argv) {
    signal(SIGPIPE, SIG_IGN);
    char raw[BRANE_WIRE_LIMIT + 1];
    int input = read_bootstrap(argc, argv, raw);
    update_hold held = {0};
    if (!parse_hold(raw, &held, 0) || branespace_validate_update_image() != 1 || !valid_handles(&held)) fail();
    for (int i = 0; i < 6; i++) if (held.descriptors[i] == input) fail();
    if (branespace_close_other_descriptors(held.descriptors, 6) != 1 || chdir("/")) fail();
    receiver_state receiver = {.state = "retained", .completion = {-1, -1}};
    for (;;) {
        struct pollfd observation = {.fd = held.descriptors[3], .events = POLLIN};
        int ready = poll(&observation, 1, -1);
        if (ready < 0 && errno == EINTR) continue;
        if (ready <= 0 || !(observation.revents & POLLIN)) fail();
        int client = accept4(held.descriptors[3], NULL, NULL, SOCK_CLOEXEC | SOCK_NONBLOCK);
        if (client < 0) continue;
        unsigned char header[4];
        if (branespace_update_control_client(client) == 1 &&
            !fcntl(client, F_SETFL, fcntl(client, F_GETFL) | O_NONBLOCK) &&
            transfer(client, header, sizeof(header), 0)) {
            uint32_t count = ((uint32_t)header[0] << 24) | ((uint32_t)header[1] << 16) |
                ((uint32_t)header[2] << 8) | header[3];
            if (count && count <= BRANE_WIRE_LIMIT && transfer(client, raw, count, 0)) {
                raw[count] = '\0';
                update_request request = {0};
                if (strlen(raw) == count && parse_request(raw, &request)) {
                    if (custody_request(&request, &held)) custody_response(client, &request, &held, &receiver);
                    else update_response(client, &request, &held);
                }
            }
        }
        close(client);
    }
}
