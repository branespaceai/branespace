// Disposable libdnf5 interface and native-coordinator integration fixture.
// This plugin is never installed or enabled by a Branespace package.
#include <libdnf5/base/transaction.hpp>
#include <libdnf5/base/transaction_package.hpp>
#include <libdnf5/plugin/iplugin.hpp>
#include <libdnf5/rpm/package.hpp>
#include <libdnf5/transaction/transaction_item_action.hpp>
#include <filesystem>
#include <fstream>
#include <memory>
#include <stdexcept>
#include <vector>
#include <cerrno>
#include <csignal>
#include <fcntl.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#ifdef BRANE_STAGE_RPM
#include "../../../tools/web_shell/package_linux/rpm_stage.hpp"
#endif

namespace {
const std::filesystem::path root{FIXTURE_ROOT};
const char *const attributes[] = {nullptr};
std::exception_ptr last_exception;

struct Rejected : std::runtime_error, libdnf5::plugin::StopRequest {
    explicit Rejected(const char *message) : std::runtime_error(message) {}
};

long long milliseconds() {
    timespec value{};
    if (clock_gettime(CLOCK_MONOTONIC, &value)) return -1;
    return static_cast<long long>(value.tv_sec) * 1000 + value.tv_nsec / 1000000;
}

// The test prepares these exact public arguments and a private native helper.
// DNF retains this connection across pre/post; no private instance is opened here.
class NativeUpdate final {
    pid_t process{-1};
    int input{-1}, output{-1};

    void bytes(int descriptor, char *data, size_t size, bool writing) {
        const auto start = milliseconds();
        if (start < 0) throw Rejected("Fixture clock unavailable");
        const auto deadline = start + 130000;
        while (size) {
            const auto now = milliseconds();
            if (now < 0 || now >= deadline) throw Rejected("Native coordinator timed out");
            pollfd stream{descriptor, static_cast<short>(writing ? POLLOUT : POLLIN), 0};
            int ready = poll(&stream, 1, static_cast<int>(deadline - now));
            if (ready < 0 && errno == EINTR) continue;
            if (ready <= 0) throw Rejected("Native coordinator stream unavailable");
            ssize_t count = writing ? send(descriptor, data, size, MSG_NOSIGNAL) : read(descriptor, data, size);
            if (count < 0 && (errno == EINTR || errno == EAGAIN)) continue;
            if (count <= 0) throw Rejected("Native coordinator disconnected");
            data += count; size -= static_cast<size_t>(count);
        }
    }

    void reply(const std::string &expected) {
        std::string line;
        char value;
        while (line.size() < 32) {
            bytes(output, &value, 1, false);
            if (value == '\n') break;
            line += value;
        }
        std::ofstream report(root / "native-phases", std::ios::app);
        report << line << '\n'; report.close();
        if (!report || line != expected) throw Rejected("Native coordinator postponed the fixture update");
    }

public:
    NativeUpdate() = default;
    NativeUpdate(const NativeUpdate &) = delete;
    NativeUpdate &operator=(const NativeUpdate &) = delete;
    ~NativeUpdate() { close(); }

    void begin(const std::string &candidate = "", const std::string &digest = "") {
        std::ifstream request(root / "transaction-arguments");
        std::vector<std::string> arguments;
        std::string value;
        while (std::getline(request, value)) arguments.push_back(value);
        if (arguments.size() != 8 || arguments[1] != "--branespace-package-transaction")
            throw Rejected("Unexpected native fixture request");
        if (!candidate.empty()) {
            if (arguments[7] != digest) throw Rejected("Staged bytes differ from the fixture selection");
            arguments[3] = candidate;
        }
        std::vector<char *> argv;
        for (auto &argument : arguments) argv.push_back(argument.data());
        argv.push_back(nullptr);
        int channel[2]{-1, -1};
        if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, channel))
            throw Rejected("Native fixture socket unavailable");
        process = fork();
        if (process == 0) {
            if (setpgid(0, 0) || dup2(channel[1], 0) != 0 || dup2(channel[1], 1) != 1) _exit(75);
            ::close(channel[0]); ::close(channel[1]);
            execv(argv[0], argv.data());
            _exit(75);
        }
        ::close(channel[1]);
        input = channel[0]; output = fcntl(input, F_DUPFD_CLOEXEC, 3);
        if (process < 0) throw Rejected("Native fixture process unavailable");
        if (output < 0) throw Rejected("Native fixture output unavailable");
        for (int fd : {input, output}) {
            int flags = fcntl(fd, F_GETFL);
            if (flags < 0 || fcntl(fd, F_SETFL, flags | O_NONBLOCK))
                throw Rejected("Native fixture stream setup failed");
        }
        reply("1 1");
        step("prepare", "1 2");
        step("stop", "1 3");
    }

    void step(const std::string &operation, const std::string &expected) {
        auto command = operation + '\n';
        bytes(input, command.data(), command.size(), true);
        reply(expected);
    }

    void complete() {
        step("publish", "1 4");
        step("finish", "1 5");
        auto command = std::string("close\n");
        bytes(input, command.data(), command.size(), true);
        if (!close()) throw Rejected("Native fixture completion was not confirmed");
    }

    bool close() noexcept {
        for (int fd : {input, output}) if (fd >= 0) ::close(fd);
        input = output = -1;
        if (process <= 0) return true;
        const auto deadline = milliseconds() + 40000;
        int status = 0;
        while (true) {
            pid_t result = waitpid(process, &status, WNOHANG);
            if (result == process) { process = -1; return WIFEXITED(status) && WEXITSTATUS(status) == 0; }
            if (result < 0 && errno != EINTR) { process = -1; return false; }
            if (milliseconds() < 0 || milliseconds() >= deadline) break;
            timespec delay{0, 10000000}; nanosleep(&delay, nullptr);
        }
        // This is only our temporary root coordinator. Its existing native
        // participant shutdown rules retain interrupted private/file progress.
        kill(-process, SIGKILL); kill(process, SIGKILL);
        while (waitpid(process, &status, 0) < 0 && errno == EINTR) {}
        process = -1;
        return false;
    }
};

