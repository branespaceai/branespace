#ifndef BRANESPACE_APPLICATION_LEASE_H
#define BRANESPACE_APPLICATION_LEASE_H
#include "update_custody.h"
#include "application_guard.h"
#include "../package_linux/consumer_registry.h"
#include "../package_linux/transaction.h"
#include "../package_retirement/owners.h"
#include "../package_retirement/macos.h"
#include "../homebrew/native/replacement.h"

/* Operational file custody only; this does not authenticate a release. */
int branespace_application_lease(const char *executable, const char *application,
                                int inherit_through_exec);
/* The old native holder pins the verified replacement before same-PID exec.
 * The mapped replacement independently takes its own ordinary lease on entry. */
int branespace_candidate_application_lease(const char *executable, const char *application);
const char *branespace_application_lease_error(int result);

#endif
