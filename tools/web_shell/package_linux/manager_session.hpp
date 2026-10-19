#ifndef BRANESPACE_PACKAGE_MANAGER_SESSION_HPP
#define BRANESPACE_PACKAGE_MANAGER_SESSION_HPP
#include <filesystem>
#include <memory>
#include <string>
#include <sys/types.h>

namespace branespace::package_linux {

// Retained native-manager connection, never a private instance-data reader.
// Caller authenticates/stages exact package bytes before preparing an update.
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
    ~ManagerSession();
    ManagerSession(const ManagerSession &) = delete;
    ManagerSession &operator=(const ManagerSession &) = delete;
    void complete();
private:
    ManagerSession() = default;
    pid_t parent{-1}, process{-1};
    int channel{-1};
    bool held{false};
    void begin(const std::filesystem::path &, const std::filesystem::path &,
        const std::string &, const std::string &, const std::string &);
    void bytes(char *, std::size_t, bool, long long);
    void reply(const char *);
    void step(const char *, const char *);
    bool close() noexcept;
};
}
#endif
