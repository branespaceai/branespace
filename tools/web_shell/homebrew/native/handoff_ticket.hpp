#ifndef BRANESPACE_HOMEBREW_HANDOFF_TICKET_HPP
#define BRANESPACE_HOMEBREW_HANDOFF_TICKET_HPP
#include "handoff_store.hpp"
namespace branespace::homebrew {
// A temp ticket is a reference only. Its directory identity and the live native
// parent process bind it to one released Homebrew command, never a future login.
struct Ticket {
    fs::path path;
    int directory = -1;
    std::string manager, identity;
    explicit Ticket(const fs::path &);
    ~Ticket();
    Ticket(const Ticket &) = delete;
    Ticket &operator=(const Ticket &) = delete;
    void current() const;
    void publish(const std::string &);
    void cancel(const std::string &);
    std::string operation() const;
};
bool manager_alive(const std::string &);
}
#endif
