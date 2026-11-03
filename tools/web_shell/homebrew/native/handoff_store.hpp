#ifndef BRANESPACE_HOMEBREW_HANDOFF_STORE_HPP
#define BRANESPACE_HOMEBREW_HANDOFF_STORE_HPP
#include <filesystem>
#include <string>
#include <stdexcept>
#include <vector>
extern "C" {
#include "../../package_linux/consumer_registry.h"
}

namespace branespace::homebrew {
namespace fs = std::filesystem;
struct Error : std::runtime_error { explicit Error(const char *text) : std::runtime_error(text) {} };
struct RejectedWithRestoration : Error {
    RejectedWithRestoration() : Error("The update was rejected. The previous release and service selections were restored") {}
};
void require(bool, const char *);
bool identifier(const std::string &);
bool digest(const std::string &);
bool has_entry(const fs::path &);
std::string read(const fs::path &, size_t maximum = 4096);
void write(const fs::path &, const std::string &, bool replace = false);
void flush(const fs::path &);
std::vector<std::string> lines(const std::string &);
std::string hash(const std::string &);

struct Store {
    fs::path application, base, path;
    int lease = -1;
    explicit Store(const fs::path &);
    ~Store();
    Store(const Store &) = delete;
    Store &operator=(const Store &) = delete;
    std::string active() const;
    void select(const std::string &);
    void create(const std::string &);
    void phase(const std::string &);
    std::string phase() const;
    void finish(const std::string &);
};

struct Intent {
    std::string operation, previous, prior_candidate, manager, temporary, inventory_sha256;
    std::vector<brane_package_consumer> records;
    std::string encode() const;
    static Intent decode(const std::string &);
    std::string guard(const fs::path &) const;
};
}
#endif
