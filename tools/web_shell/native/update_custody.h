#ifndef BRANESPACE_UPDATE_CUSTODY_H
#define BRANESPACE_UPDATE_CUSTODY_H
#include <stddef.h>
#include <stdint.h>
int branespace_validate_update_image(void);
int branespace_validate_package_guard_image(void);
int branespace_validate_update_custody(int directory, int runtime, int storage,
                                     int control, int core, int shell);
int branespace_update_control_client(int client);
/* Opaque native birth identity, meaningful only within this holder's host and
 * lifetime. Departure also requires loss of every completion-pipe reader. */
int branespace_update_receiver_identity(int client, uint64_t identity[3]);
int branespace_update_receiver_departed(const uint64_t identity[3], int completion);
int branespace_close_other_descriptors(const int *retained, int count);
int branespace_update_home(int directory, char *home, size_t capacity);
int branespace_update_completion_writer(int descriptor);
int branespace_send_update_custody(int client, const void *payload, size_t length,
                                 const int *descriptors, int count);
#endif
