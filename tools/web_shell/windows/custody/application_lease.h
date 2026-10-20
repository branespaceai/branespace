#ifndef BRANESPACE_WINDOWS_APPLICATION_LEASE_H
#define BRANESPACE_WINDOWS_APPLICATION_LEASE_H
#include <windows.h>

/* Operational file custody, not publisher authentication or update authority.
 * On success the caller owns a non-inheritable read handle to its native image.
 * Retain it in the launcher and deliberately include it in each direct child's
 * explicit inheritance list.
 * No marker is ever created, changed or removed by a runtime entrypoint. */
#define BRANESPACE_LEASE_OK 0
#define BRANESPACE_LEASE_INVALID 71
#define BRANESPACE_LEASE_PENDING 75
int branespace_windows_application_lease(const wchar_t *application, HANDLE *lease);
int branespace_windows_application_environment(HANDLE lease);
#endif
