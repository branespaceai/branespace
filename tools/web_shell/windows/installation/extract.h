#ifndef BRANESPACE_WINDOWS_EXTRACT_PAYLOAD_H
#define BRANESPACE_WINDOWS_EXTRACT_PAYLOAD_H
#include "payload.h"
/* Materialize authenticated application data into a new protected directory.
 * The fixed embedded worker uses the OS ZIP reader; it never runs payload code.
 * Caller retains payload custody throughout. Existing destinations are refused.
 * This grants no application execution, private-state access or replacement.
 * A created destination is retained on every failure; never retry into it.
 * timeout_ms bounds only the worker, not synchronous OS calls. */
#define BW_EXTRACT_OK 0
#define BW_EXTRACT_INVALID 71
#define BW_EXTRACT_RETAINED 75
#define BW_EXTRACT_MAX_MS 600000U
int bw_extract_payload(BwVerifiedPayload *payload, const wchar_t *destination,
                       DWORD timeout_ms);
#define BW_EXTRACTION_RESOURCE 170
#endif
