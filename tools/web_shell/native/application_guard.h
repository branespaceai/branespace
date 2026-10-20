#ifndef BRANESPACE_APPLICATION_GUARD_H
#define BRANESPACE_APPLICATION_GUARD_H
#include <stddef.h>
/* Retained parent, pending intent, GUI image, CLI image. Resume keeps the first
 * two; the pending intent excludes starts even if replacement is incomplete. */
int branespace_application_update_guard(const char *application, const void *intent,
                                       size_t length, int resume, int retained[4]);
int branespace_application_update_guard_current(const char *application, const void *intent,
                                               size_t length, const int retained[4]);
/* The installer calls complete only after its private consumers/storage are
 * admitted and the candidate bytes have been reverified under this guard, or
 * after verified native removal with retired consumers and absent application.
 * The distinct intent schema binds which operation the receipt establishes.
 * The receipt describes application custody, not database/release qualification.
 * macOS/Linux root package completion is a root-owned read-only public receipt of
 * these content-free coordinates; pending intents remain private to the owner. */
int branespace_application_update_complete(const char *application, const char *update,
                                           const void *intent, size_t length,
                                           const int retained[4]);
int branespace_application_update_completed(const char *application, const char *update,
                                            const void *intent, size_t length);
#endif
