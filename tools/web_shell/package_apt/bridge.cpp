// One transient native bridge joins APT's separate pre/post hooks. Its lifetime
// is bounded by the original manager's pidfd, not a PID file or a daemon service.
#include "bridge.hpp"
#include "../package_linux/manager_session.hpp"
#include "../package_retirement/apt.hpp"
#include <algorithm>
#include <cerrno>
#include <climits>
#include <csignal>
#include <cstring>
#include <fcntl.h>
#include <fstream>
#include <poll.h>
#include <sstream>
#include <stdexcept>
#include <string_view>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

namespace branespace::package_apt {
namespace {
namespace fs = std::filesystem;
using package_linux::ManagerSession;

void require(bool condition, const char *message) {
    if (!condition) throw std::runtime_error(message);
}

struct Descriptor {
    int value;
    explicit Descriptor(int fd) : value(fd) {}
    ~Descriptor() { if (value >= 0) close(value); }
    Descriptor(const Descriptor &) = delete;
    Descriptor &operator=(const Descriptor &) = delete;
};

long long milliseconds() {
    timespec now{};
    require(!clock_gettime(CLOCK_MONOTONIC, &now), "APT update clock is unavailable");
    return static_cast<long long>(now.tv_sec) * 1000 + now.tv_nsec / 1000000;
}

bool alive(int pidfd) {
    pollfd event{pidfd, POLLIN, 0};
    int result;
    do { result = poll(&event, 1, 0); } while (result < 0 && errno == EINTR);
    return result == 0;
}

int process_handle(pid_t pid) {
    require(pid > 1, "APT update requires a live manager");
    int fd = static_cast<int>(syscall(SYS_pidfd_open, pid, 0));
    require(fd >= 3, "APT manager identity could not be retained");
    return fd;
}

void root() {
    require(getuid() == 0 && geteuid() == 0 && getgid() == getegid(),
        "APT package updates require the native installation owner");
}

pid_t parent_of(pid_t pid) {
    std::ifstream input("/proc/" + std::to_string(pid) + "/stat");
    std::string line;
    require(bool(std::getline(input, line)) && line.size() <= 4096, "APT process identity is unavailable");
    auto end = line.rfind(')');
    require(end != std::string::npos, "APT process identity is invalid");
    std::istringstream fields(line.substr(end + 1));
    char state;
    pid_t parent;
    require(bool(fields >> state >> parent) && parent > 1, "APT process has no live parent");
    return parent;
}

bool image_is(pid_t pid, const fs::path &expected) {
    auto executable = fs::path("/proc") / std::to_string(pid) / "exe";
    if (fs::read_symlink(executable) != expected) return false;
    Descriptor fd(open(executable.c_str(), O_RDONLY | O_CLOEXEC));
    struct stat value{};
    return fd.value >= 3 && !fstat(fd.value, &value) && S_ISREG(value.st_mode) &&
        value.st_uid == 0 && !(value.st_mode & 0022);
}

pid_t manager_of(pid_t hook) {
    Descriptor hook_fd(process_handle(hook));
    pid_t parent = parent_of(hook);
    Descriptor parent_fd(process_handle(parent));
    auto is_apt = [](pid_t pid) {
        return image_is(pid, "/usr/bin/apt-get") || image_is(pid, "/usr/bin/apt");
    };
    pid_t manager = parent;
    if (!is_apt(parent)) {
        // APT invokes /bin/sh -c. It may exec the hook or retain one shell;
        // neither an arbitrary ancestry walk nor a caller-supplied PID is used.
        require(image_is(parent, fs::canonical("/bin/sh")), "APT hook parent is not its native shell");
        manager = parent_of(parent);
    }
    Descriptor manager_fd(process_handle(manager));
    require(is_apt(manager) && alive(manager_fd.value) && alive(parent_fd.value) && alive(hook_fd.value) &&
        parent_of(hook) == parent && (manager == parent || parent_of(parent) == manager),
        "APT hook is not attached to its original native manager");
    return manager;
}

int control_directory(const fs::path &candidate) {
    auto path = candidate.parent_path() / "control";
    require(path.is_absolute() && fs::canonical(path) == path,
        "APT update control path is not canonical");
    for (auto current = path;; current = current.parent_path()) {
        struct stat value{};
        require(!lstat(current.c_str(), &value) && S_ISDIR(value.st_mode) && value.st_uid == 0 &&
            (!(value.st_mode & 0022) || (value.st_mode & S_ISVTX)),
            "APT update control ancestry is not protected");
        if (current == current.root_path()) break;
    }
    int fd = open(path.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    struct stat value{};
    if (fd < 3 || fstat(fd, &value) || value.st_uid != 0 || (value.st_mode & 07777) != 0700) {
        if (fd >= 0) close(fd);
        throw std::runtime_error("APT update control directory is not private");
    }
    return fd;
}

sockaddr_un address(int directory) {
    sockaddr_un value{};
    value.sun_family = AF_UNIX;
    // Use the retained directory descriptor: full candidate paths may exceed
    // sun_path, and neither chdir nor an ambient /tmp rendezvous is necessary.
    std::string path = "/proc/self/fd/" + std::to_string(directory) + "/apt.sock";
    require(path.size() < sizeof(value.sun_path), "APT update address is too long");
    std::memcpy(value.sun_path, path.c_str(), path.size() + 1);
    return value;
}

void transfer(int fd, char *bytes, std::size_t size, bool writing, long long deadline) {
    while (size) {
        long long left = deadline - milliseconds();
        require(left > 0 && left <= INT_MAX, "APT update reply was not confirmed");
        pollfd event{fd, static_cast<short>(writing ? POLLOUT : POLLIN), 0};
        int result = poll(&event, 1, static_cast<int>(left));
        if (result < 0 && errno == EINTR) continue;
        require(result > 0, "APT update channel is unavailable");
        ssize_t count = writing ? send(fd, bytes, size, MSG_NOSIGNAL) : recv(fd, bytes, size, 0);
        if (count < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        require(count > 0, "APT update disconnected; inspect retained recovery state");
        bytes += count; size -= static_cast<std::size_t>(count);
    }
}

bool same_manager(int socket, pid_t manager, int manager_fd, const struct stat &manager_image) {
    ucred peer{};
    socklen_t size = sizeof(peer);
    if (getsockopt(socket, SOL_SOCKET, SO_PEERCRED, &peer, &size) || size != sizeof(peer) ||
        peer.uid != 0 || peer.pid <= 1 || !alive(manager_fd)) return false;
    // The manager's original pidfd remains authoritative even if this package
    // transaction also updates APT's on-disk executable. Do not reidentify it by
    // the pathname of that now-unlinked image or by a caller-supplied PID.
    Descriptor hook_fd(process_handle(peer.pid));
    pid_t parent = parent_of(peer.pid);
    Descriptor parent_fd(process_handle(parent));
    auto manager_or_fork = [&](pid_t process) {
        if (process == manager) return alive(manager_fd);
        // APT's Post-Invoke-Success RunScripts forks before system(). Admit exactly
        // that live direct child with the original manager's executable inode.
        Descriptor process_fd(process_handle(process));
        Descriptor image(open(("/proc/" + std::to_string(process) + "/exe").c_str(), O_RDONLY | O_CLOEXEC));
        struct stat value{};
        return image.value >= 3 && !fstat(image.value, &value) &&
            value.st_dev == manager_image.st_dev && value.st_ino == manager_image.st_ino &&
            parent_of(process) == manager && alive(process_fd.value) && alive(manager_fd);
    };
    bool attached = manager_or_fork(parent) ||
        (image_is(parent, fs::canonical("/bin/sh")) && manager_or_fork(parent_of(parent)));
    return attached && alive(manager_fd) && alive(hook_fd.value) && alive(parent_fd.value) &&
        parent_of(peer.pid) == parent;
}

void isolated_child(int ready, int manager) {
    require(ready >= 3 && manager >= 3 && ready != manager && setsid() >= 0,
        "APT bridge could not isolate its process");
    signal(SIGPIPE, SIG_IGN);
    struct sigaction action{};
    action.sa_handler = SIG_DFL;
    sigemptyset(&action.sa_mask);
    require(!sigaction(SIGCHLD, &action, nullptr), "APT bridge cannot retain native children");
    Descriptor empty(open("/dev/null", O_RDWR | O_CLOEXEC));
    require(empty.value >= 3, "APT bridge standard streams are unavailable");
    for (int fd = 0; fd < 3; fd++) require(dup2(empty.value, fd) == fd, "APT bridge stream isolation failed");
    int first = std::min(ready, manager), last = std::max(ready, manager);
    if (first > 3) require(!syscall(SYS_close_range, 3U, static_cast<unsigned>(first - 1), 0),
        "APT bridge descriptor isolation failed");
    if (last > first + 1) require(!syscall(SYS_close_range, static_cast<unsigned>(first + 1),
        static_cast<unsigned>(last - 1), 0), "APT bridge descriptor isolation failed");
    require(!syscall(SYS_close_range, static_cast<unsigned>(last + 1), UINT_MAX, 0),
        "APT bridge descriptor isolation failed");
}

void await_previous_bridge(const fs::path &candidate, int manager_fd) {
    Descriptor directory(control_directory(candidate));
    struct stat entry{};
    if (fstatat(directory.value, "apt.sock", &entry, AT_SYMLINK_NOFOLLOW)) {
        require(errno == ENOENT, "Previous APT bridge could not be inspected");
        return;
    }
    require(S_ISSOCK(entry.st_mode) && entry.st_uid == 0 && (entry.st_mode & 07777) == 0600,
        "Previous APT rendezvous is not protected");
    Descriptor probe(socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0));
    const auto endpoint = address(directory.value);
    require(probe.value >= 3, "Previous APT bridge could not be observed");
    if (connect(probe.value, reinterpret_cast<const sockaddr *>(&endpoint), sizeof(endpoint))) {
        require(errno == ECONNREFUSED || errno == ENOENT, "Previous APT rendezvous is still busy");
        return;  // No live socket; stale-path removal follows exclusive restoration.
    }
    ucred peer{};
    socklen_t size = sizeof(peer);
    require(!getsockopt(probe.value, SOL_SOCKET, SO_PEERCRED, &peer, &size) && size == sizeof(peer) &&
        peer.uid == 0 && peer.pid > 1 && peer.pid != getpid(), "Previous APT peer is invalid");
    Descriptor previous(static_cast<int>(syscall(SYS_pidfd_open, peer.pid, 0)));
    if (previous.value < 0 && errno == ESRCH) return;
    require(previous.value >= 3, "Previous APT bridge identity could not be observed");
    close(probe.value); probe.value = -1;
    // Closing after a failed manager is asynchronous. Observe this actual peer,
    // without a phase command or signal, before attempting the original restore.
    // This is only a wait: native custody is still independently reacquired below.
    pollfd events[]{{previous.value, POLLIN, 0}, {manager_fd, POLLIN, 0}};
    const auto until = milliseconds() + 5000;
    while (alive(previous.value)) {
        auto left = until - milliseconds();
        require(left > 0 && alive(manager_fd), "Previous APT bridge is still closing or its new manager exited");
        int result = poll(events, 2, static_cast<int>(left));
        if (result < 0 && errno == EINTR) continue;
        require(result > 0 && !(events[1].revents), "Previous APT bridge did not close within its observation budget");
    }
}

void bind_listener(int listener, int directory, const sockaddr_un &endpoint, bool restoring) {
    const auto until = milliseconds() + 5000;
    for (;;) {
        if (!bind(listener, reinterpret_cast<const sockaddr *>(&endpoint), sizeof(endpoint))) return;
        require(restoring && errno == EADDRINUSE, "APT update rendezvous could not be created");
        struct stat before{}, after{};
        if (fstatat(directory, "apt.sock", &before, AT_SYMLINK_NOFOLLOW)) {
            require(errno == ENOENT && milliseconds() < until, "APT retained rendezvous changed");
            continue;
        }
        require(S_ISSOCK(before.st_mode) && before.st_uid == 0 && (before.st_mode & 07777) == 0600,
            "APT retained rendezvous is not protected");
        Descriptor probe(socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0));
        require(probe.value >= 3, "APT retained rendezvous could not be observed");
        int connected = connect(probe.value, reinterpret_cast<const sockaddr *>(&endpoint), sizeof(endpoint));
        if (connected && errno == ECONNREFUSED) {
            // A reboot/crash can leave the pathname after its socket is gone.
            // Exclusive native custody has already been restored. Remove only
            // this same root-owned, unserved socket; never detach a live peer.
            require(!fstatat(directory, "apt.sock", &after, AT_SYMLINK_NOFOLLOW) &&
                before.st_dev == after.st_dev && before.st_ino == after.st_ino &&
                !unlinkat(directory, "apt.sock", 0), "APT stale rendezvous changed during cleanup");
            continue;
        }
        if (connected && errno == ENOENT) continue;
        require(!connected || errno == EAGAIN, "APT retained rendezvous could not be observed");
        require(milliseconds() < until, "Previous APT bridge is still closing; retry after it finishes");
        // The old bridge may still be closing its own helper after releasing
        // the native lease. This observation performs no update phase or signal.
        poll(nullptr, 0, 20);
    }
}

void serve(int &ready, char &failure_phase, pid_t manager, int manager_fd, const struct stat &manager_image, const fs::path &application,
    const fs::path &candidate, const std::string &id, const std::string &sha256,
    const std::optional<package_linux::PendingPackageUpdate> &pending, const std::optional<RemovedPackage> &removing) {
    if (removing) {
        failure_phase = 'D';
        RemovalSession::prepare_directory(application);
    }
    if (pending || removing) {
        failure_phase = 'W';
        await_previous_bridge(candidate, manager_fd);
    }
    failure_phase = pending ? 'R' : 'P';
    struct Session {
        std::unique_ptr<ManagerSession> update;
        std::unique_ptr<RemovalSession> removal;
        void inspect_hold() { if (removal) removal->inspect_hold(); else update->inspect_hold(); }
        void complete() { if (removal) removal->complete(); else update->complete(); }
        void close() { update.reset(); removal.reset(); }
    } session;
    if (removing) session.removal = std::make_unique<RemovalSession>(application, *removing, id);
    else session.update = pending ? ManagerSession::restore(application, *pending, "apt") :
        ManagerSession::prepare(application, candidate, "apt", id, sha256);
    require(alive(manager_fd), "APT manager exited during preparation");
    failure_phase = 'D';
    Descriptor directory(control_directory(candidate));
    Descriptor listener(socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0));
    auto endpoint = address(directory.value);
    failure_phase = 'S';
    require(listener.value >= 3, "APT update listener is unavailable");
    bind_listener(listener.value, directory.value, endpoint, pending.has_value() || removing.has_value());
    require(!fchmodat(directory.value, "apt.sock", 0600, 0) && !listen(listener.value, 4),
        "APT update rendezvous is unavailable");
    struct SocketEntry {
        int directory;
        Session &session;
        ~SocketEntry() { session.close(); unlinkat(directory, "apt.sock", 0); }
    } entry{directory.value, session};
    // No immutable receipt claims readiness: this live session and all its
    // owner handles remain present throughout unpack/configure.
    failure_phase = 'H';
    session.inspect_hold();
    char accepted = '1';
    transfer(ready, &accepted, 1, true, milliseconds() + 10000);
    close(ready); ready = -1;
    long long next_inspection = milliseconds() + 20000;
    while (alive(manager_fd)) {
        long long now = milliseconds();
        if (now >= next_inspection) {
            session.inspect_hold();
            next_inspection = milliseconds() + 20000;
        }
        pollfd events[]{{manager_fd, POLLIN, 0}, {listener.value, POLLIN, 0}};
        int result = poll(events, 2, 1000);
        if (result < 0 && errno == EINTR) continue;
        require(result >= 0, "APT bridge could not observe its manager");
        if (events[0].revents) return;  // EOF cleanup retains all uncertain holds.
        if (!(events[1].revents & POLLIN)) continue;
        Descriptor peer(accept4(listener.value, nullptr, nullptr, SOCK_CLOEXEC | SOCK_NONBLOCK));
        if (peer.value < 0) continue;
        bool admitted = false;
        try {
            char command[9]{};
            ucred credentials{};
            socklen_t size = sizeof(credentials);
            if (!getsockopt(peer.value, SOL_SOCKET, SO_PEERCRED, &credentials, &size) &&
                size == sizeof(credentials) && credentials.uid == 0) {
                transfer(peer.value, command, sizeof(command), false, milliseconds() + 5000);
                if (!std::memcmp(command, "inspect?\n", sizeof(command))) {
                    bool belongs = false;
                    try { belongs = same_manager(peer.value, manager, manager_fd, manager_image); }
                    catch (const std::exception &) { /* A foreign process is not this manager. */ }
                    char response = belongs ? '1' : '0';
                    transfer(peer.value, &response, 1, true, milliseconds() + 5000);
                    continue;
                }
                admitted = !std::memcmp(command, "complete\n", sizeof(command)) &&
                    same_manager(peer.value, manager, manager_fd, manager_image);
            }
        } catch (const std::exception &) { /* Invalid/disconnected peers grant no phase. */ }
        if (!admitted) continue;
        session.complete();  // Never resend after any uncertain outcome.
        char completed[] = "completed\n";
        transfer(peer.value, completed, sizeof(completed) - 1, true, milliseconds() + 10000);
        return;
    }
}

void begin(const fs::path &application, const fs::path &candidate,
    const std::string &id, const std::string &sha256,
    const std::optional<package_linux::PendingPackageUpdate> &pending,
    const std::optional<RemovedPackage> &removing = {}) {
    root();
    struct sigaction disposition{};
    require(!sigaction(SIGCHLD, nullptr, &disposition) && disposition.sa_handler == SIG_DFL &&
        !(disposition.sa_flags & SA_NOCLDWAIT), "APT hook cannot retain its native child identity");
    const pid_t manager = manager_of(getpid());
    Descriptor manager_fd(process_handle(manager));
    Descriptor image(open(("/proc/" + std::to_string(manager) + "/exe").c_str(), O_RDONLY | O_CLOEXEC));
    struct stat manager_image{};
    require(image.value >= 3 && !fstat(image.value, &manager_image), "APT manager image is unavailable");
    require(manager == manager_of(getpid()) && alive(manager_fd.value), "APT manager changed before preparation");
    int pair[2];
    require(!socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, pair), "APT preparation channel is unavailable");
    Descriptor parent(pair[0]), child(pair[1]);
    pid_t pid = fork();
    require(pid >= 0, "APT bridge could not start");
    if (!pid) {
        int ready = child.value;
        char failure_phase = 'I';
        try {
            isolated_child(child.value, manager_fd.value);
            serve(ready, failure_phase, manager, manager_fd.value, manager_image, application, candidate, id, sha256, pending, removing);
            _exit(0);
        } catch (const std::exception &) {
            // A fixed phase code preserves actionable failure evidence without
            // propagating private owner diagnostics or native configuration.
            if (ready >= 3) send(ready, &failure_phase, 1, MSG_NOSIGNAL);
            _exit(75);
        }
    }
    close(child.value); child.value = -1;
    try {
        char accepted = 0;
        transfer(parent.value, &accepted, 1, false, milliseconds() + 390000);
        if (accepted != '1') {
            switch (accepted) {
                case 'W': throw std::runtime_error("Previous APT bridge is still closing; retry after it finishes");
                case 'R': throw std::runtime_error("APT could not restore the retained native coordinator");
                case 'P': throw std::runtime_error("APT could not prepare all registered instance owners");
                case 'D': throw std::runtime_error("APT retained update control is unavailable");
                case 'S': throw std::runtime_error("APT retained update rendezvous is unavailable");
                case 'H': throw std::runtime_error("APT could not confirm retained instance custody");
                default: throw std::runtime_error("APT native bridge could not initialize");
            }
        }
        require(manager == manager_of(getpid()) && alive(manager_fd.value),
            "APT update preparation could not be confirmed");
    } catch (...) {
        // Only this unreaped temporary child, never an existing service. Closing
        // its stream also closes the native coordinator's stream and leaves holds.
        kill(pid, SIGTERM);
        while (waitpid(pid, nullptr, 0) < 0 && errno == EINTR) {}
        throw;
    }
}
}

