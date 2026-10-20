#include "protocol.hpp"
#include "../package_linux/stage_io.hpp"
#include <apt-pkg/configuration.h>
#include <apt-pkg/debversion.h>
#include <apt-pkg/strutl.h>
#include <array>
#include <cctype>
#include <set>

namespace branespace::package_apt {
namespace {
using namespace package_linux::stage_io;

class Input {
    std::istream &stream;
    std::size_t total{};
public:
    explicit Input(std::istream &value) : stream(value) {}
    bool line(std::string &result) {
        result.clear();
        char value;
        while (stream.get(value)) {
            require(++total <= 8 * 1024 * 1024 && result.size() < 65536 && value != '\0',
                "APT hook protocol is too large or invalid");
            if (value == '\n') return true;
            result += value;
        }
        require(stream.eof() && result.empty(), "APT hook protocol is incomplete");
        return false;
    }
};

std::string decode(const std::string &raw, const char *escaped) {
    const auto value = DeQuoteString(raw);
    require(value.find('\0') == std::string::npos && QuoteString(value, escaped) == raw,
        "APT hook configuration is not canonically encoded");
    return value;
}

void configuration(Input &input) {
    _config->Clear();
    std::set<std::string> names;
    std::string line;
    while (input.line(line)) {
        if (line.empty()) return;
        const auto equal = line.find('=');
        require(equal != std::string::npos && equal > 0, "APT hook configuration is invalid");
        const auto name = decode(line.substr(0, equal), "=\"\n");
        const auto value = decode(line.substr(equal + 1), "\n");
        require(text(name, 4096) && !value.empty(), "APT hook configuration is invalid");
        auto normalized = name;
        for (char &c : normalized) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
        require(normalized.ends_with("::") || names.emplace(normalized).second,
            "APT hook repeats a scalar configuration field");
        _config->Set(name, value);
    }
    throw std::runtime_error("APT hook configuration is incomplete");
}
}

std::optional<Transaction> read_transaction(std::istream &stream, const std::string &package_name) {
    require(package_name == "branespace" || package_name == "branespace-rd", "Unsupported APT package identity");
    Input input(stream);
    std::string line;
    require(input.line(line) && line == "VERSION 3", "Branespace requires APT hook protocol version 3");
    configuration(input);
    std::optional<Transaction> selected;
    std::optional<std::array<std::string, 8>> configure, installing;
    while (input.line(line)) {
        const auto first = line.find(' ');
        require(first != std::string::npos && first > 0, "APT hook action is invalid");
        if (line.substr(0, first) != package_name) continue;
        std::array<std::string, 8> fields;
        std::size_t offset = 0;
        for (auto &field : fields) {
            const auto end = line.find(' ', offset);
            require(end != std::string::npos && end > offset, "APT package action is incomplete");
            field = line.substr(offset, end - offset);
            offset = end + 1;
        }
        const auto action = line.substr(offset);
        if (action == "**REMOVE**") {
            require(!selected && !configure && !installing && text(fields[1], 256) && fields[1] != "-" &&
                (fields[2] == "amd64" || fields[2] == "arm64") && fields[3] == "none" &&
                fields[4] == ">" && fields[5] == "-" && fields[6] == "-" && fields[7] == "none",
                "APT removal has unsupported or conflicting package coordinates");
            selected = Transaction{RemovedPackage{package_name, fields[1], fields[2]}, fields[1], false};
            continue;
        }
        require(!selected || std::holds_alternative<Candidate>(selected->package),
            "APT removal conflicts with an incoming package action");
        require(text(fields[1], 256) && text(fields[5], 256) && fields[5] != "-" &&
            (fields[6] == "amd64" || fields[6] == "arm64") && fields[3] == "none" && fields[7] == "none" &&
            (fields[1] == "-" ? fields[2] == "-" : fields[2] == fields[6]),
            "APT package action has unsupported coordinates or changes architecture");
        const auto comparison = fields[1] == "-" ? -1 : debVS.CmpVersion(fields[1], fields[5]);
        require(comparison <= 0 && fields[4] == (comparison < 0 ? "<" : "="),
            "Branespace downgrade or inconsistent APT version order requires explicit recovery");
        if (action == "**CONFIGURE**") {
            require(!configure, "APT repeats the Branespace configure action");
            configure = fields;
        } else {
            const fs::path path(action);
            require(!selected && text(action) && path.is_absolute() && path.lexically_normal() == path,
                "APT requires one exact incoming Branespace package");
            installing = fields;
            selected = Transaction{Candidate{path, package_name, fields[5], fields[6]}, fields[1], comparison == 0};
        }
    }
    require((!selected && !configure) ||
        (selected && std::holds_alternative<RemovedPackage>(selected->package) && !configure && !installing) ||
        (selected && configure && installing == configure),
        "APT requires matching install and configure actions for Branespace");
    return selected;
}
}