class Inspection final : public libdnf5::plugin::IPlugin {
    std::unique_ptr<NativeUpdate> update;
    std::filesystem::path application{"/opt/branespace-hook-test"};
public:
    using IPlugin::IPlugin;
    libdnf5::PluginAPIVersion get_api_version() const noexcept override { return {2, 0}; }
    const char *get_name() const noexcept override { return "brane_fixture"; }
    libdnf5::plugin::Version get_version() const noexcept override { return {0, 0, 1}; }
    const char *const *get_attributes() const noexcept override { return attributes; }
    const char *get_attribute(const char *) const noexcept override { return nullptr; }

    void pre_transaction(const libdnf5::base::Transaction &transaction) override {
        bool inbound = false, found = false;
        const bool coordinated = std::filesystem::exists(root / "transaction-arguments");
        std::string selected_package = "branespace-hook-test", candidate_path, candidate_digest;
        if (coordinated) {
            std::ifstream selected(root / "installed-application");
            std::string path;
            std::getline(selected, path);
            if (!selected || path.empty()) throw Rejected("Missing fixture application");
            application = path;
            std::ifstream name(root / "package-name");
            std::getline(name, selected_package);
            if (!name) throw Rejected("Missing fixture package");
        }
        std::ifstream installed(application / "version");
        std::string before;
        installed >> before;
        std::ofstream observed(root / "observed");
        observed << before << '\n';
        for (const auto &item : transaction.get_transaction_packages()) {
            const auto package = item.get_package();
            if (package.get_name() != selected_package) continue;
            found = true;
            if (libdnf5::transaction::transaction_item_action_is_inbound(item.get_action())) {
                if (inbound || before != "1" || package.get_version() != "2")
                    throw Rejected("Unexpected fixture upgrade");
                inbound = true;
                const auto path = package.get_package_path();
                observed << path << '\n';
                std::ifstream candidate(path, std::ios::binary);
                std::ofstream copy(root / "candidate-copy", std::ios::binary);
                if (!candidate || !copy) throw Rejected("Missing fixture candidate");
                copy << candidate.rdbuf();
                copy.flush();
                if (!copy) throw Rejected("Unreadable fixture candidate");
#ifdef BRANE_STAGE_RPM
                if (coordinated) {
                    auto checksum = package.get_checksum();
                    if (checksum.get_type() != libdnf5::rpm::Checksum::Type::SHA256)
                        throw Rejected("Fixture requires DNF's full SHA-256 package digest");
                    std::ifstream request(root / "transaction-arguments");
                    std::string id;
                    for (int i = 0; i <= 5; i++) std::getline(request, id);
                    if (!request || id.size() != 36) throw Rejected("Missing fixture transaction identity");
                    auto staged = branespace::package_linux::stage_rpm({
                        path, root / ("candidate-" + id), checksum.get_checksum(), package.get_name(),
                        package.get_version(), package.get_release(), package.get_arch(),
                        static_cast<std::uint32_t>(std::stoul(package.get_epoch()))});
                    candidate_path = staged.application;
                    candidate_digest = staged.application_sha256;
                    std::ofstream selected(root / "staged-application");
                    selected << candidate_path << '\n';
                }
#endif
            }
        }
        observed.close();
        if (!found || (!inbound && before != "2")) throw Rejected("Unexpected fixture removal");
        if (std::filesystem::exists(root / "reject")) throw Rejected("Fixture rejects before mutation");
        if (coordinated) {
            if (!inbound) throw Rejected("Coordinated fixture does not implement removal");
            update = std::make_unique<NativeUpdate>();
            update->begin(candidate_path, candidate_digest);
        }
        std::ofstream ready(root / (inbound ? "prepared" : "removal-prepared"));
        ready << "ready\n";
        if (!ready) throw Rejected("Cannot record fixture preparation");
    }

    void post_transaction(const libdnf5::base::Transaction &) override {
        if (update) update->complete();
        std::ofstream report(root / "after");
        std::ifstream installed(application / "version");
        std::string value;
        if (installed >> value) report << value;
        else report << "absent";
    }

    void finish() noexcept override { update.reset(); }
};
}  // namespace

libdnf5::PluginAPIVersion libdnf_plugin_get_api_version() { return {2, 0}; }
const char *libdnf_plugin_get_name() { return "brane_fixture"; }
libdnf5::plugin::Version libdnf_plugin_get_version() { return {0, 0, 1}; }
libdnf5::plugin::IPlugin *libdnf_plugin_new_instance(
    libdnf5::LibraryVersion, libdnf5::plugin::IPluginData &data, libdnf5::ConfigParser &) {
    try { return new Inspection(data); }
    catch (...) { last_exception = std::current_exception(); return nullptr; }
}
void libdnf_plugin_delete_instance(libdnf5::plugin::IPlugin *value) { delete value; }
std::exception_ptr *libdnf_plugin_get_last_exception() { return &last_exception; }