void prepare(const fs::path &application, const fs::path &candidate,
    const std::string &id, const std::string &sha256) {
    begin(application, candidate, id, sha256, {});
}

void restore(const fs::path &application, const package_linux::PendingPackageUpdate &pending) {
    begin(application, pending.candidate, pending.update_id, pending.candidate_sha256, pending);
}

void prepare_removal(const fs::path &application, const RemovedPackage &package, const std::string &operation) {
    begin(application, RemovalSession::control_target(application), operation, {}, {}, package);
}

void complete_removal(const fs::path &application) {
    const auto target = RemovalSession::control_target(application);
    if (owns(target)) complete(target);
}

bool owns(const fs::path &candidate) {
    root();
    const auto path = candidate.parent_path() / "control" / "apt.sock";
    struct stat value{};
    if (lstat(path.c_str(), &value) && errno == ENOENT) return false;
    Descriptor directory(control_directory(candidate));
    require(!fstatat(directory.value, "apt.sock", &value, AT_SYMLINK_NOFOLLOW) &&
        S_ISSOCK(value.st_mode) && value.st_uid == 0 && (value.st_mode & 07777) == 0600,
        "APT update rendezvous is invalid");
    Descriptor channel(socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0));
    auto endpoint = address(directory.value);
    require(channel.value >= 3, "APT observation channel is unavailable");
    if (connect(channel.value, reinterpret_cast<sockaddr *>(&endpoint), sizeof(endpoint))) {
        if (errno == ECONNREFUSED || errno == ENOENT) return false;
        throw std::runtime_error("APT update observation could not connect");
    }
    ucred peer{};
    socklen_t size = sizeof(peer);
    require(!getsockopt(channel.value, SOL_SOCKET, SO_PEERCRED, &peer, &size) && size == sizeof(peer) && peer.uid == 0,
        "APT update observation peer is not its installation owner");
    char command[] = "inspect?\n", response{};
    auto deadline = milliseconds() + 5000;
    transfer(channel.value, command, sizeof(command) - 1, true, deadline);
