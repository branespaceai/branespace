#include "handoff_store.hpp"
extern "C" {
#include "../../package_retirement/recovery_files.h"
#include "../../linux/sha256.h"
}
#include <cerrno>
#include <algorithm>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <stdexcept>
#include <sys/file.h>
#include <unistd.h>

namespace branespace::homebrew {
void require(bool value, const char *message) { if (!value) throw Error(message); }
bool identifier(const std::string &value) {
    if (value.size() != 36) return false;
    for (size_t i = 0; i < value.size(); i++) {
        if (i == 8 || i == 13 || i == 18 || i == 23) { if (value[i] != '-') return false; }
        else if ((value[i] < '0' || value[i] > '9') && (value[i] < 'a' || value[i] > 'f')) return false;
    }
    return true;
}
bool digest(const std::string &value) {
    return value.size() == 64 && value.find_first_not_of("0123456789abcdef") == std::string::npos;
}
bool has_entry(const fs::path &path) {
    struct stat info{};
    if (!lstat(path.c_str(), &info)) return true;
    require(errno == ENOENT, "Handoff path cannot be inspected");
    return false;
}
std::string read(const fs::path &path, size_t maximum) {
    std::vector<char> value(maximum + 1);
    require(branespace_removal_read(path.c_str(), 0600, value.data(), value.size()), "Handoff record is unavailable");
    return value.data();
}
void flush(const fs::path &path) {
    int fd = open(path.c_str(), O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    require(fd >= 0, "Handoff durability is unavailable");
    int result = fsync(fd) || fcntl(fd, F_FULLFSYNC);
    close(fd);
    require(!result, "Handoff durability was not confirmed");
}
void write(const fs::path &path, const std::string &value, bool replace) {
    require(branespace_removal_root_path(path.parent_path().c_str()), "Handoff parent is not protected");
    if (has_entry(path)) {
        require(replace, "Handoff record already exists");
        (void)read(path, 2 * 1024 * 1024);
    }
    auto temporary = path.string() + ".pending";
    int fd = open(temporary.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    require(fd >= 0, "Handoff publication is already pending");
    bool ok = !fchmod(fd, 0600);
    size_t offset = 0;
    while (ok && offset < value.size()) {
        ssize_t count = ::write(fd, value.data() + offset, value.size() - offset);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) { ok = false; break; }
        offset += static_cast<size_t>(count);
    }
    ok = ok && !fsync(fd) && !fcntl(fd, F_FULLFSYNC);
    close(fd);
    require(ok, "Handoff record was not flushed");
    require(!(replace ? rename(temporary.c_str(), path.c_str()) :
        renamex_np(temporary.c_str(), path.c_str(), RENAME_EXCL)), "Handoff record could not be published");
    flush(path.parent_path());
}
std::vector<std::string> lines(const std::string &value) {
    require(!value.empty() && value.back() == '\n' && value.find('\0') == std::string::npos, "Invalid handoff encoding");
    std::vector<std::string> result;
    size_t start = 0;
    for (size_t end; (end = value.find('\n', start)) != std::string::npos; start = end + 1) {
        auto item = value.substr(start, end - start);
        require(!item.empty() && item.find_first_of("\r\t") == std::string::npos, "Invalid handoff field");
        result.push_back(item);
    }
    return result;
}
std::string hash(const std::string &value) {
    brane_sha256 state; char result[65];
    brane_sha256_init(&state); brane_sha256_update(&state, value.data(), value.size()); brane_sha256_hex(&state, result);
    return result;
}
Store::Store(const fs::path &app) : application(app) {
    require(app.is_absolute() && app.lexically_normal() == app &&
        (app.filename() == "Branespace.app" || app.filename() == "Branespace-rd.app") &&
        branespace_removal_root_path(app.parent_path().c_str()), "Invalid Homebrew application path");
    base = app.parent_path() / ("." + app.filename().string() + ".branespace-homebrew");
    int created = !mkdir(base.c_str(), 0755);
    require(created || errno == EEXIST, "Handoff directory cannot be created");
    if (created) require(!chmod(base.c_str(), 0755), "Handoff recovery directory is unavailable");
    require(branespace_removal_root_path(base.c_str()), "Handoff directory is not protected");
    auto lock = base / "lock";
    lease = open(lock.c_str(), O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0600);
    struct stat info{};
    if (lease < 0 || fstat(lease, &info) || !S_ISREG(info.st_mode) || info.st_uid ||
        info.st_nlink != 1 || (info.st_mode & 07777) != 0600 || flock(lease, LOCK_EX | LOCK_NB)) {
        if (lease >= 0) close(lease);
        lease = -1;
        throw Error("Another Homebrew lifecycle operation is active");
    }
}
Store::~Store() { if (lease >= 0) close(lease); }
std::string Store::active() const {
    if (!has_entry(base / "active")) return {};
    auto value = lines(read(base / "active"));
    require(value.size() == 1 && identifier(value[0]), "Invalid active handoff");
    return value[0];
}
void Store::select(const std::string &operation) {
    require(identifier(operation) && active() == operation, "Handoff is not active");
    path = base / operation;
    require(branespace_removal_root_path(path.c_str()), "Handoff directory changed");
}
void Store::create(const std::string &operation) {
    require(active().empty() && identifier(operation), "Earlier Homebrew operation needs repair");
    path = base / operation;
    require(!mkdir(path.c_str(), 0755), "Handoff operation already exists");
    require(!chmod(path.c_str(), 0755), "Handoff recovery directory is unavailable");
    flush(base);
    write(base / "active", operation + '\n');
}
std::string Store::phase() const {
    auto value = lines(read(path / "phase"));
    require(value.size() == 1, "Invalid handoff phase");
    const std::vector<std::string> phases{"captured", "detaching", "detached", "binding", "preparing",
        "replacing", "admitting", "finishing", "completed", "restored", "retired", "cancelled"};
    require(std::find(phases.begin(), phases.end(), value[0]) != phases.end(), "Unknown handoff phase");
    return value[0];
}
void Store::phase(const std::string &value) { write(path / "phase", value + '\n', has_entry(path / "phase")); }
void Store::finish(const std::string &value) {
    require(value == "completed" || value == "restored" || value == "retired" || value == "cancelled", "Invalid terminal handoff");
    phase(value);
    require(!unlink((base / "active").c_str()), "Handoff completion remains pending");
    flush(base);
}
std::string Intent::encode() const {
    std::string value = "branespace.homebrew_handoff.v1\n" + operation + '\n' + previous + '\n' + prior_candidate + '\n' +
        manager + '\n' + temporary + '\n' + inventory_sha256 + '\n';
    for (const auto &record : records) {
        char raw[BRANE_CONSUMER_RECORD_LIMIT];
        int size = branespace_consumer_record_encode(&record, raw);
        require(size > 0, "Invalid public handoff record");
        value.append(raw, size);
    }
    return value;
}
Intent Intent::decode(const std::string &raw) {
    auto fields = lines(raw);
    require(fields.size() >= 7 && fields[0] == "branespace.homebrew_handoff.v1" && identifier(fields[1]) &&
        digest(fields[2]) && digest(fields[6]) && (fields.size() - 7) % 7 == 0 &&
        (fields.size() - 7) / 7 <= BRANE_CONSUMER_LIMIT, "Invalid handoff intent");
    Intent result{fields[1], fields[2], fields[3], fields[4], fields[5], fields[6], {}};
    for (size_t i = 7; i < fields.size(); i += 7) {
        std::string record;
        for (size_t j = 0; j < 7; j++) record += fields[i + j] + '\n';
        brane_package_consumer parsed{};
        require(branespace_consumer_record_decode(record.data(), record.size(), &parsed) &&
            !strcmp(parsed.state, "active"), "Invalid handoff consumer");
        result.records.push_back(parsed);
    }
    require(result.encode() == raw, "Noncanonical handoff intent");
    return result;
}
std::string Intent::guard(const fs::path &application) const {
    return "branespace.homebrew_file_hold.v1\n" + application.string() + '\n' + operation + '\n' + hash(encode()) + '\n';
}
}
