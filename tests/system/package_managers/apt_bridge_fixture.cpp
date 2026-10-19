// Test-only hooks: candidate trust/staging and package selection are explicit
// fixture inputs. The production bridge never parses these fixture arguments.
#include "../../../tools/web_shell/package_apt/bridge.hpp"
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <sys/wait.h>
#include <unistd.h>

static void configured_package() {
    int stream[2];
    if (pipe(stream)) throw std::runtime_error("fixture pipe");
    pid_t pid = fork();
    if (!pid) {
        close(stream[0]);
        if (dup2(stream[1], 1) != 1) _exit(75);
        close(stream[1]);
        execl("/usr/bin/dpkg-query", "dpkg-query", "-W", "-f=${Version} ${db:Status-Abbrev}",
            "branespace-apt-fixture", nullptr);
        _exit(75);
    }
    close(stream[1]);
    char raw[32]{};
    ssize_t count = read(stream[0], raw, sizeof(raw));
    close(stream[0]);
    int status = 0;
    if (pid <= 0 || waitpid(pid, &status, 0) != pid || !WIFEXITED(status) || WEXITSTATUS(status) ||
        count != 5 || std::string(raw, 5) != "2 ii ") throw std::runtime_error("package not configured");
}

int main(int argc, char **argv) {
    try {
        if (argc != 7) return 75;
        std::string phase = argv[1];
        if (phase == "pre") {
            std::string raw, line;
            while (std::getline(std::cin, line)) raw += line + '\n';
            if (!raw.starts_with("VERSION 3\n") || raw.find("branespace-apt-fixture 1 ") == std::string::npos)
                throw std::runtime_error("unexpected fixture APT actions");
            branespace::package_apt::prepare(argv[2], argv[3], argv[4], argv[5]);
        } else if (phase == "post") {
            configured_package();
            branespace::package_apt::complete(argv[3]);
        } else if (phase == "peer") {
            branespace::package_apt::complete(argv[3]);
        } else return 75;
        std::ofstream(std::string(argv[6]) + "/" + phase + "-ran") << "confirmed\n";
        return 0;
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 75;
    }
}