#if defined(__x86_64__) && defined(BRANE_PACKAGE_NAME) && defined(BRANE_APT_DISTRIBUTION)
    // Before accepting this probe, the bridge may spend 10s sending a hold check and 130s awaiting its reply.
    if constexpr (std::string_view{BRANE_PACKAGE_NAME} == "branespace" &&
        (std::string_view{BRANE_APT_DISTRIBUTION} == "ubuntu/24.04" ||
         std::string_view{BRANE_APT_DISTRIBUTION} == "ubuntu/26.04"))
        deadline = milliseconds() + 145000;
#endif
    transfer(channel.value, &response, 1, false, deadline);
    require(response == '0' || response == '1', "APT update observation is invalid");
    return response == '1';
}

void complete(const fs::path &candidate) {
    root();
    Descriptor directory(control_directory(candidate));
    struct stat value{};
    require(!fstatat(directory.value, "apt.sock", &value, AT_SYMLINK_NOFOLLOW) &&
        S_ISSOCK(value.st_mode) && value.st_uid == 0 && (value.st_mode & 07777) == 0600,
        "APT live update is unavailable; inspect retained recovery state");
    Descriptor channel(socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0));
    auto endpoint = address(directory.value);
    require(channel.value >= 3 && !connect(channel.value, reinterpret_cast<sockaddr *>(&endpoint), sizeof(endpoint)),
        "APT live update disconnected; inspect retained recovery state");
    ucred peer{};
    socklen_t size = sizeof(peer);
    require(!getsockopt(channel.value, SOL_SOCKET, SO_PEERCRED, &peer, &size) && size == sizeof(peer) && peer.uid == 0,
        "APT update peer is not the native installation owner");
    char command[] = "complete\n", response[10]{};
    transfer(channel.value, command, sizeof(command) - 1, true, milliseconds() + 10000);
    transfer(channel.value, response, sizeof(response), false, milliseconds() + 270000);
    require(!std::memcmp(response, "completed\n", sizeof(response)),
        "APT update completion was not confirmed; inspect retained recovery state");
}
}
