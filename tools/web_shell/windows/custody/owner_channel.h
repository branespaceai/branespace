#ifndef BRANESPACE_WINDOWS_OWNER_CHANNEL_H
#define BRANESPACE_WINDOWS_OWNER_CHANNEL_H
#include <windows.h>
#include <stddef.h>
#include "consumer_registry.h"

/* Temporary local installer/ordinary-owner transport.
 * Single caller, one phase at a time. It grants neither file
 * replacement nor instance authority; closed update requests remain mandatory.
 * The administrator owns the medium-integrity server object. The client has no
 * CREATE_PIPE_INSTANCE or WRITE_DAC access and confers identification only. */
/* Existing owner protocol: four-byte big-endian length, then public request.
 * The bound holds the complete shared inventory, not only one user's records. */
#define BW_OWNER_FRAME_LIMIT (BW_CONSUMER_LIMIT * BW_CONSUMER_RECORD_LIMIT + 4096UL + 128UL)
typedef struct bw_owner_channel BwOwnerChannel;
BwOwnerChannel *bw_owner_listen(const char *owner_sid, const char *update_id);
int bw_owner_accept(BwOwnerChannel *channel, DWORD timeout_ms);
BwOwnerChannel *bw_owner_connect(const char *update_id, DWORD timeout_ms);
int bw_owner_send(BwOwnerChannel *channel, const void *body, size_t length, DWORD timeout_ms);
int bw_owner_receive(BwOwnerChannel *channel, void *body, size_t capacity, size_t *length, DWORD timeout_ms);
/* Capture a wait-only handle for this accepted ordinary peer before dispatch.
 * The caller owns the handle. It grants no signalling or process-memory access;
 * pipe closure alone is not evidence that the native application lease ended. */
HANDLE bw_owner_peer_exit_handle(BwOwnerChannel *channel);
/* Any uncertain/invalid I/O poisons the connection. These calls never replay. */
void bw_owner_close(BwOwnerChannel *channel);
#endif
