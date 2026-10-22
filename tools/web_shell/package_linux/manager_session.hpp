#ifndef BRANESPACE_PACKAGE_MANAGER_SESSION_HPP
#define BRANESPACE_PACKAGE_MANAGER_SESSION_HPP
#include <filesystem>
#include <memory>
#include <optional>
#include <string>
#include <sys/types.h>

namespace branespace::package_linux {

struct PendingPackageUpdate {
    std::filesystem::path candidate;
    std::string update_id, previous_sha256, candidate_sha256;
};

// Retained native-manager connection, never a private instance-data reader.
// Caller authenticates/stages exact package bytes before preparing an update.
// macOS admits only the single-threaded root Homebrew vendor installer; Linux
// admits its existing APT/DNF manager. This client does not authenticate downloads.
// One session covers inspection through replacement and completion; destruction
// disconnects its own helper and preserves any uncertain native/private holds.
class ManagerSession final {
public:
    static std::unique_ptr<ManagerSession> prepare(
        const std::filesystem::path &application,
        const std::filesystem::path &candidate,
        const std::string &owner,
        const std::string &update_id,
        const std::string &candidate_sha256);
    // Observation only; the coordinator independently validates the original
    // journal, current public inventory and pending guard before restoration.
    static std::optional<PendingPackageUpdate> pending(
        const std::filesystem::path &application,
        const std::filesystem::path &candidates, const std::string &owner);
    static std::unique_ptr<ManagerSession> restore(
        const std::filesystem::path &application,
        const PendingPackageUpdate &, const std::string &owner);
    ~ManagerSession();
    ManagerSession(const ManagerSession &) = delete;
    ManagerSession &operator=(const ManagerSession &) = delete;
    void inspect_hold();
    void complete();
private:
    ManagerSession() = default;
    pid_t parent{-1}, process{-1};
    int channel{-1};
    bool held{false};
    bool restoring{false};
    void begin(const std::filesystem::path &, const std::filesystem::path &,
        const std::string &, const std::string &, const std::string &,
        const PendingPackageUpdate * = nullptr);
    void bytes(char *, std::size_t, bool, long long);
    void reply(const char *, bool backup = false);
    void step(const char *, const char *);
    bool close() noexcept;
};
}
#endif
